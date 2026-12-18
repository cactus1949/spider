"""集成：Beta 重构核心能力（内置公有/私有任务、缺口状态、前置就绪检查、全操作执行日志、无限滚动边界、OpenAPI）。"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spider_gd.app import assemble
from spider_gd.config.settings import load_config
from spider_gd.gateway.api.server import create_app
from spider_gd.gateway.control_service import ControlService
from spider_gd.infrastructure.network.dual_nic_closure import (
    DualNicClosureReport,
    DualNicRuleResult,
)


@pytest.fixture
def api_env(tmp_path: Path, monkeypatch):
    home = tmp_path / "spider_home"
    data_dir = home / "downloads"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SPIDER_GD_HOME", str(home))
    monkeypatch.setenv("SPIDER_GD_CHANNEL", "beta")
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setenv("no_proxy", "*")

    settings = load_config("configs/mode_d_offline.yaml")
    settings.log.persist_to_file = False
    settings.storage.data_dir = str(data_dir)
    ctx = assemble(settings)
    ctx.state_store.save_settings({"downloadDir": str(data_dir)})
    app = create_app(ControlService(ctx))
    try:
        yield TestClient(app), ctx, data_dir
    finally:
        ctx.state_store.close()


@pytest.mark.integration
def test_openapi_schema_generates_cleanly(api_env):
    client, _ctx, _data_dir = api_env
    res = client.get("/openapi.json")
    assert res.status_code == 200
    schema = res.json()
    assert "/api/task-configs/builtin-status" in schema["paths"]
    assert "/api/preflight/check" in schema["paths"]
    assert "/api/overview/pack/stream" in schema["paths"]


@pytest.mark.integration
def test_builtin_tasks_seeded_protected_and_status_tracks_fill_rate(api_env):
    client, ctx, data_dir = api_env
    # 插入一个公有工作流和一个私有工作流
    pub_yaml = (
        "name: pub_price\n"
        "description: 日前节点电价\n"
        "category: 市场行情\n"
        "date_kind: day\n"
        "date_window:\n"
        "  start: -1\n"
        "  end: 0\n"
        "steps:\n"
        "  - action: navigate\n"
        "    url: http://127.0.0.1:18865/#/public\n"
        "  - action: export\n"
        "    selector: '#market-export'\n"
        "    file_pattern: '日前节点电价_{date}.xlsx'\n"
        "    output_subdir: '日前节点电价'\n"
    )
    priv_yaml = (
        "name: priv_settle\n"
        "description: 私有出清结果\n"
        "category: 场站私有\n"
        "requires_station: true\n"
        "steps:\n"
        "  - action: navigate\n"
        "    url: http://127.0.0.1:18865/#/private\n"
        "  - action: export\n"
        "    selector: '#market-export'\n"
        "    file_pattern: '私有出清_{date}.xlsx'\n"
        "    output_subdir: '私有出清'\n"
    )
    ctx.state_store.save_workflow_config(
        {"id": "pub_price", "name": "日前节点电价", "type": "indicator", "yaml_text": pub_yaml}
    )
    ctx.state_store.save_workflow_config(
        {"id": "priv_settle", "name": "私有出清结果", "type": "indicator", "yaml_text": priv_yaml}
    )
    ctx.state_store.save_settings(
        {
            "stationProfiles": json.dumps(
                [{"id": "st_1", "name": "阳江一厂", "wifi_ssid": "CGN-YJ01", "enabled": True}],
                ensure_ascii=False,
            )
        }
    )

    # 1) GET /api/task-configs 自动初始化并置顶 builtin_public / builtin_private
    res = client.get("/api/task-configs")
    assert res.status_code == 200
    tasks = res.json()
    assert len(tasks) >= 2
    assert tasks[0]["id"] == "builtin_public"
    assert tasks[0]["builtin_role"] == "public"
    assert tasks[0]["auto_fill_gaps"] is True
    assert "pub_price" in tasks[0]["indicators"]
    assert tasks[1]["id"] == "builtin_private"
    assert tasks[1]["builtin_role"] == "private"
    assert "priv_settle" in tasks[1]["indicators"]

    # 2) 内置任务禁止删除
    del_res = client.delete("/api/task-configs/builtin_public")
    assert del_res.status_code == 400

    # 3) 将公有任务保留期调为 2 天，写入全部 2 天文件后检查到位率变为 100%
    pub_task = dict(tasks[0])
    pub_task["retention_days"] = 2
    save_res = client.put("/api/task-configs/builtin_public", json=pub_task)
    assert save_res.status_code == 200

    st_before = client.get("/api/task-configs/builtin-status").json()
    assert st_before["items"]["builtin_public"]["fill_rate_pct"] == 0.0
    assert st_before["items"]["builtin_public"]["missing_cells"] == 2

    import openpyxl

    today = date.today()
    out_dir = data_dir / "日前节点电价"
    out_dir.mkdir(parents=True, exist_ok=True)
    for offset in (0, 1):
        d = (today - timedelta(days=offset)).isoformat()
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["时段", "节点电价"])
        for h in range(1, 25):
            ws.append([f"{h:02d}:00", 320.5 + h])
        wb.save(out_dir / f"日前节点电价_{d}.xlsx")

    st_after = client.get("/api/task-configs/builtin-status").json()
    assert st_after["items"]["builtin_public"]["fill_rate_pct"] == 100.0
    assert st_after["items"]["builtin_public"]["missing_cells"] == 0


@pytest.mark.integration
def test_preflight_check_mock_and_standalone_warnings(api_env, monkeypatch):
    import sys as _sys

    import spider_gd.infrastructure.network as net_mod
    import spider_gd.infrastructure.network.usb_devices as usb_mod
    import spider_gd.infrastructure.windows.cert_availability as cert_mod

    client, ctx, _data_dir = api_env

    # 场景 1: 指向本地模拟交易站 → 免 WiFi / 免 UKey，直接通过
    ctx.state_store.save_settings({"siteUrl": "http://127.0.0.1:18865/#/login"})
    res_mock = client.get("/api/preflight/check")
    assert res_mock.status_code == 200
    body_mock = res_mock.json()
    assert body_mock["ok"] is True

    # 场景 2: 指向正式专网 + 无工作站 + WiFi 未连接 + Windows UKey 未插入 → 双重清晰提示
    ctx.state_store.save_settings(
        {
            "siteUrl": "https://pm.gd.csg.cn",
            "wifiSsid": "CGN-Private-01",
            "workbenchEnabled": "false",
            "loginMode": "cert",
        }
    )

    class _FakeWifi:
        def current_ssid(self, _iface: str = "") -> str:
            return "Office-Public"

    monkeypatch.setattr(net_mod, "WifiConnector", _FakeWifi)
    monkeypatch.setattr(_sys, "platform", "win32")
    monkeypatch.setattr(
        usb_mod,
        "probe_ukeys",
        lambda: {"ukeys": [], "certificates": [], "devices": [], "distinguishable": False, "summary": "", "error": ""},
    )
    monkeypatch.setattr(cert_mod, "silent_thumbprints", lambda: set())

    res_real = client.get("/api/preflight/check")
    assert res_real.status_code == 200
    body_real = res_real.json()
    assert body_real["ok"] is False
    assert body_real["standalone_mode"] is True
    kinds = {item["kind"] for item in body_real["issues"]}
    assert kinds == {"wifi", "ukey"}

    # 场景 3: WiFi 到位 + UKey 插入但插入了错误场站的证书 → 报“UKey 与任务场站不匹配”
    ctx.state_store.save_settings(
        {
            "stationProfiles": json.dumps(
                [{"id": "st_1", "name": "阳江一厂", "org_name": "中广核阳江一厂", "wifi_ssid": "CGN-Private-01"}],
                ensure_ascii=False,
            )
        }
    )

    class _ReadyWifi:
        def current_ssid(self, _iface: str = "") -> str:
            return "CGN-Private-01"

    monkeypatch.setattr(net_mod, "WifiConnector", _ReadyWifi)
    monkeypatch.setattr(
        usb_mod,
        "probe_ukeys",
        lambda: {
            "ukeys": [{"vid": "096E", "pid": "0317"}],
            "certificates": [{"thumbprint": "AABBCC", "organization": "广东其他电厂"}],
            "devices": [],
            "distinguishable": True,
            "summary": "",
            "error": "",
        },
    )
    monkeypatch.setattr(cert_mod, "silent_thumbprints", lambda: {"aabbcc"})
    res_mismatch = client.get("/api/preflight/check")
    assert res_mismatch.status_code == 200
    body_mismatch = res_mismatch.json()
    assert body_mismatch["ok"] is False
    assert any("不匹配" in item["title"] for item in body_mismatch["issues"])


@pytest.mark.integration
def test_overview_pack_network_route_and_workbench_record_execution_logs(api_env, tmp_path: Path, monkeypatch):
    import spider_gd.app as app_module
    import spider_gd.infrastructure.network as net_mod

    client, ctx, data_dir = api_env

    # 1) 总览打包导出（记入 execution_logs）
    sample_file = data_dir / "sample.xlsx"
    sample_file.write_bytes(b"PK\x03\x04hello")
    export_dir = data_dir.parent / "export_out"
    export_dir.mkdir(parents=True, exist_ok=True)

    pack_res = client.post(
        "/api/overview/pack",
        json={
            "items": [{"file_path": str(sample_file), "owner": "公有数据", "indicator": "测试指标", "date": "2026-12-15"}],
            "mode": "zip",
            "layout": "station_indicator",
            "target_path": str(export_dir),
            "filename": "test_pack.zip",
        },
    )
    assert pack_res.status_code == 200
    assert pack_res.json()["ok"] is True

    # 2) 双网卡分流校验记入 execution_logs
    monkeypatch.setattr(app_module, "prepare_wifi_connection", lambda *_: (True, "已连随身 WiFi", ["当前 SSID: CGN-01"]))

    class _FakeClosure:
        def __init__(self, **_kwargs):
            pass

        def apply_rules(self, _rules):
            return DualNicClosureReport(
                status="ok",
                applied=1,
                message="1 条分流闭环通过",
                details=["pm.gd.csg.cn -> WLAN"],
                results=[
                    DualNicRuleResult(
                        domain="pm.gd.csg.cn",
                        interface_name="WLAN",
                        status="ok",
                        expected_ssid="CGN-01",
                        current_ssid="CGN-01",
                        resolved_ips=["10.1.2.3"],
                        stale_ips=[],
                        gateway="192.168.43.1",
                        private_ok=True,
                        public_ok=True,
                        routes_ok=True,
                        error="",
                    )
                ],
            )

    monkeypatch.setattr(net_mod, "DualNicClosure", _FakeClosure)
    route_res = client.post("/api/network/route-rules/apply")
    assert route_res.status_code == 200
    assert route_res.json()["status"] == "ok"

    # 3) 工作台同步场站档案记入 execution_logs
    class _FakeWbClient:
        enabled = True

        def sync_profiles(self, _profiles):
            return {"count": 2, "status": "ok"}

    monkeypatch.setattr(app_module, "build_workbench_client", lambda *_a, **_kw: _FakeWbClient())
    wb_res = client.post("/api/workbench/sync-profiles")
    assert wb_res.status_code == 200
    assert wb_res.json()["ok"] is True

    # 校验全部写入 execution_logs 且支持按 type 筛选
    all_logs = client.get("/api/execution-logs?page=1&page_size=50").json()
    log_types = {item["type"] for item in all_logs["items"]}
    assert {"overview_pack", "network_route", "workbench"}.issubset(log_types)

    pack_logs = client.get("/api/execution-logs?type=overview_pack").json()
    assert pack_logs["total"] == 1
    assert pack_logs["items"][0]["status"] == "success"

    net_logs = client.get("/api/execution-logs?type=network_route").json()
    assert net_logs["total"] == 1
    assert "闭环通过" in net_logs["items"][0]["reason"]


@pytest.mark.integration
def test_overview_matrix_past_clamp_and_future_unlimited(api_env):
    client, _ctx, _data_dir = api_env
    # 过去被 2000-01-01 截断
    r_past = client.get("/api/overview/matrix?start=1999-12-01&end=2000-01-10")
    assert r_past.status_code == 200
    assert r_past.json()["start"] == "2000-01-01"
    assert r_past.json()["end"] == "2000-01-10"

    # 未来不设限（例如 2032 年）
    r_future = client.get("/api/overview/matrix?start=2032-01-01&end=2032-01-31")
    assert r_future.status_code == 200
    assert r_future.json()["start"] == "2032-01-01"
    assert r_future.json()["end"] == "2032-01-31"
    assert len(r_future.json()["dates"]) == 31
