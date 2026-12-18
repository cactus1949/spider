"""覆盖红队审计 P0/P1 核心守卫与前端控制契约的回归测试。"""

from __future__ import annotations

import asyncio
import json
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from spider_gd.core.crawler.shared_browser import SharedBrowser
from spider_gd.core.pin_guard import (
    check_pin_tripped,
    clear_pin_guard,
    is_pin_error_message,
    list_tripped_pins,
    trip_pin_guard,
)
from spider_gd.core.ruishu_guard import (
    clear_ruishu_guard,
    format_ruishu_block_message,
    get_ruishu_fuse,
    is_ruishu_400_message,
    trip_ruishu_guard,
)
from spider_gd.gateway.diagnostics_bundle import auto_generate_ruishu_diagnostics_zip
from spider_gd.infrastructure.network.wifi_connector import WifiConnector
from spider_gd.infrastructure.network.workbench_client import (
    WorkbenchBusinessError,
    WorkbenchClient,
    WorkbenchConfig,
)
from spider_gd.infrastructure.windows.keep_awake import (
    acquire_process_keep_awake,
    release_process_keep_awake,
)


class _MemStore:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    def get_setting(self, key: str) -> str:
        return self.data.get(key, "")

    def get_all_settings(self) -> dict[str, str]:
        return dict(self.data)

    def save_settings(self, mapping: dict[str, str]) -> None:
        self.data.update({str(k): str(v) for k, v in mapping.items()})


# ── 1. Ruishu 400 全局熔断 ─────────────────────────────────────────────


def test_ruishu_marker_detection_and_lifecycle():
    assert is_ruishu_400_message("被网关以空 HTML 400 拒绝")
    assert is_ruishu_400_message("触发瑞数反爬拦截")
    assert is_ruishu_400_message("接口返回 HTTP 400，页面白屏")
    assert not is_ruishu_400_message("网络连接超时 30000ms")

    store = _MemStore()
    assert get_ruishu_fuse(store) is None
    entry = trip_ruishu_guard(
        store,
        task_name="每日公有",
        station="阳江明阳",
        indicator="日前节点电价",
        url="https://pm.gd.csg.cn/api/test",
        reason="HTTP 400 空 HTML",
        diag_zip_path="/tmp/diag.zip",
        diag_filename="diag.zip",
    )
    assert entry["tripped"] is True
    loaded = get_ruishu_fuse(store)
    assert loaded is not None
    assert loaded["station"] == "阳江明阳"
    assert loaded["diag_filename"] == "diag.zip"
    msg = format_ruishu_block_message(loaded)
    assert "瑞数反爬熔断" in msg and "diag.zip" in msg

    clear_ruishu_guard(store)
    assert get_ruishu_fuse(store) is None


def test_auto_generate_ruishu_diagnostics_zip_scrubs_and_trips(tmp_path: Path):
    store = _MemStore()
    store.save_settings({
        "downloadDir": str(tmp_path),
        "certPassword": "SUPER_SECRET_PIN_999999",
        "webhook": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=TOPSECRET",
    })
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "spider.log").write_text("sample log line\n", encoding="utf-8")

    ctx = SimpleNamespace(
        state_store=store,
        settings=SimpleNamespace(
            storage=SimpleNamespace(data_dir=str(tmp_path)),
            log=SimpleNamespace(file_dir=str(log_dir)),
        ),
    )
    zip_path_str, diag_filename = auto_generate_ruishu_diagnostics_zip(
        ctx,
        task_name="每日私有",
        station="阳江明阳",
        indicator="结算单",
        url="https://pm.gd.csg.cn/export",
        reason="被网关以空 HTML 400 拒绝",
    )
    zip_path = Path(zip_path_str)
    assert zip_path.exists()
    assert zip_path.suffix == ".zip"
    assert diag_filename.endswith(".zip")
    fuse = get_ruishu_fuse(store)
    assert fuse is not None
    assert fuse["diag_filename"] == diag_filename

    with zipfile.ZipFile(zip_path, "r") as zf:
        raw_blob = b"".join(zf.read(n) for n in zf.namelist())
        assert b"SUPER_SECRET_PIN_999999" not in raw_blob
        assert b"TOPSECRET" not in raw_blob


