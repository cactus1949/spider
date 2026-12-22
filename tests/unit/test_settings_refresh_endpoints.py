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
