"""单测：软硬件解耦边界（软件无硬件独立测试 vs 硬件独立自检）。"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spider_gd.app import assemble, build_workbench_client, ensure_dual_nic_ready, prepare_wifi_connection
from spider_gd.config.settings import load_config
from spider_gd.core.station_profile import parse_station_profiles
from spider_gd.gateway.api.server import create_app
from spider_gd.gateway.control_service import ControlService
from spider_gd.infrastructure.hardware_provider import (
    RealHardwareProvider,
    VirtualHardwareProvider,
    resolve_hardware_mode,
    resolve_hardware_provider,
)


def _make_ctx(tmp_path: Path, monkeypatch, channel: str = "beta"):
    home = tmp_path / "home"
    data_dir = home / "downloads"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SPIDER_GD_HOME", str(home))
    monkeypatch.setenv("SPIDER_GD_CHANNEL", channel)
    monkeypatch.delenv("SPIDER_HARDWARE_MODE", raising=False)
    settings = load_config("configs/mode_d_offline.yaml")
    settings.log.persist_to_file = False
    settings.storage.data_dir = str(data_dir)
    return assemble(settings)


@pytest.mark.unit
def test_hardware_mode_resolution_priority(tmp_path: Path, monkeypatch) -> None:
    ctx = _make_ctx(tmp_path, monkeypatch)
    try:
        # 1) 默认指向正式站点 -> real
        ctx.state_store.save_settings({"siteUrl": "https://pm.gd.csg.cn", "hardwareMode": "auto"})
        info = resolve_hardware_mode(ctx)
        assert info.mode == "real"
        assert info.reason == "default"
        assert isinstance(resolve_hardware_provider(ctx), RealHardwareProvider)

        # 2) auto 模式下指向本机模拟交易站 -> 自动切 virtual，免硬件阻断
        ctx.state_store.save_settings({"siteUrl": "http://127.0.0.1:18865/#/login", "hardwareMode": "auto"})
        info_mock = resolve_hardware_mode(ctx)
        assert info_mock.mode == "virtual"
        assert info_mock.reason == "local_mock_site"
        assert isinstance(resolve_hardware_provider(ctx), VirtualHardwareProvider)

        # 3) 正式站点显式切 hardwareMode=virtual -> 纯软件测试模式
        ctx.state_store.save_settings({"siteUrl": "https://pm.gd.csg.cn", "hardwareMode": "virtual"})
        info_set = resolve_hardware_mode(ctx)
        assert info_set.mode == "virtual"
        assert info_set.reason == "setting"

        # 4) 环境变量最高优先级（CI / 独立脚本一键切换）
        monkeypatch.setenv("SPIDER_HARDWARE_MODE", "real")
        info_env = resolve_hardware_mode(ctx)
        assert info_env.mode == "real"
        assert info_env.reason == "env"
    finally:
        ctx.state_store.close()


@pytest.mark.unit
def test_software_only_mode_bypasses_all_physical_hardware(tmp_path: Path, monkeypatch) -> None:
    ctx = _make_ctx(tmp_path, monkeypatch)
    try:
        # 配满真实场景才会有的 WiFi / 双网卡 / 多场站 / 工作台配置
        ctx.state_store.save_settings({
            "siteUrl": "http://127.0.0.1:18865/#/login",
            "hardwareMode": "auto",
            "wifiAutoConnectEnabled": "true",
            "wifiSsid": "CGN-Private-01",
            "wifiInterfaceName": "WLAN 2",
            "workbenchEnabled": "true",
            "stationProfiles": json.dumps([
                {"id": "st1", "name": "阳江一厂", "orgName": "阳江", "wifiSsid": "CGN-YJ01"},
                {"id": "st2", "name": "湛江二厂", "orgName": "湛江", "wifiSsid": "CGN-ZJ02"},
            ], ensure_ascii=False),
        })
        ctx.state_store.save_route_rules([
            {"domain_pattern": "pm.gd.csg.cn", "interface_name": "WLAN 2", "expected_ssid": "CGN-Private-01", "enabled": True}
        ])

        # 即使没有任何真实 WiFi/双网卡/UKey/ESP32，所有前置调用都无阻塞通过
        wifi_ok, wifi_msg, _ = prepare_wifi_connection(ctx)
        assert wifi_ok is True
        assert "纯软件" in wifi_msg

        nic_ok, nic_msg, _ = ensure_dual_nic_ready(ctx)
        assert nic_ok is True
        assert "纯软件" in nic_msg

        wb = build_workbench_client(ctx, require_enabled=True)
        assert wb is not None
        assert wb.wake_by_ssid("CGN-YJ01").ok is True

        provider = resolve_hardware_provider(ctx)
        profiles = parse_station_profiles(ctx.state_store.get_setting("stationProfiles") or "")
        plan = provider.plan_stations(profiles, selected_ids=[], mode="scheduled", station_mode="all")
        assert plan.started is True
        assert [row["id"] for row in plan.runnable] == ["st1", "st2"]

        # TaskRunner 在注入虚拟硬件层后，切场站 WiFi 也不碰操作系统网卡
        tools_dir = str(Path(__file__).resolve().parents[2] / "tools")
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        from task_runner import TaskRunner

        runner = TaskRunner({"name": "demo"}, download_dir=str(ctx.settings.storage.data_dir), hardware_provider=provider)
        res = asyncio.run(runner._connect_station_wifi("阳江一厂", "CGN-YJ01", ""))
        assert res == "ok"
    finally:
        ctx.state_store.close()


@pytest.mark.unit
def test_hardware_mode_and_independent_self_test_api(tmp_path: Path, monkeypatch) -> None:
    ctx = _make_ctx(tmp_path, monkeypatch)
    try:
        ctx.state_store.save_settings({
            "siteUrl": "http://127.0.0.1:18865/#/login",
            "hardwareMode": "virtual",
            "stationProfiles": json.dumps([
                {"id": "st1", "name": "阳江一厂", "orgName": "阳江", "wifiSsid": "CGN-YJ01"}
            ], ensure_ascii=False),
        })
        app = create_app(ControlService(ctx))
        client = TestClient(app)

        m = client.get("/api/hardware/mode")
        assert m.status_code == 200
        assert m.json()["mode"] == "virtual"

        st = client.post("/api/hardware/self-test")
        assert st.status_code == 200
        body = st.json()
        assert body["mode"] == "virtual"
        assert body["ok"] is True
        comps = {c["component"] for c in body["checks"]}
        assert comps == {"wifi", "ukey", "workbench", "dual_nic"}

        # 自检结果也会记入执行日志
        logs = client.get("/api/execution-logs?type=network_route").json()
        assert logs["total"] >= 1
        assert "硬件自检" in logs["items"][0]["name"]
    finally:
        ctx.state_store.close()


@pytest.mark.unit
def test_wifi_first_prewake_and_dual_nic_refresh_on_station_switch(tmp_path: Path, monkeypatch) -> None:
    """WiFi 搜得到时不惊动工作台；切换新场站 WiFi 后自动刷新双网卡 /32 路由。"""
    import spider_gd.infrastructure.network.wifi_connector as wifi_mod
    from spider_gd.infrastructure.network.wifi_connector import WifiNetwork

    tools_dir = str(Path(__file__).resolve().parents[2] / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    from task_runner import TaskRunner

    ctx = _make_ctx(tmp_path, monkeypatch)
    try:
        # 1) 多场站模式跳过全局单 SSID 阻塞预检
        ctx.state_store.save_settings({
            "siteUrl": "https://pm.gd.csg.cn",
            "hardwareMode": "real",
            "multiStationEnabled": "true",
            "stationProfiles": json.dumps([
                {"id": "st1", "name": "阳江一厂", "wifiSsid": "CGN-YJ01"},
                {"id": "st2", "name": "湛江二厂", "wifiSsid": "CGN-ZJ02"},
            ], ensure_ascii=False),
        })
        ok, msg, _ = ensure_dual_nic_ready(ctx)
        assert ok is True
        assert "多场站" in msg

        # 2) WiFi-first prewake：CGN-ZJ02 已在本地扫描结果中，不应调用工作台 prewake
        prewake_calls: list[str] = []

        class _SpyWorkbench:
            enabled = True

            def prewake_by_ssid(self, ssid: str, **_kw):
                prewake_calls.append(ssid)
                return type("R", (), {"ok": True, "status": "online", "message": "ok"})()

        class _VisibleWifi:
            def current_ssid(self, _iface: str = "") -> str:
                return "CGN-YJ01"

            def list_networks(self, _iface: str = "") -> list[WifiNetwork]:
                return [
                    WifiNetwork(ssid="CGN-YJ01", signal="90%", security="WPA2", current=True),
                    WifiNetwork(ssid="CGN-ZJ02", signal="85%", security="WPA2", current=False),
                ]

        monkeypatch.setattr(wifi_mod, "WifiConnector", _VisibleWifi)

        refreshed_ssids: list[str] = []

        async def _run_checks():
            runner = TaskRunner(
                {"name": "t"},
                download_dir=str(ctx.settings.storage.data_dir),
                workbench_client=_SpyWorkbench(),
                route_refresher=lambda ssid: (refreshed_ssids.append(ssid) or True, f"已刷新 {ssid}", []),
            )
            runner._schedule_prewake_station({"name": "湛江二厂", "wifi_ssid": "CGN-ZJ02"}, lambda *_a, **_k: None)
            if runner._prewake_tasks:
                await asyncio.gather(*runner._prewake_tasks)
            # 确认已连接的站也会触发 route_refresher 保证 /32 路由指向当前网关
            outcome = await runner._connect_station_wifi("阳江一厂", "CGN-YJ01", "")
            assert outcome == "ok"

        asyncio.run(_run_checks())
        assert prewake_calls == []
        assert refreshed_ssids == ["CGN-YJ01"]
    finally:
        ctx.state_store.close()


@pytest.mark.unit
def test_preflight_wifi_visibility_public_any_one_vs_private_all(tmp_path: Path, monkeypatch) -> None:
    """WiFi 搜得到即就绪：公有任务任意 1 台可见即通过，私有任务精确点名未开机的场站。"""
    import spider_gd.infrastructure.network as net_mod
    from spider_gd.infrastructure.network.wifi_connector import WifiNetwork

    ctx = _make_ctx(tmp_path, monkeypatch)
    try:
        ctx.state_store.save_settings({
            "siteUrl": "https://pm.gd.csg.cn",
            "hardwareMode": "real",
            "workbenchEnabled": "false",
            "loginMode": "password",
            "stationProfiles": json.dumps([
                {"id": "st1", "name": "阳江一厂", "wifiSsid": "CGN-YJ01"},
                {"id": "st2", "name": "湛江二厂", "wifiSsid": "CGN-ZJ02"},
            ], ensure_ascii=False),
        })
        ctx.state_store.save_task_config({
            "id": "pub_t",
            "name": "公有测试",
            "station_mode": "any_one",
            "ukey_station_ids": ["st1", "st2"],
            "indicators": ["wf1"],
        })
        ctx.state_store.save_task_config({
            "id": "pri_t",
            "name": "私有测试",
            "station_mode": "all",
            "ukey_station_ids": ["st1", "st2"],
            "indicators": ["wf2"],
        })

        # 模拟现场：办公网连着，旁边只搜得到 CGN-YJ01，CGN-ZJ02 没开机
        class _PartialWifi:
            def current_ssid(self, _iface: str = "") -> str:
                return "Office-LAN"

            def list_networks(self, _iface: str = "") -> list[WifiNetwork]:
                return [WifiNetwork(ssid="CGN-YJ01", signal="88%", security="WPA2", current=False)]

        monkeypatch.setattr(net_mod, "WifiConnector", _PartialWifi)
        client = TestClient(create_app(ControlService(ctx)))

        # 公有任务：有 1 台随身 WiFi 搜得到 -> 直接通过，无需工作台！
        res_pub = client.get("/api/preflight/check?task_id=pub_t").json()
        assert res_pub["ok"] is True

        # 私有任务：CGN-ZJ02 搜不到 -> 精确提示湛江二厂没开机
        res_pri = client.get("/api/preflight/check?task_id=pri_t").json()
        assert res_pri["ok"] is False
        assert any("湛江二厂" in item["detail"] for item in res_pri["issues"])
    finally:
        ctx.state_store.close()


@pytest.mark.unit
def test_office_wifi_password_masking_and_auto_connect(tmp_path: Path, monkeypatch) -> None:
    """办公室 WiFi 密码走掩码保护，且在办公无线网卡上真正执行自动连接。"""
    import spider_gd.infrastructure.network as net_mod
    from spider_gd.app import prepare_public_wifi_connection
    from spider_gd.infrastructure.network.wifi_connector import WifiConnectResult

    ctx = _make_ctx(tmp_path, monkeypatch)
    try:
        client = TestClient(create_app(ControlService(ctx)))
        # 1) 保存办公 WiFi + 密码，回读必须掩码，留空保存不覆盖已存密码
        put1 = client.put("/api/settings", json={
            "settings": {
                "siteUrl": "https://pm.gd.csg.cn",
                "hardwareMode": "real",
                "publicNetworkType": "wifi",
                "publicInterfaceName": "WLAN",
                "publicWifiSsid": "CGN-Office-5G",
                "publicWifiPassword": "office-secret-123",
            }
        })
        assert put1.status_code == 200
        assert put1.json()["settings"]["publicWifiPassword"] == "******"

        got = client.get("/api/settings").json()["settings"]
        assert got["publicWifiPassword"] == "******"

        # 再次保存其他字段且 publicWifiPassword 留空 -> 原密码保留
        client.put("/api/settings", json={"settings": {"publicWifiPassword": "", "publicWifiSsid": "CGN-Office-5G"}})
        assert ctx.state_store.get_setting("publicWifiPassword") == "office-secret-123"

        # 2) prepare_public_wifi_connection 真实用办公无线网卡 + SSID + 明文密码发起连接
        captured: list[tuple[str, str, str]] = []

        class _SpyConnector:
            def prepare(self, opts):
                captured.append((opts.interface_name, opts.ssid, opts.password))
                return WifiConnectResult(ok=True, target_ssid=opts.ssid, current_ssid=opts.ssid, message="ok", details=[])

        monkeypatch.setattr(net_mod, "WifiConnector", _SpyConnector)
        ok, _msg, _details = prepare_public_wifi_connection(ctx)
        assert ok is True
        assert captured == [("WLAN", "CGN-Office-5G", "office-secret-123")]
    finally:
        ctx.state_store.close()