# ── 2. U-Key PIN 防锁卡保护（含手动运行与超时保留原因） ───────────────


def test_pin_guard_markers_list_and_auto_unlock():
    for msg in ("PIN码错误", "证书校验失败", "密码验证失败", "USBKey 密码不正确", "口令错误"):
        assert is_pin_error_message(msg), f"should match: {msg}"
    assert not is_pin_error_message("页面元素定位超时")

    store = _MemStore()
    trip_pin_guard(store, "st_yj", "123456", "PIN码错误，剩余 2 次")
    listed = list_tripped_pins(store)
    assert len(listed) == 1 and listed[0]["station_key"] == "st_yj"

    # 同密码被拦截
    blocked = check_pin_tripped(store, "st_yj", "123456")
    assert "防锁卡保护" in blocked
    # 改密后自动解锁
    assert check_pin_tripped(store, "st_yj", "654321") == ""
    assert list_tripped_pins(store) == []

    # 手动清除
    trip_pin_guard(store, "st_a", "111111", "密码错误")
    clear_pin_guard(store, "st_a")
    assert list_tripped_pins(store) == []


def test_workflow_runner_pause_login_error_preserves_pin_reason_on_timeout(tmp_path: Path):
    from tools.workflow_runner import WorkflowPaused, WorkflowRunner

    runner = WorkflowRunner({"name": "login", "steps": []}, download_dir=str(tmp_path))

    async def _timeout_wait() -> bool:
        raise RuntimeError("等待人工处理超过 30 分钟")

    runner._wait_continue = _timeout_wait

    async def _run() -> None:
        with pytest.raises(WorkflowPaused) as exc_info:
            await runner._pause_login_error("证书 PIN 码错误，剩余 2 次")
        err_text = str(exc_info.value)
        assert "PIN" in err_text
        assert "30 分钟" in err_text
        assert is_pin_error_message(err_text)

    asyncio.run(_run())


# ── 3. SharedBrowser 手动暂停 & 实时遥测 ───────────────────────────────


def test_shared_browser_request_pause_and_resume(tmp_path: Path):
    sb = SharedBrowser(config_path=tmp_path / "browser.json")

    async def _scenario():
        await sb._execution_lock.acquire()
        try:
            sb._run = {
                "id": "run-1",
                "name": "每日公有",
                "state": "running",
                "reason": "",
                "step": 0,
                "pause_version": 0,
                "pause_requested": False,
                "station": "",
                "indicator": "",
                "step_label": "",
                "ruishu_fuse": None,
            }
            sb.emit({"event": "station_wifi", "name": "阳江明阳", "message": "已连上专网"})
            sb.emit({"event": "indicator_status", "indicator": "日前电价", "message": "准备下载"})
            sb.emit({"event": "step_start", "step": 2, "summary": "点击导出按钮"})
            st = sb.status()
            assert st["run"]["station"] == "阳江明阳"
            assert st["run"]["indicator"] == "日前电价"
            assert st["run"]["step_label"] == "点击导出按钮"
            assert st["run"]["pause_requested"] is False

            # 请求在安全点暂停
            sb.request_pause("run-1")
            assert sb.status()["run"]["pause_requested"] is True

            async def _worker():
                return await sb.wait_if_pause_requested()

            worker_task = asyncio.create_task(_worker())
            await asyncio.sleep(0.05)
            st_paused = sb.status()
            assert st_paused["run"]["state"] == "paused"
            assert st_paused["run"]["pause_requested"] is False

            # 人工点击继续
            sb.resume("run-1", st_paused["run"]["pause_version"])
            resumed_ok = await worker_task
            assert resumed_ok is True
            assert sb.status()["run"]["state"] == "running"
        finally:
            sb._execution_lock.release()

    asyncio.run(_scenario())


