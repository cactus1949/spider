"""cert_dialog 单元与子进程隔离协议测试。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from spider_gd.infrastructure.windows import cert_dialog


def test_parse_subprocess_result_reads_last_json_line() -> None:
    stdout = (
        "some debug line\n"
        + json.dumps(
            {
                "ok": True,
                "reason": "",
                "row_index": 1,
                "absent": False,
                "needs_windows": True,
            },
            ensure_ascii=False,
        )
        + "\n"
    )
    res = cert_dialog._parse_subprocess_result(stdout, 0)
    assert res == cert_dialog.CertDialogResult(
        ok=True, reason="", row_index=1, absent=False, needs_windows=True
    )


def test_parse_subprocess_result_handles_native_crash_exit() -> None:
    res = cert_dialog._parse_subprocess_result("", -1073741819)
    assert res.ok is False
    assert res.absent is False
    assert res.needs_windows is True
    assert "-1073741819" in res.reason


def test_confirm_on_windows_skips_subprocess_when_no_dialog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cert_dialog, "_has_cert_dialog_window", lambda: False)
    called = False

    def _boom(_keyword: str) -> cert_dialog.CertDialogResult:
        nonlocal called
        called = True
        return cert_dialog.CertDialogResult(False, "should not run")

    monkeypatch.setattr(cert_dialog, "_confirm_via_subprocess", _boom)
    res = cert_dialog._confirm_on_windows("示例发电一有限公司")
    assert res.absent is True
    assert res.ok is False
    assert called is False


def test_confirm_on_windows_routes_subprocess_vs_frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cert_dialog, "_has_cert_dialog_window", lambda: True)
    monkeypatch.setattr(
        cert_dialog,
        "_confirm_via_subprocess",
        lambda kw: cert_dialog.CertDialogResult(True, f"sub:{kw}", 0, needs_windows=True),
    )
    monkeypatch.setattr(
        cert_dialog,
        "_confirm_on_windows_inproc",
        lambda kw: cert_dialog.CertDialogResult(True, f"inproc:{kw}", 0, needs_windows=True),
    )

    monkeypatch.delattr(cert_dialog.sys, "frozen", raising=False)
    assert cert_dialog._confirm_on_windows("场站一").reason == "sub:场站一"

    monkeypatch.setattr(cert_dialog.sys, "frozen", True, raising=False)
    assert cert_dialog._confirm_on_windows("场站一").reason == "inproc:场站一"


def test_find_dialog_ignores_browser_and_console_fallback() -> None:
    browser = SimpleNamespace(
        Name="广东电力交易 - 证书登录 - Chrome",
        ClassName="Chrome_WidgetWin_1",
    )
    console = SimpleNamespace(Name="证书助手终端", ClassName="ConsoleWindowClass")
    helper = SimpleNamespace(Name="模拟 UKey 证书助手", ClassName="TkTopLevel")
    real_dialog = SimpleNamespace(Name="证书选择", ClassName="SpiderMockCertDialog")
    root = SimpleNamespace(GetChildren=lambda: [browser, console, helper, real_dialog])
    assert cert_dialog._find_dialog(root) is real_dialog

    root_no_dialog = SimpleNamespace(GetChildren=lambda: [browser, console, helper])
    assert cert_dialog._find_dialog(root_no_dialog) is None

    win32_fallback = SimpleNamespace(Name="选择数字证书", ClassName="#32770")
    root_win32 = SimpleNamespace(GetChildren=lambda: [browser, helper, win32_fallback])
    assert cert_dialog._find_dialog(root_win32) is win32_fallback


def test_row_texts_deduplicates_column_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    item = SimpleNamespace(Name="张三", ControlTypeName="ListItemControl")
    children = [
        item,
        SimpleNamespace(Name="张三", ControlTypeName="TextControl"),
        SimpleNamespace(Name="示例发电一有限公司", ControlTypeName="TextControl"),
        SimpleNamespace(Name="2027-12-31", ControlTypeName="TextControl"),
        SimpleNamespace(Name="NETCA", ControlTypeName="TextControl"),
    ]
    monkeypatch.setattr(cert_dialog, "_walk", lambda _node: children)
    assert cert_dialog._row_texts(item) == [
        "张三",
        "示例发电一有限公司",
        "2027-12-31",
        "NETCA",
    ]
