"""生产级闭环自测：逐项验证无人值守、双网卡、多场站补缺、重启恢复与人工兜底链路。"""

from __future__ import annotations

import asyncio
import subprocess
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from spider_gd.app import (
    _load_task_configs,
    _prepare_real_wifi_connection,
    assemble,
    resolve_upload_wifi_interface,
)
from spider_gd.config.settings import AppSettings
from spider_gd.core.builtin_tasks import (
    BUILTIN_PRIVATE_ID,
    BUILTIN_PUBLIC_ID,
    ensure_builtin_tasks,
    prepare_gap_fill_task_config,
)
from spider_gd.core.overview_matrix import build_overview_matrix
from spider_gd.core.scheduler.task_scheduler import TaskScheduler
from spider_gd.gateway.api.server import create_app
from spider_gd.gateway.control_service import ControlService
from spider_gd.infrastructure.network import route_writer
from spider_gd.infrastructure.network.dual_nic_closure import DualNicClosure
from spider_gd.infrastructure.network.network_validator import NetworkValidator
from spider_gd.infrastructure.network.route_writer import RouteWriter
from spider_gd.infrastructure.network.wifi_connector import (
    WifiConnectOptions,
    WifiConnector,
    WifiNetwork,
)
from spider_gd.interfaces.scheduler import JobSpec
from spider_gd.interfaces.storage import ExecutionLogRecord