# ── 4. 双网卡防自动漫游 + 进程级常亮 ──────────────────────────────────


def test_wifi_profile_xml_uses_manual_connection_mode():
    wc = WifiConnector()
    xml_path = Path(wc._write_windows_profile("MiFi-阳江明阳", "pass1234", "MiFi-阳江明阳"))
    try:
        xml = xml_path.read_text(encoding="utf-16")
        assert "<connectionMode>manual</connectionMode>" in xml
        assert "<connectionMode>auto</connectionMode>" not in xml
    finally:
        xml_path.unlink(missing_ok=True)


def test_process_keep_awake_refcount_safe_on_non_windows():
    # 非 Windows 环境安全返回 False，且重复 acquire/release 不抛异常
    res1 = acquire_process_keep_awake()
    res2 = acquire_process_keep_awake()
    assert isinstance(res1, bool) and isinstance(res2, bool)
    release_process_keep_awake()
    release_process_keep_awake()
    release_process_keep_awake()


# ── 5. WifiRack v11 客户端对齐 ────────────────────────────────────────


def test_workbench_client_defaults_and_business_error_no_serial_fallback():
    cfg = WorkbenchConfig(enabled=True, base_url="http://192.168.4.1", transport="http", serial_port="COM9")
    assert cfg.wake_timeout_sec >= 100.0
    client = WorkbenchClient(cfg)

    mock_resp = MagicMock()
    mock_resp.status_code = 429
    mock_resp.json.return_value = {"error": "cooldown", "message": "冷却中，请等待 20s"}
    mock_resp.text = json.dumps(mock_resp.json.return_value)

    mock_http_ctx = MagicMock()
    mock_http_ctx.__enter__.return_value.post.return_value = mock_resp

    with (
        patch("spider_gd.infrastructure.network.workbench_client.httpx.Client", return_value=mock_http_ctx),
        patch.object(client, "_call_serial") as mock_serial,
    ):
        # 强制使用 [http, serial] 顺序验证 HTTP 业务 429 绝不回退串口
        with patch.object(client, "_transport_order", return_value=["http", "serial"]):
            with pytest.raises(WorkbenchBusinessError) as exc_info:
                client._call(http_method="POST", http_path="/api/wake", serial_cmd="wake", payload={"slot": 1})
            assert exc_info.value.status_code == 429
            assert exc_info.value.error_code == "cooldown"

            res = client.wake_by_ssid("MiFi-阳江明阳", slot=1, wait=True)
            assert res.ok is False
            assert "429" in res.message or "cooldown" in res.message or "冷却" in res.message
        mock_serial.assert_not_called()


def test_workbench_client_sync_time_and_serial_dtr_rts_protection():
    calls: list[tuple[str, str, dict | None]] = []

    def _fake_http(method: str, path: str, payload: dict | None, timeout: float) -> dict:
        calls.append((method, path, payload))
        return {"ok": True, "timeValid": True}

    cfg = WorkbenchConfig(enabled=True, base_url="http://192.168.4.1", transport="http", serial_port="COM7")
    client = WorkbenchClient(cfg, http_requester=_fake_http)

    # 1. sync_time() 调用 /api/time
    res = client.sync_time(epoch_sec=1760000000, force=True)
    assert res["ok"] is True
    assert calls == [("POST", "/api/time", {"epoch": 1760000000})]

    # 2. 持久串口连接：open() 前必须先置 dtr=False, rts=False
    events: list[str] = []

    class _FakeSerial:
        def __init__(self) -> None:
            self.port = ""
            self.baudrate = 0
            self.timeout = 0
            self.is_open = False
            self._dtr = True
            self._rts = True

        @property
        def dtr(self) -> bool:
            return self._dtr

        @dtr.setter
        def dtr(self, val: bool) -> None:
            self._dtr = val
            events.append(f"dtr={val}")

        @property
        def rts(self) -> bool:
            return self._rts

        @rts.setter
        def rts(self, val: bool) -> None:
            self._rts = val
            events.append(f"rts={val}")

        def open(self) -> None:
            events.append("open")
            self.is_open = True

        def close(self) -> None:
            events.append("close")
            self.is_open = False

    fake_serial_mod = SimpleNamespace(Serial=_FakeSerial)
    with patch.dict(sys.modules, {"serial": fake_serial_mod}):
        s1 = client._open_persistent_serial("COM7")
        s2 = client._open_persistent_serial("COM7")
        assert s1 is s2  # 复用同一持久连接
        assert events.index("dtr=False") < events.index("open")
        assert events.index("rts=False") < events.index("open")
        client.close()
        assert "close" in events


