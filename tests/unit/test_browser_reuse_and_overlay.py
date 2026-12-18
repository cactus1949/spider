"""回归测试：专用浏览器常驻复用、无感隔离世界鉴权、页签实时同步、401 自动重登分类与 WiFi 先扫后唤醒。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from spider_gd.core.crawler.shared_browser import (
    SharedBrowser,
    _build_auth_probe_expr,
    classify_page_kind,
)
from spider_gd.core.ukey_plan import prioritize_active_station, should_reuse_login
from spider_gd.infrastructure.network.wifi_wait import decode_ssid_name, wait_for_saved_ssid


class _FakeCdpSession:
    def __init__(self, probe_result: dict) -> None:
        self.probe_result = probe_result
        self.calls: list[tuple[str, dict]] = []
        self.detached = False

    async def send(self, method: str, params: dict | None = None):
        self.calls.append((method, params or {}))
        if method == "Page.getFrameTree":
            return {"frameTree": {"frame": {"id": "frame-1"}}}
        if method == "Page.createIsolatedWorld":
            return {"executionContextId": 42}
        if method == "Runtime.evaluate":
            return {"result": {"value": self.probe_result}}
        return {}

    async def detach(self) -> None:
        self.detached = True


class _FakeContext:
    def __init__(self, cdp: _FakeCdpSession) -> None:
        self._cdp = cdp
        self.pages: list = []
        self.cleared_cookies = False

    async def new_cdp_session(self, page):
        return self._cdp

    async def clear_cookies(self) -> None:
        self.cleared_cookies = True


class _FakePage:
    def __init__(self, url: str, context: _FakeContext) -> None:
        self.url = url
        self.context = context
        self._closed = False
        self._handlers: dict[str, list] = {}
        self.locator_called = False

    def is_closed(self) -> bool:
        return self._closed

    def on(self, event: str, fn) -> None:
        self._handlers.setdefault(event, []).append(fn)

    def emit_response(self, resp) -> None:
        for fn in self._handlers.get("response", []):
            fn(resp)

    def locator(self, selector: str):
        self.locator_called = True
        raise AssertionError("isolated_evaluate 成功时不应触发主世界 locator！")


class _FakeBrowser:
    def __init__(self, context: _FakeContext) -> None:
        self.contexts = [context]

    def is_connected(self) -> bool:
        return True


def test_active_session_persists_and_matches(tmp_path: Path) -> None:
    state_file = tmp_path / "browser.json"
    sb = SharedBrowser(config_path=state_file)
    sb.record_active_session(
        station_name="阳江一厂",
        ukey_serial="USB\\VID_1234&PID_5678\\001",
        wifi_ssid="YJ-WIFI-01",
        login_identity="广东阳江一厂",
    )
    assert sb.active_session_matches(station_name="阳江一厂", wifi_ssid="YJ-WIFI-01")
    assert not sb.active_session_matches(station_name="汕尾二厂", wifi_ssid="SW-WIFI-02")

    # 重新实例化后应能从磁盘恢复活跃会话
    sb2 = SharedBrowser(config_path=state_file)
    assert sb2.status()["active_session"]["station_name"] == "阳江一厂"
    assert sb2.active_session_matches(ukey_serial="usb\\vid_1234&pid_5678\\001")


def test_check_auth_uses_isolated_world_without_touching_locator(tmp_path: Path) -> None:
    cdp = _FakeCdpSession({
        "successVisible": True,
        "loginFormVisible": False,
        "errorModal": "",
        "identityCount": 1,
        "identityVisible": True,
        "identityText": "中广核阳江新能源有限公司",
    })
    ctx = _FakeContext(cdp)
    page = _FakePage("https://pm.gd.csg.cn/portal/#/powerEnterprise", ctx)
    ctx.pages.append(page)

    sb = SharedBrowser(config_path=tmp_path / "browser.json")
    sb._browser = _FakeBrowser(ctx)
    sb.sync_bound_page(page)

    async def _run():
        # 禁止 read_workbench_popup 调主世界 evaluate；测试桩无 evaluate 时直接返回 None
        res = await sb.check_auth(page)
        return res

    res = asyncio.run(_run())
    assert res["state"] == "authenticated"
    assert page.locator_called is False
    methods = [m for m, _ in cdp.calls]
    assert "Page.createIsolatedWorld" in methods
    assert "Runtime.evaluate" in methods


def test_passive_observer_flags_401_and_400_html(tmp_path: Path) -> None:
    cdp = _FakeCdpSession({"successVisible": True, "loginFormVisible": False, "errorModal": ""})
    ctx = _FakeContext(cdp)
    page = _FakePage("https://pm.gd.csg.cn/portal/#/powerEnterprise", ctx)
    ctx.pages.append(page)

    sb = SharedBrowser(config_path=tmp_path / "browser.json")
    sb._browser = _FakeBrowser(ctx)
    sb._busy = True
    sb.sync_bound_page(page)

    resp_401 = type("R", (), {
        "status": 401,
        "url": "https://pm.gd.csg.cn/api/v1/user/profile",
        "headers": {"content-type": "application/json"},
    })()
    page.emit_response(resp_401)
    assert "401" in sb.status()["session_invalidated_reason"]
    res = asyncio.run(sb.check_auth(page))
    assert res["state"] == "unauthenticated"

    resp_400 = type("R", (), {
        "status": 400,
        "url": "https://pm.gd.csg.cn/api/v1/export",
        "headers": {"content-type": "text/html; charset=utf-8"},
    })()
    page.emit_response(resp_400)
    assert sb.is_page_poisoned(page) is True
    sb._detach_passive_observers()
    assert not sb._passive_observers


def test_classify_page_kind_and_sync_from(tmp_path: Path) -> None:
    origin = "https://pm.gd.csg.cn"
    assert classify_page_kind("https://pm.gd.csg.cn/portal/#/powerEnterprise", origin) == "workbench"
    assert classify_page_kind("https://pm.gd.csg.cn/spot/#/price", origin) == "business"
    assert classify_page_kind("chrome-error://chromewebdata/", origin) == "error"
    assert classify_page_kind("about:blank", origin) == "blank"

    cdp = _FakeCdpSession({})
    ctx = _FakeContext(cdp)
    p1 = _FakePage("https://pm.gd.csg.cn/portal/#/powerEnterprise", ctx)
    p2 = _FakePage("https://pm.gd.csg.cn/spot/#/price", ctx)
    ctx.pages.extend([p1, p2])
    sb = SharedBrowser(config_path=tmp_path / "browser.json")
    sb._browser = _FakeBrowser(ctx)
    sb.sync_bound_page(p1)
    runner_stub = type("Runner", (), {"page": p2})()
    sb.sync_from(runner_stub)
    assert sb.page is p2


def test_should_reuse_login_and_prioritize_active_station() -> None:
    assert should_reuse_login(station_count=3, auth_state="authenticated", station_matched=True) is True
    assert should_reuse_login(station_count=1, auth_state="authenticated", station_matched=False) is False
    assert should_reuse_login(station_count=2, auth_state="authenticated", station_matched=None) is False
    assert should_reuse_login(station_count=1, auth_state="authenticated", station_matched=None) is True

    stations = [
        {"name": "阳江一厂", "wifi_ssid": "YJ-1", "device_id": "uk-1"},
        {"name": "汕尾二厂", "wifi_ssid": "SW-2", "device_id": "uk-2"},
        {"name": "湛江三厂", "wifi_ssid": "ZJ-3", "device_id": "uk-3"},
    ]
    reordered = prioritize_active_station(stations, {"station_name": "汕尾二厂", "wifi_ssid": "SW-2"})
    assert [s["name"] for s in reordered] == ["汕尾二厂", "阳江一厂", "湛江三厂"]


def test_wifi_wait_scans_first_and_wakes_only_when_missing() -> None:
    assert decode_ssid_name(r"\xe9\x98\xb3\xe6\xb1\x9f") == "阳江"

    # 1. 目标 SSID 已经在线可见 -> 绝不触发 wake
    wakes = []
    t = {"now": 0.0}
    res = wait_for_saved_ssid(
        "YJ-01",
        visible=lambda: ["YJ-01"],
        connect=lambda: True,
        timeout_sec=10.0,
        clock=lambda: t["now"],
        sleeper=lambda dt: t.__setitem__("now", t["now"] + dt),
        wake=lambda: wakes.append(1) or True,
    )
    assert res.ok is True
    assert wakes == []

    # 2. 首次扫不到 -> 触发一次 wake 后出现并连接
    wakes2 = []
    t2 = {"now": 0.0}
    res2 = wait_for_saved_ssid(
        "YJ-02",
        visible=lambda: ["YJ-02"] if wakes2 else [],
        connect=lambda: True,
        timeout_sec=10.0,
        clock=lambda: t2["now"],
        sleeper=lambda dt: t2.__setitem__("now", t2["now"] + dt),
        wake=lambda: wakes2.append(1) or True,
    )
    assert res2.ok is True
    assert len(wakes2) == 1

    # 3. 当前已连目标 SSID -> 直接跳过扫描与 wake
    wakes3 = []
    res3 = wait_for_saved_ssid(
        "YJ-03",
        visible=lambda: pytest.fail("已连目标 WiFi 时不应触发扫描"),
        connect=lambda: True,
        timeout_sec=10.0,
        clock=lambda: 0.0,
        sleeper=lambda _dt: None,
        current_ssid=lambda: "YJ-03",
        wake=lambda: wakes3.append(1) or True,
    )
    assert res3.ok is True
    assert res3.attempts == 0
    assert wakes3 == []


def test_task_retry_classifies_auth_expired_vs_gateway_400() -> None:
    from task_retry import FailureKind, classify_failure

    assert classify_failure("业务登录态已过期（HTTP 401）：/api/query") is FailureKind.AUTH_EXPIRED
    assert classify_failure("网关形态 HTTP 400（text/html）") is FailureKind.GATEWAY_400
    assert "localStorage" not in _build_auth_probe_expr(".ant-menu-horizontal")


def test_build_launch_args_bypasses_system_proxy_by_default(tmp_path: Path, monkeypatch) -> None:
    from spider_gd.core.crawler.shared_browser import _build_launch_args

    monkeypatch.delenv("SPIDER_BROWSER_USE_SYSTEM_PROXY", raising=False)
    args = _build_launch_args("chrome.exe", tmp_path, headless=False, cdp_port=59812)
    assert "--no-proxy-server" in args

    monkeypatch.setenv("SPIDER_BROWSER_USE_SYSTEM_PROXY", "1")
    args_proxy = _build_launch_args("chrome.exe", tmp_path, headless=False, cdp_port=59812)
    assert "--no-proxy-server" not in args_proxy


def test_emit_recovers_running_state_for_overlay_after_station_error(tmp_path: Path) -> None:
    sb = SharedBrowser(config_path=tmp_path / "browser.json")
    sb._run = {
        "id": "run-1",
        "name": "builtin_public",
        "state": "running",
        "reason": "",
        "step": 0,
        "pause_version": 0,
        "pause_requested": False,
        "station": "阳江明阳风电",
        "indicator": "",
        "step_label": "",
        "ruishu_fuse": None,
    }
    sb.emit({"event": "step_error", "error": "站点1失败"})
    assert sb._run["state"] == "failed"

    sb.emit({"event": "station_start", "name": "阳西光伏"})
    assert sb._run["state"] == "running"
    assert sb._run["station"] == "阳西光伏"

    sb.emit({"event": "ruishu_fuse_tripped", "reason": "HTTP 400"})
    assert sb._run["state"] == "failed"
    sb.emit({"event": "station_start", "name": "不应恢复"})
    assert sb._run["state"] == "failed"


def test_waiting_input_does_not_overwrite_error_pause_reason(tmp_path: Path) -> None:
    sb = SharedBrowser(config_path=tmp_path / "browser.json")
    sb._run = {
        "id": "run-2",
        "name": "builtin_public",
        "state": "running",
        "reason": "",
        "step": 0,
        "pause_version": 0,
        "pause_requested": False,
        "station": "阳西光伏",
        "indicator": "public_market_daily",
        "step_label": "",
        "ruishu_fuse": None,
    }
    sb.emit({"event": "error_pause", "error": "HTTP 400 查询参数日期非法"})
    sb.emit({"event": "waiting_input", "message": "已暂停整个任务，等待人工处理"})
    assert sb._run["state"] == "paused"
    assert "HTTP 400" in sb._run["reason"]


def test_apply_target_date_resolves_date_placeholder() -> None:
    from datetime import date
    from task_runner import apply_target_date_to_workflow

    cfg = {
        "name": "演练公有数据",
        "steps": [
            {"action": "fill", "selector": "#market-date", "value": "{date}"},
            {"action": "pick_date", "selector": ".el-date-editor input", "value": "{date}"},
        ],
    }
    resolved = apply_target_date_to_workflow(cfg, date(2026, 12, 17))
    assert resolved["steps"][0]["value"] == "2026-12-17"
    assert resolved["steps"][1]["value"] == "2026-12-17"