def _make_ctx(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SPIDER_GD_CHANNEL", "beta")
    monkeypatch.setenv("SPIDER_GD_HOME", str(tmp_path))
    settings = AppSettings()
    settings.storage.data_dir = str(tmp_path / "data")
    settings.storage.sqlite_path = str(tmp_path / "state.db")
    settings.log.file_dir = str(tmp_path / "logs")
    settings.log.persist_to_file = False
    settings.modules.alert_gateway = False
    settings.modules.agent = False
    return assemble(settings)


def _completed(cmd=(), stdout: str = "", returncode: int = 0, stderr: str = ""):
    return subprocess.CompletedProcess(list(cmd), returncode, stdout=stdout, stderr=stderr)


@pytest.mark.unit
def test_route_writer_recovers_gateway_on_second_run_after_default_route_removed(mocker):
    """同一随身 WiFi 第二次应用路由时 0.0.0.0/0 已被删，必须能从现有 /32 路由回读网关不报错。"""
    mocker.patch.object(route_writer, "is_admin", return_value=True)
    calls: list[str] = []

    def fake_run(args, timeout=30):
        cmd_text = args[-1]
        calls.append(cmd_text)
        if "IPv4DefaultGateway" in cmd_text:
            return _completed(args, stdout="")  # 第二次跑时默认路由已被上次剥离
        if "Get-NetRoute" in cmd_text and "NextHop" in cmd_text:
            return _completed(args, stdout="192.168.43.1\n")
        return _completed(args, returncode=0)

    mocker.patch.object(route_writer, "_run", side_effect=fake_run)
    rw = RouteWriter(wifi_iface="WLAN 2")
    assert rw.configure(["36.137.0.88"]) is True
    assert rw.last_gateway == "192.168.43.1"
    assert any("New-NetRoute" in c and "192.168.43.1" in c for c in calls)


@pytest.mark.unit
def test_wifi_connector_polls_up_to_timeout_and_falls_back_to_windows_saved_profile():
    """切网耗时 > 3s 时继续轮询直到 timeout_sec；密码留空时自动复用 Windows 已保存的同名配置。"""
    show_calls = 0
    commands: list[list[str]] = []

    def runner(cmd, **_):
        nonlocal show_calls
        args = list(cmd)
        commands.append(args)
        if args[:4] == ["netsh", "wlan", "show", "interfaces"]:
            show_calls += 1
            # 第1次(检查当前)=Other，第2次(3s后)=未连接，第3次(4s后)=Office-5G
            ssid = "Office-5G" if show_calls >= 3 else ("Other" if show_calls == 1 else "")
            return _completed(cmd, stdout=f"Name : WLAN\nSSID : {ssid}\n")
        if args[:3] == ["netsh", "wlan", "connect"]:
            if any(p.startswith("name=spider-gd-") for p in args):
                return _completed(cmd, returncode=1, stdout="配置文件不存在")
            if "name=Office-5G" in args:
                return _completed(cmd, stdout="Connection request was completed")
        return _completed(cmd, returncode=1)

    sleeps: list[float] = []
    res = WifiConnector(
        platform_name="Windows",
        runner=runner,
        sleeper=sleeps.append,
        poll_interval_sec=1.0,
    ).prepare(
        WifiConnectOptions(
            ssid="Office-5G",
            password="",
            interface_name="WLAN",
            timeout_sec=10,
        )
    )
    assert res.ok is True
    assert res.current_ssid == "Office-5G"
    assert sleeps == [3.0, 1.0]
    assert any("name=Office-5G" in c for c in commands)


@pytest.mark.unit
def test_scheduler_sets_misfire_grace_and_coalesce():
    """无人值守调度必须配置 misfire_grace_time / coalesce / max_instances，防止休眠唤醒漏跑。"""
    scheduler = TaskScheduler()

    async def _noop(_payload):
        return None

    async def _run():
        await scheduler.add_job(JobSpec("job_1", "15 8 * * *", "test"), _noop)
        job = scheduler._scheduler.get_job("job_1")
        assert job is not None
        assert job.coalesce is True
        assert job.max_instances == 1
        assert job.misfire_grace_time >= 300

    asyncio.run(_run())


@pytest.mark.unit
def test_startup_recovers_interrupted_execution_logs_preserving_resume_plan(tmp_path: Path, monkeypatch):
    """进程异常重启后，残留的 running/paused 日志自动回收为 failed，且保留续跑快照。"""
    ctx = _make_ctx(tmp_path, monkeypatch)
    try:
        ctx.state_store.create_execution_log(
            ExecutionLogRecord(
                exec_id="sch_crash01",
                name="私有",
                type="scheduled_auto",
                target_id="builtin_private",
                status="running",
                reason="",
                created_at="2026-12-16 08:30:00",
                updated_at="2026-12-16 08:30:00",
            )
        )
        ctx.state_store.save_resume_plan("sch_crash01", {"name": "私有", "indicators": ["pri_a"]})
        recovered = ctx.state_store.recover_interrupted_execution_logs()
        assert recovered == 1
        rec = ctx.state_store.get_execution_log("sch_crash01")
        assert rec is not None
        assert rec.status == "failed"
        assert "自动结束运行态" in rec.reason
        assert ctx.state_store.get_resume_plan("sch_crash01") is not None
    finally:
        ctx.state_store.close()


@pytest.mark.unit
def test_unattended_boot_seeds_builtin_tasks_without_opening_ui(tmp_path: Path, monkeypatch):
    """无人值守冷启动直接调 _load_task_configs 时，内置公有/私有任务必须已自动初始化并可调度。"""
    ctx = _make_ctx(tmp_path, monkeypatch)
    try:
        ctx.state_store.save_workflow_config({
            "id": "wf_login", "name": "登录", "type": "login", "yaml_text": "name: 登录\ntype: login\nsteps: []\n"
        })
        ctx.state_store.save_workflow_config({
            "id": "wf_pub", "name": "日前出清", "type": "indicator", "yaml_text": "name: 日前出清\nscope: public\nsteps: []\n"
        })
        ctx.state_store.save_workflow_config({
            "id": "wf_pri", "name": "场站收益", "type": "indicator", "yaml_text": "name: 场站收益\nscope: private\nsteps: []\n"
        })
        tasks = _load_task_configs(ctx)
        ids = {t["id"] for t in tasks}
        assert BUILTIN_PUBLIC_ID in ids
        assert BUILTIN_PRIVATE_ID in ids
        pri = next(t for t in tasks if t["id"] == BUILTIN_PRIVATE_ID)
        assert pri["path_template"] == "私有数据/{YYYY-MM}"
    finally:
        ctx.state_store.close()


@pytest.mark.unit
def test_multi_station_wifi_test_does_not_fail_on_empty_default_ssid(tmp_path: Path, monkeypatch):
    """多场站模式下隐藏了默认随身 WiFi（wifiSsid=''），测试 WiFi 应复用已连或可见场站热点。"""
    import spider_gd.infrastructure.network as net_mod
    from spider_gd.infrastructure.network.wifi_connector import WifiConnectResult

    ctx = _make_ctx(tmp_path, monkeypatch)
    try:
        ctx.state_store.save_settings({
            "siteUrl": "https://pm.gd.csg.cn",
            "hardwareMode": "real",
            "multiStationEnabled": "true",
            "wifiAutoConnectEnabled": "true",
            "wifiInterfaceName": "WLAN 2",
            "wifiSsid": "",
            "stationProfiles": (
                '[{"id":"st_a","name":"阳江","wifiSsid":"MiFi-YJ","wifiPassword":"pw1","orgName":"阳江"},'
                '{"id":"st_b","name":"湛江","wifiSsid":"MiFi-ZJ","wifiPassword":"pw2","orgName":"湛江"}]'
            ),
        })
        prepared_calls: list[tuple[str, str, str]] = []

        class _FakeConn:
            def current_ssid(self, iface=""):
                return "Other-Net"

            def list_networks(self, iface=""):
                return [WifiNetwork(ssid="MiFi-ZJ", signal="88%")]

            def prepare(self, opts):
                prepared_calls.append((opts.interface_name, opts.ssid, opts.password))
                return WifiConnectResult(ok=True, target_ssid=opts.ssid, current_ssid=opts.ssid, message="ok")

        monkeypatch.setattr(net_mod, "WifiConnector", _FakeConn)
        ok, msg, _details = _prepare_real_wifi_connection(ctx)
        assert ok is True, msg
        assert prepared_calls == [("WLAN 2", "MiFi-ZJ", "pw2")]
    finally:
        ctx.state_store.close()


@pytest.mark.unit
def test_per_station_gap_fill_and_single_station_scoping_and_zero_station_private(tmp_path: Path, monkeypatch):
    """私有任务在 0 场站时归属私有作用域；多场站时每站仅补各自缺口且单站补缺也写入独立场站子目录。"""
    import sys as _sys

    tools_dir = str(Path(__file__).resolve().parents[2] / "tools")
    if tools_dir not in _sys.path:
        _sys.path.insert(0, tools_dir)
    from task_runner import TaskRunner

    ctx = _make_ctx(tmp_path, monkeypatch)
    try:
        ctx.state_store.save_workflow_config({
            "id": "pri_rev", "name": "场站结算", "type": "indicator",
            "yaml_text": "name: 场站结算\nscope: private\ndate_kind: day\nsteps: []\n",
        })
        ensure_builtin_tasks(ctx.state_store)

        # 0 场站时 builtin_private 不应被误归入公有作用域
        mat0 = build_overview_matrix(
            ctx.state_store,
            default_download_dir=str(tmp_path / "dl"),
            start_date=date(2026, 12, 14),
            end_date=date(2026, 12, 15),
            today=date(2026, 12, 16),
        )
        assert any(sc["kind"] == "private" for sc in mat0["scopes"])

        # 2 场站：阳江已有 12-14 缺 12-15，湛江已有 12-15 缺 12-14
        ctx.state_store.save_settings({
            "downloadDir": str(tmp_path / "dl"),
            "stationProfiles": (
                '[{"id":"st_yj","name":"阳江风电","wifiSsid":"YJ","orgName":"阳江"},'
                '{"id":"st_zj","name":"湛江光伏","wifiSsid":"ZJ","orgName":"湛江"}]'
            ),
        })
        (tmp_path / "dl" / "私有数据" / "2026-12" / "阳江风电").mkdir(parents=True, exist_ok=True)
        (tmp_path / "dl" / "私有数据" / "2026-12" / "湛江光伏").mkdir(parents=True, exist_ok=True)
        (tmp_path / "dl" / "私有数据" / "2026-12" / "阳江风电" / "场站结算_2026-12-14.csv").write_text(
            "时间,发电量\n01:00,123.4\n", encoding="utf-8"
        )
        (tmp_path / "dl" / "私有数据" / "2026-12" / "湛江光伏" / "场站结算_2026-12-15.csv").write_text(
            "时间,发电量\n01:00,456.7\n", encoding="utf-8"
        )
        pri_cfg = ctx.state_store.get_task_config(BUILTIN_PRIVATE_ID)
        assert pri_cfg is not None
        pri_cfg["retention_days"] = 3
        prepared, plan = prepare_gap_fill_task_config(
            ctx.state_store,
            pri_cfg,
            default_download_dir=str(tmp_path / "dl"),
            today=date(2026, 12, 16),
        )
        assert set(plan["needed_station_ids"]) == {"st_yj", "st_zj"}
        st_dates = prepared["station_indicator_dates"]
        assert st_dates["st_yj"]["pri_rev"] == ["2026-12-15"]
        assert st_dates["st_zj"]["pri_rev"] == ["2026-12-14"]

        # 单站补缺 (total=1) 也必须落进 阳江风电 子目录，防止 overview_matrix 认不出
        runner = TaskRunner(
            {"name": "私有", "builtin_role": "private", "ukey_station_ids": ["st_yj"], "_unattended": True},
            download_dir=str(tmp_path / "dl" / "私有数据" / "2026-12"),
            station_queue=[{"id": "st_yj", "name": "阳江风电"}],
        )
        assert asyncio.run(runner._use_station({"id": "st_yj", "name": "阳江风电"}, 0, 1)) == "ok"
        assert Path(runner.download_dir).name == "阳江风电"
    finally:
        ctx.state_store.close()


@pytest.mark.unit
def test_dual_nic_closure_validates_public_iface_and_upload_nic_selection(tmp_path: Path, monkeypatch):
    """外网网卡在 DualNicClosure 中核对默认路由，且上传网卡选择与办公 WiFi 一致。"""
    from spider_gd.infrastructure.network import network_validator as nv_mod

    monkeypatch.setattr(nv_mod, "run_ps", lambda _cmd: "True")
    monkeypatch.setattr(
        nv_mod,
        "run_ps_json",
        lambda _cmd: [
            {"DestinationPrefix": "10.0.0.5/32", "InterfaceAlias": "WLAN 2", "NextHop": "192.168.43.1"},
            {"DestinationPrefix": "0.0.0.0/0", "InterfaceAlias": "以太网", "NextHop": "192.168.1.1"},
        ],
    )
    report = NetworkValidator().validate(
        "pm.gd.csg.cn", ["10.0.0.5"], private_iface="WLAN 2", public_iface="办公WLAN"
    )
    assert report.routes_ok is True
    assert any("办公WLAN" in d and "0.0.0.0/0" in d for d in report.details)

    ctx = _make_ctx(tmp_path, monkeypatch)
    try:
        ctx.state_store.save_settings({
            "wifiInterfaceName": "WLAN 2",
            "publicNetworkType": "wifi",
            "publicInterfaceName": "办公WLAN",
        })
        assert resolve_upload_wifi_interface(ctx) == "办公WLAN"
        ctx.state_store.save_settings({"publicNetworkType": "ethernet"})
        assert resolve_upload_wifi_interface(ctx) == "WLAN 2"
    finally:
        ctx.state_store.close()


@pytest.mark.unit
def test_workflow_delete_prunes_builtin_and_virtual_health_and_routes(tmp_path: Path, monkeypatch):
    """删除被内置任务自动收录的指标不被 409 锁死；纯软件模式下 health 与双网卡校验均顺畅闭环。"""
    ctx = _make_ctx(tmp_path, monkeypatch)
    try:
        ctx.state_store.save_settings({
            "siteUrl": "http://127.0.0.1:18765/mock/portal/login",
            "hardwareMode": "virtual",
        })
        client = TestClient(create_app(ControlService(ctx)))
        save_res = client.put("/api/workflows/wf_temp", json={
            "name": "临时指标",
            "yaml_text": "name: 临时指标\nscope: public\nsteps: []\n",
        })
        assert save_res.status_code == 200
        pub = ctx.state_store.get_task_config(BUILTIN_PUBLIC_ID)
        assert pub is not None and "wf_temp" in pub["indicators"]

        del_res = client.delete("/api/workflows/wf_temp")
        assert del_res.status_code == 200
        pub_after = ctx.state_store.get_task_config(BUILTIN_PUBLIC_ID)
        assert pub_after is not None and "wf_temp" not in pub_after["indicators"]

        # 纯软件模式双网卡校验不再调用 Windows PowerShell 报错
        client.put("/api/network/route-rules", json={
            "rules": [{"domain_pattern": "pm.gd.csg.cn", "interface_name": "WLAN 2", "enabled": True}]
        })
        apply_res = client.post("/api/network/route-rules/apply")
        assert apply_res.status_code == 200
        assert apply_res.json()["status"] == "ok"
        assert apply_res.json()["applied"] == 1
    finally:
        ctx.state_store.close()


@pytest.mark.unit
def test_preflight_warns_partial_missing_ukey_in_all_mode_not_any_one(tmp_path: Path, monkeypatch):
    """station_mode='all' 缺 1 把 UKey 即点名提醒；station_mode='any_one' 只要有 1 把就绪即通过。"""
    import sys as _sys
    from spider_gd.infrastructure import hardware_provider as hp_mod

    ctx = _make_ctx(tmp_path, monkeypatch)
    try:
        ctx.state_store.save_settings({
            "siteUrl": "https://pm.gd.csg.cn",
            "hardwareMode": "real",
            "loginMode": "cert",
            "stationProfiles": (
                '[{"id":"s1","name":"阳江","wifiSsid":"YJ","orgName":"阳江公司"},'
                '{"id":"s2","name":"湛江","wifiSsid":"ZJ","orgName":"湛江公司"}]'
            ),
        })
        ctx.state_store.save_task_config({
            "id": "t_all", "name": "私有全部", "indicators": ["i1"], "station_mode": "all",
            "ukey_station_ids": ["s1", "s2"],
        })
        ctx.state_store.save_task_config({
            "id": "t_any", "name": "公有任一", "indicators": ["i1"], "station_mode": "any_one",
            "ukey_station_ids": [],
        })

        class _PartialProvider:
            is_virtual = False
            mode = "real"
            reason = "test"

            def current_ssid(self, iface=""):
                return "YJ"

            def list_wifi_networks(self, iface=""):
                return [WifiNetwork(ssid="YJ"), WifiNetwork(ssid="ZJ")]

            def probe_ukeys(self):
                return {
                    "ukeys": [{"id": "u1"}],
                    "certificates": [
                        {"thumbprint": "aa11", "organization": "阳江公司"},
                        {"thumbprint": "bb22", "organization": "湛江公司"},
                    ],
                }

            def silent_cert_thumbprints(self):
                return {"aa11"}  # 仅阳江 UKey 在线，湛江拔掉

        monkeypatch.setattr(hp_mod, "resolve_hardware_provider", lambda _ctx: _PartialProvider())
        monkeypatch.setattr(_sys, "platform", "win32")

        client = TestClient(create_app(ControlService(ctx)))
        res_all = client.get("/api/preflight/check?task_id=t_all").json()
        assert res_all["ok"] is False
        assert any(i["kind"] == "ukey" and "湛江" in i["detail"] for i in res_all["issues"])

        res_any = client.get("/api/preflight/check?task_id=t_any").json()
        assert res_any["ok"] is True
    finally:
        ctx.state_store.close()