# ── 6. 单邮箱测试发送、取消清除暂停态与 macOS 全链路支持 ────────────────────


@pytest.mark.asyncio
async def test_alert_gateway_single_recipient_override(monkeypatch):
    from spider_gd.gateway.alert.alert_gateway import AlertGateway
    from spider_gd.interfaces.alert import AlertLevel

    sent_targets: list[str] = []

    async def fake_send_email_detailed(cfg, _body, *, title=""):
        sent_targets.append(str(cfg.to_addrs))
        return True, ""

    monkeypatch.setattr(
        "spider_gd.gateway.alert.alert_gateway.send_email_detailed",
        fake_send_email_detailed,
    )

    gw = AlertGateway(
        channels=[
            {
                "type": "smtp_email",
                "smtp_host": "smtp.qq.com",
                "smtp_port": 465,
                "smtp_security": "ssl",
                "username": "bot@qq.com",
                "password": "secret",
                "to_addrs": "a@example.com, b@example.com, c@example.com",
            }
        ]
    )
    res = await gw.send_alert(
        AlertLevel.INFO,
        "单收件人测试",
        event_type="test",
        channel_filter="smtp_email",
        recipient_override="b@example.com",
    )
    assert res.sent is True
    assert sent_targets == ["b@example.com"]


@pytest.mark.asyncio
async def test_shared_browser_cancel_clears_pause_flags():
    from spider_gd.core.crawler.shared_browser import SharedBrowser

    sb = SharedBrowser()
    async with sb._execution_lock:
        sb._run = {"id": "run_1", "status": "paused", "pause_requested": True}
        sb._manual_pause_requested = True
        sb._manual_pause_reason = "人工核查"

        sb.cancel("run_1")
        assert sb._manual_pause_requested is False
        assert sb._manual_pause_reason == ""
        assert sb._run["pause_requested"] is False
        assert sb._cancel_requested is True


