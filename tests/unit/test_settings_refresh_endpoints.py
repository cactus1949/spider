"""回归测试：WiFi 强制重扫（绕过冷却）与串口探测端点。"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from typing import Any

import pytest

from spider_gd.infrastructure.network import wifi_connector as wc
from spider_gd.infrastructure.network.wifi_connector import WifiConnector


@pytest.mark.unit
def test_trigger_windows_wlan_scan_respects_force_flag(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(wc.sys, "platform", "linux")
    assert wc._trigger_windows_wlan_scan(force=False) is False
    assert wc._trigger_windows_wlan_scan(force=True) is False


@pytest.mark.unit
def test_scan_networks_accepts_force_scan_kwarg():
    def runner(cmd: Sequence[str], **_: Any):
        args = list(cmd)
        if args[:4] == ["netsh", "wlan", "show", "networks"]:
            return subprocess.CompletedProcess(
                args, 0, stdout="SSID 1 : Station-A\n    Signal : 88%\n", stderr=""
            )
        if args[:4] == ["netsh", "wlan", "show", "interfaces"]:
            return subprocess.CompletedProcess(
                args, 0, stdout="Name : WLAN 2\nSSID : Station-A\n", stderr=""
            )
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    connector = WifiConnector(platform_name="Windows", runner=runner)
    nets, cur = connector.scan_networks("WLAN 2", force_scan=True)
    assert cur == "Station-A"
    assert len(nets) == 1
    assert nets[0].ssid == "Station-A"
    assert nets[0].current is True


@pytest.mark.unit
def test_workflow_run_request_accepts_force_rerun():
    from spider_gd.gateway.api.server import WorkflowRunRequest

    assert WorkflowRunRequest().force_rerun is False
    assert WorkflowRunRequest(force_rerun=True).force_rerun is True


@pytest.mark.unit
def test_post_builtin_task_stream_handles_force_rerun_without_name_error(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    """回归：POST /api/tasks/builtin_private/run/stream 传入 auto_fill_gaps 任务时不得抛 NameError(force_rerun)。"""
    from fastapi.testclient import TestClient

    from spider_gd.app import assemble
    from spider_gd.config.settings import load_config
    from spider_gd.gateway.api.server import create_app
    from spider_gd.gateway.control_service import ControlService

    home = tmp_path / "home"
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
        client = TestClient(app)
        # 默认 auto_fill_gaps=True，无指标缺口时直接走缺口短路回报 SSE task_done（不能再抛 NameError）
        res = client.post(
            "/api/tasks/builtin_private/run/stream",
            json={"force_rerun": False},
            headers={"Origin": "http://localhost:5173"},
        )
        assert res.status_code == 200, res.text
        assert res.headers.get("access-control-allow-origin") == "http://localhost:5173"
        assert "task_done" in res.text
    finally:
        ctx.state_store.close()