def test_macos_wifi_connector_system_profiler_and_preferred_fallback(monkeypatch):
    import subprocess
    from spider_gd.infrastructure.network.wifi_connector import WifiConnectOptions, WifiConnector

    # 1) system_profiler 包含正常 SSID（无 airport 工具时直接解析）
    sp_normal = (
        "Wi-Fi:\n"
        "      Interfaces:\n"
        "        en0:\n"
        "          Status: Connected\n"
        "          Current Network Information:\n"
        "            Office-5G:\n"
        "              Security: WPA2 Personal\n"
        "              Signal / Noise: -44 dBm / -95 dBm\n"
        "          Other Local Wi-Fi Networks:\n"
        "            MiFi-阳江明阳:\n"
        "              Security: WPA2 Personal\n"
        "              Signal / Noise: -52 dBm / -95 dBm\n"
    )

    def runner_normal(cmd, **_kwargs):
        args = list(cmd)
        if args == ["networksetup", "-listallhardwareports"]:
            return subprocess.CompletedProcess(args, 0, "Hardware Port: Wi-Fi\nDevice: en0\n", "")
        if args == ["networksetup", "-getairportnetwork", "en0"]:
            return subprocess.CompletedProcess(args, 0, "Current Wi-Fi Network: Office-5G\n", "")
        if args == ["system_profiler", "SPAirPortDataType"]:
            return subprocess.CompletedProcess(args, 0, sp_normal, "")
        return subprocess.CompletedProcess(args, 1, "", "")

    c1 = WifiConnector(platform_name="Darwin", runner=runner_normal)
    monkeypatch.setattr(c1, "_airport_path", lambda: "")
    nets1 = c1.list_networks()
    assert [n.ssid for n in nets1] == ["Office-5G", "MiFi-阳江明阳"]
    assert nets1[0].current is True
    assert nets1[1].signal == "-52 dBm"

    # 2) macOS 14+/15+/26 隐私策略把 SSID 全部脱敏为 <redacted> 时，回退已保存网络且不报错
    sp_redacted = (
        "Wi-Fi:\n"
        "      Interfaces:\n"
        "        en0:\n"
        "          Status: Connected\n"
        "          Current Network Information:\n"
        "            <redacted>:\n"
        "              Security: WPA2 Personal\n"
        "          Other Local Wi-Fi Networks:\n"
        "            <redacted>:\n"
        "              Security: WPA2 Personal\n"
    )

    def runner_redacted(cmd, **_kwargs):
        args = list(cmd)
        if args == ["networksetup", "-listallhardwareports"]:
            return subprocess.CompletedProcess(args, 0, "Hardware Port: Wi-Fi\nDevice: en0\n", "")
        if args == ["networksetup", "-getairportnetwork", "en0"]:
            return subprocess.CompletedProcess(args, 0, "You are not associated with an AirPort network.\n", "")
        if args == ["ipconfig", "getsummary", "en0"]:
            return subprocess.CompletedProcess(args, 0, "  LinkStatusActive : TRUE\n  SSID : <redacted>\n", "")
        if args == ["ipconfig", "getifaddr", "en0"]:
            return subprocess.CompletedProcess(args, 0, "192.168.8.5\n", "")
        if args == ["system_profiler", "SPAirPortDataType"]:
            return subprocess.CompletedProcess(args, 0, sp_redacted, "")
        if args == ["networksetup", "-listpreferredwirelessnetworks", "en0"]:
            return subprocess.CompletedProcess(args, 0, "Preferred networks on en0:\n\tMiFi-阳江明阳\n\tOffice-5G\n", "")
        if args[:3] == ["networksetup", "-setairportnetwork", "en0"]:
            if args[3] == "NO-SUCH-WIFI":
                return subprocess.CompletedProcess(args, 0, "Could not find network NO-SUCH-WIFI.\n", "")
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 1, "", "")

    c2 = WifiConnector(platform_name="Darwin", runner=runner_redacted, sleeper=lambda _: None, poll_interval_sec=0.1)
    monkeypatch.setattr(c2, "_airport_path", lambda: "")
    nets2 = c2.list_networks()
    assert [n.ssid for n in nets2] == ["MiFi-阳江明阳", "Office-5G"]
    assert nets2[0].security == "macOS 已保存网络"

    # 连接存在的网络时，即使 SSID 回读脱敏，只要命令成功且链路有 IP，应判定成功并说明隐私限制
    ok_res = c2.prepare(WifiConnectOptions(ssid="MiFi-阳江明阳", password="pwd", interface_name="en0", timeout_sec=1))
    assert ok_res.ok is True
    assert "隐私" in ok_res.message

    # 连接不存在的网络时，即使 returncode=0 但输出 Could not find network，必须判定失败
    fail_res = c2.prepare(WifiConnectOptions(ssid="NO-SUCH-WIFI", password="pwd", interface_name="en0", timeout_sec=1))
    assert fail_res.ok is False


def test_macos_route_writer_commands(mocker):
    import subprocess
    from spider_gd.infrastructure.network import route_writer
    from spider_gd.infrastructure.network.route_writer import RouteWriter

    mocker.patch.object(route_writer, "is_admin", return_value=True)
    calls: list[list[str]] = []

    def fake_run(args, timeout=30):
        calls.append(list(args))
        if args[:3] == ["ipconfig", "getoption", "en0"]:
            return subprocess.CompletedProcess(args, 0, "192.168.8.1\n", "")
        return subprocess.CompletedProcess(args, 0, "", "")

    mocker.patch.object(route_writer, "_run", side_effect=fake_run)
    rw = RouteWriter(wifi_iface="en0", platform_name="darwin")
    assert rw.configure(["36.137.0.12"], stale_ips=["36.137.0.11"]) is True
    assert rw.last_gateway == "192.168.8.1"
    assert ["route", "-n", "delete", "-host", "36.137.0.11"] in calls
    assert ["route", "-n", "add", "-host", "36.137.0.12", "192.168.8.1"] in calls
    assert rw.cleanup(["36.137.0.12"]) is True
    assert ["route", "-n", "delete", "-host", "36.137.0.12"] in calls


def test_upload_profile_remark_roundtrip(tmp_path):
    from spider_gd.gateway.secret_box import SecretBox
    from spider_gd.gateway.upload_profiles import load_profiles, public_profiles, save_profiles

    mem: dict[str, str] = {}

    class _FakeStore:
        def get_setting(self, k: str) -> str:
            return mem.get(k, "")

        def save_settings(self, settings: dict[str, str]) -> None:
            mem.update(settings)

    store = _FakeStore()
    box = SecretBox(b"k" * 32)
    saved = save_profiles(
        store,
        [
            {
                "id": "up_demo",
                "name": "本地演练上传",
                "url": "http://127.0.0.1:8000/guangdong/data/upload",
                "remark": "推送至现货预测测试库，供联调校验使用",
                "fileFieldName": "file",
                "headers": [],
                "params": [],
            }
        ],
        box=box,
    )
    assert saved[0].remark == "推送至现货预测测试库，供联调校验使用"
    loaded = load_profiles(store, box=box)
    assert loaded[0].remark == "推送至现货预测测试库，供联调校验使用"
    pub = public_profiles(loaded)
    assert pub[0]["remark"] == "推送至现货预测测试库，供联调校验使用"


def test_macos_ioreg_usb_and_bound_udisk_as_test_ukey():
    import plistlib
    from spider_gd.infrastructure.monitor.health_checker import classify_ukey_devices
    from spider_gd.infrastructure.network.usb_devices import parse_macos_ioreg_usb

    sample_plist = plistlib.dumps(
        [
            {
                "IORegistryEntryName": "Root",
                "IORegistryEntryChildren": [
                    {
                        "USB Product Name": "USB3.1 Hub",
                        "idVendor": 0x05E3,
                        "idProduct": 0x0626,
                        "IORegistryEntryChildren": [
                            {
                                "USB Product Name": "DataTraveler 3.0",
                                "idVendor": 0x0951,
                                "idProduct": 0x1666,
                                "USB Serial Number": "E0D55EA574131781883404F8",
                                "locationID": 0x230000,
                            }
                        ],
                    }
                ],
            }
        ]
    )
    devices = parse_macos_ioreg_usb(sample_plist)
    # Hub 必须被过滤，只保留真实外接 U 盘
    assert len(devices) == 1
    assert devices[0].name == "DataTraveler 3.0"
    assert devices[0].vid == "0951" and devices[0].pid == "1666"
    assert devices[0].serial == "E0D55EA574131781883404F8"

    pnp_rows = [
        {
            "vid_pid": f"{devices[0].vid}:{devices[0].pid}",
            "desc": devices[0].name,
            "name": devices[0].name,
            "class": "USB",
            "error_code": 0,
            "device_id": f"USB\\VID_{devices[0].vid}&PID_{devices[0].pid}\\{devices[0].serial}",
        }
    ]
    # 绑定该 U 盘序列号后，健康检查应直接判定为已连接 OK
    ok_rep = classify_ukey_devices(pnp_rows, "auto", bound_device_ids={"E0D55EA574131781883404F8"})
    assert ok_rep.level.value == "ok"
    assert "DataTraveler 3.0" in ok_rep.message
    # 拔掉 U 盘（或绑定其他序列号）后，应告警未检测到
    miss_rep = classify_ukey_devices(pnp_rows, "auto", bound_device_ids={"OTHER-SERIAL"})
    assert miss_rep.level.value == "warn"



