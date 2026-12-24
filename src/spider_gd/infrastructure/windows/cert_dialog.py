"""原生证书选择窗口：只在唯一一行对上单位之后才点确定。

Windows 上的点击要到现场用 UI Automation 验收。这里的匹配可以在任何系统上测。
"""

from __future__ import annotations

import argparse
import contextlib
import json
import subprocess
import sys
import threading
from dataclasses import asdict, dataclass

from spider_gd.core.station_profile import org_name_matches


@dataclass(frozen=True)
class CertDialogRow:
    """证书窗口表格里的一行。

    Args:
        issued_to: 颁发给。
        org_name: 单位。窗口可能把末尾截成省略号。
        expires: 截止日期。
        issuer: 颁发者。

    Examples:
        >>> CertDialogRow("用户", "阳江公司", "2027-01-01", "NETCA").org_name
        '阳江公司'
    """

    issued_to: str
    org_name: str
    expires: str = ""
    issuer: str = ""


@dataclass(frozen=True)
class CertDialogResult:
    """一次证书窗口操作的结果。

    Args:
        ok: 已经选中唯一行并点了确定。
        reason: 没点确定的原因。
        row_index: 选中的行，从 0 计。没选中时为 None。
        absent: 这段时间里没有出现证书窗口。
        needs_windows: 匹配逻辑之外的真实点击还没在这台机器上做过。

    Examples:
        >>> CertDialogResult(False, "证书窗口有多行匹配", None).ok
        False
    """

    ok: bool
    reason: str
    row_index: int | None = None
    absent: bool = False
    needs_windows: bool = False


def match_dialog_row(rows: list[CertDialogRow], keyword: str) -> CertDialogResult:
    """在证书窗口里找唯一对得上单位的一行。

    对不上或不只一行时，不返回可以点击的行。

    Args:
        rows: 当前表格行。
        keyword: 场站保存的单位关键字。

    Returns:
        CertDialogResult: 唯一命中时 ``ok`` 仍为 False，调用方点完确定后再标成功。
        ``row_index`` 有值才允许点确定。

    Examples:
        >>> rows = [
        ...     CertDialogRow("甲", "阳江公司", "2027", "NETCA"),
        ...     CertDialogRow("乙", "韶关公司", "2027", "NETCA"),
        ... ]
        >>> match_dialog_row(rows, "阳江").row_index
        0
        >>> match_dialog_row(rows, "公司").row_index is None
        True
    """
    hits = [
        index for index, row in enumerate(rows)
        if org_name_matches(keyword, row.org_name)
    ]
    if len(hits) == 1:
        return CertDialogResult(False, "", hits[0])
    if not hits:
        return CertDialogResult(False, "证书窗口没有匹配的单位")
    return CertDialogResult(False, "证书窗口有多行匹配")


_COLUMNS = ("颁发给", "单位", "截止日期", "颁发者")


def assemble_certificate_rows(
    headers: list[str],
    row_cells: list[list[str]],
) -> list[CertDialogRow]:
    """按证书窗口的四列表头把单元格收成行。

    缺任何一列表头时返回空列表，调用方就不能点确定。

    Args:
        headers: 表头原文，顺序与窗口一致。
        row_cells: 每一行的单元格文字。

    Returns:
        list[CertDialogRow]: 能对上四列的行。

    Examples:
        >>> rows = assemble_certificate_rows(
        ...     ["颁发给", "单位", "截止日期", "颁发者"],
        ...     [["甲", "单位甲公司", "2031-01-01", "NETCA"]],
        ... )
        >>> rows[0].org_name
        '单位甲公司'
        >>> assemble_certificate_rows(["颁发给"], [["甲"]])
        []
    """
    index = {title: pos for pos, title in enumerate(headers)}
    if any(title not in index for title in _COLUMNS):
        return []
    rows: list[CertDialogRow] = []
    for cells in row_cells:
        def cell(title: str, cells: list[str] = cells) -> str:
            pos = index[title]
            return cells[pos] if pos < len(cells) else ""

        if not any(cell(title).strip() for title in _COLUMNS):
            continue
        rows.append(CertDialogRow(
            cell("颁发给"), cell("单位"), cell("截止日期"), cell("颁发者"),
        ))
    return rows


def apply_dialog_choice(
    rows: list[CertDialogRow],
    keyword: str,
    select,
    selected,
    invoke_ok,
    invoke_cancel,
) -> CertDialogResult:
    """选中唯一一行，确认它仍然选中，再点确定。

    对不上、有多行、或选中没有保持时，点取消把窗口放掉，不点确定。

    Args:
        rows: 已经读出的证书行。
        keyword: 场站单位关键字。
        select: 按行号选中。
        selected: 返回这一行现在是不是仍被选中。
        invoke_ok: 点击确定。
        invoke_cancel: 点击取消。

    Returns:
        CertDialogResult: 只有确定已经被点下时 ``ok`` 为 True。

    Examples:
        >>> rows = [
        ...     CertDialogRow("甲", "单位甲公司", "2031-01-01", "NETCA"),
        ...     CertDialogRow("乙", "单位乙公司", "2031-01-01", "NETCA"),
        ... ]
        >>> chosen = {}
        >>> result = apply_dialog_choice(
        ...     rows, "单位甲",
        ...     lambda index: chosen.__setitem__("index", index),
        ...     lambda index: chosen.get("index") == index,
        ...     lambda: chosen.__setitem__("ok", True),
        ...     lambda: chosen.__setitem__("cancel", True),
        ... )
        >>> result.ok and chosen["ok"] and not chosen.get("cancel")
        True
    """
    matched = match_dialog_row(rows, keyword)

    def cancel() -> None:
        try:
            invoke_cancel()
        except Exception:
            return

    if matched.row_index is None:
        cancel()
        return CertDialogResult(False, matched.reason or "证书窗口无法唯一确认")
    try:
        select(matched.row_index)
    except Exception as exc:
        cancel()
        return CertDialogResult(False, f"无法选中证书行：{exc}")
    try:
        held = bool(selected(matched.row_index))
    except Exception as exc:
        cancel()
        return CertDialogResult(False, f"无法确认证书行已选中：{exc}")
    if not held:
        cancel()
        return CertDialogResult(False, "证书行没有保持选中")
    try:
        invoke_ok()
    except Exception as exc:
        cancel()
        return CertDialogResult(False, f"无法点击确定：{exc}")
    return CertDialogResult(True, "", matched.row_index)


class CertificateWatch:
    """在登录点击的同时看证书窗口。

    点击若被原生窗口挡住，这个监视在另一条线程里选中唯一行并点确定，
    点击才能返回。窗口没出现就结束，不额外空等一整段登录时间。
    """

    def __init__(
        self,
        keyword: str,
        thumbprint: str = "",
        *,
        probe=None,
        interval: float = 0.8,
        sleeper=None,
        clock=None,
        cancelled=None,
        timeout: float = 20.0,
        after_click: float = 2.0,
    ):
        import threading
        import time

        self.keyword = keyword
        self.thumbprint = thumbprint
        self._probe = probe or (lambda: confirm_certificate(keyword, thumbprint))
        self._interval = interval
        self._sleeper = sleeper or time.sleep
        self._clock = clock or time.monotonic
        self._cancelled = cancelled
        self._timeout = timeout
        self._after_click = after_click
        self._click_finished = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.result: CertDialogResult | None = None

    def start(self) -> None:
        """开始监视。必须在等待登录点击之前调用。"""
        import threading

        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="cert-dialog-watch", daemon=True)
        self._thread.start()

    def mark_click_finished(self) -> None:
        """登录点击已经返回。之后只再短暂看一眼窗口。"""
        if not hasattr(self, "_click_seen_at"):
            self._click_seen_at = self._clock()
        self._click_finished.set()

    def finish(self, timeout: float | None = None) -> CertDialogResult:
        """等到监视结束。"""
        if self._thread is not None:
            self._thread.join(self._timeout if timeout is None else timeout)
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
        if self.result is not None:
            return self.result
        return CertDialogResult(False, "", absent=True)

    def stop(self) -> None:
        """不再等待。已经点过确定的结果保留。"""
        self._stop.set()
        self.mark_click_finished()

    def _run(self) -> None:
        started = self._clock()
        deadline = started + self._timeout
        while not self._stop.is_set():
            if self._cancelled and self._cancelled():
                self.result = CertDialogResult(False, "已取消")
                return
            try:
                result = self._probe()
            except Exception as exc:
                result = CertDialogResult(False, f"读取证书窗口失败：{exc}", absent=True)
            if result.needs_windows and result.absent:
                self.result = result
                return
            if result.absent:
                click_done = self._click_finished.is_set() and hasattr(self, "_click_seen_at")
                if click_done and self._clock() >= self._click_seen_at + self._after_click:
                    self.result = result
                    return
                if self._clock() >= deadline:
                    self.result = result
                    return
                self._sleeper(self._interval)
                continue
            self.result = result
            return
        if self.result is None:
            self.result = CertDialogResult(False, "", absent=True)


def confirm_certificate(keyword: str, thumbprint: str = "") -> CertDialogResult:
    """在 Windows 上找原生证书窗口并确认唯一行。

    非 Windows 直接返回「需要现场验收」，不去点任何窗口。
    指纹目前只留给调用方做证书库消歧，窗口表格没有指纹列，仍按单位匹配。

    Args:
        keyword: 场站单位关键字。
        thumbprint: 预留。窗口上没有这一列，本函数不拿它盲选。

    Returns:
        CertDialogResult: 没在 Windows 上跑过真实点击时 ``needs_windows`` 为 True。

    Examples:
        >>> result = confirm_certificate("阳江")
        >>> result.needs_windows or result.ok or result.reason
        True
    """
    del thumbprint
    if sys.platform != "win32":
        return CertDialogResult(
            False,
            "原生证书窗口需要在 Windows 现场验收",
            needs_windows=True,
            absent=True,
        )
    return _confirm_on_windows(keyword)


_IGNORED_FALLBACK_CLASSES = frozenset({
    "Chrome_WidgetWin_1",
    "MozillaWindowClass",
    "ConsoleWindowClass",
    "CASCADIA_HOSTING_WINDOW_CLASS",
    "CabinetWClass",
    "ApplicationFrameWindow",
})


_CERT_DIALOG_TITLE_KEYWORDS = ("证书选择", "选择证书", "选择数字证书")
_CERT_DIALOG_EXCLUDE_KEYWORDS = ("助手", "管理", "配置", "设置", "登录")


def _is_cert_dialog_title(title: str) -> bool:
    """判断窗口标题是否为真正的证书选择弹窗（排除常驻的证书助手/管理窗口）。"""
    text = (title or "").strip()
    if not text:
        return False
    if any(bad in text for bad in _CERT_DIALOG_EXCLUDE_KEYWORDS):
        return False
    return any(kw in text for kw in _CERT_DIALOG_TITLE_KEYWORDS)


def _find_cert_dialog_hwnd() -> int:
    """纯 Win32 快速查找证书选择窗口句柄（0 表示未出现）。

    只匹配「证书选择 / 选择证书 / 选择数字证书」且排除浏览器/终端/常驻助手窗口。
    不加载 COM / UIAutomation，毫秒级返回；也能命中挂在浏览器名下的模态子对话框。
    """
    if sys.platform != "win32":
        return 0
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int

        primary = 0
        fallback = 0
        enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows.argtypes = [enum_proc_type, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL

        def _cb(hwnd: int, _lparam: int) -> bool:
            nonlocal primary, fallback
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            title_buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title_buf, length + 1)
            title = title_buf.value
            if not _is_cert_dialog_title(title):
                return True
            cls_buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls_buf, 256)
            if cls_buf.value in _IGNORED_FALLBACK_CLASSES:
                return True
            if "证书选择" in title:
                primary = int(hwnd)
                return False
            if not fallback:
                fallback = int(hwnd)
            return True

        user32.EnumWindows(enum_proc_type(_cb), 0)
        return primary or fallback
    except Exception:
        return 0


def _has_cert_dialog_window() -> bool:
    """纯 Win32 快速探测当前桌面是否存在证书选择窗口。"""
    return _find_cert_dialog_hwnd() != 0


def _parse_subprocess_result(stdout: str, returncode: int) -> CertDialogResult:
    """解析子进程输出的 JSON 结果。"""
    for line in reversed(stdout.splitlines()):
        text = line.strip()
        if not text.startswith("{"):
            continue
        try:
            payload = json.loads(text)
            if isinstance(payload, dict) and "ok" in payload:
                return CertDialogResult(
                    ok=bool(payload.get("ok", False)),
                    reason=str(payload.get("reason", "")),
                    row_index=payload.get("row_index"),
                    absent=bool(payload.get("absent", False)),
                    needs_windows=bool(payload.get("needs_windows", True)),
                )
        except Exception:
            continue
    return CertDialogResult(
        False,
        f"证书选择子进程异常退出(code={returncode})",
        needs_windows=True,
    )


def _confirm_via_subprocess(keyword: str, *, timeout: float = 15.0) -> CertDialogResult:
    """在独立短生命周期子进程中执行 UIA 证书选择。

    隔离 ``uiautomationcore.dll`` COM 生命周期：即使底层驱动或 UIA 发生原生异常，
    也绝不会拖垮主采集后端（:8801）进程。
    """
    import os
    from pathlib import Path

    cmd = [
        sys.executable,
        "-m",
        "spider_gd.infrastructure.windows.cert_dialog",
        "--keyword",
        keyword,
    ]
    env = os.environ.copy()
    src_root = str(Path(__file__).resolve().parents[3])
    existing_pp = env.get("PYTHONPATH", "")
    if src_root not in existing_pp.split(os.pathsep):
        env["PYTHONPATH"] = f"{src_root}{os.pathsep}{existing_pp}" if existing_pp else src_root
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=creationflags,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return CertDialogResult(False, "读取证书窗口超时", needs_windows=True)
    except Exception as exc:
        return CertDialogResult(False, f"启动证书选择子进程失败：{exc}", needs_windows=True)
    return _parse_subprocess_result(proc.stdout or "", proc.returncode)


def _confirm_on_windows(keyword: str) -> CertDialogResult:
    """在 Windows 上探测并确认证书窗口。

    先用纯 Win32 ``EnumWindows`` 做零 COM 快速预检；仅当证书窗口真实出现时，
    在非打包模式下通过独立子进程执行 UIA（主线程 STA + 崩溃隔离），
    在 PyInstaller 冻结模式下通过线程内 ``UIAutomationInitializerInThread`` 执行。
    """
    if not _has_cert_dialog_window():
        return CertDialogResult(False, "", absent=True)
    if not getattr(sys, "frozen", False):
        return _confirm_via_subprocess(keyword)
    return _confirm_on_windows_inproc(keyword)


def _confirm_on_windows_inproc(keyword: str) -> CertDialogResult:
    """读当前证书窗口。读不到、对不上或选不中，就点取消，不点确定。"""
    try:
        import uiautomation as auto
    except Exception as exc:
        return CertDialogResult(
            False, f"缺少 UI Automation：{exc}", needs_windows=True, absent=True,
        )
    in_worker = threading.current_thread() is not threading.main_thread()
    com_ctx = (
        auto.UIAutomationInitializerInThread(debug=False)
        if in_worker and hasattr(auto, "UIAutomationInitializerInThread")
        else contextlib.nullcontext()
    )
    with com_ctx:
        # 优先用纯 Win32 句柄直连，避免扫描桌面全部顶层窗口（Electron/Chrome 等）拖慢或卡死 UIA。
        dialog = None
        hwnd = _find_cert_dialog_hwnd()
        if hwnd:
            with contextlib.suppress(Exception):
                dialog = auto.ControlFromHandle(hwnd)
        if dialog is None:
            dialog = _find_dialog(auto.GetRootControl())
        if dialog is None:
            # 窗口还没出现。needs_windows 留给「这台系统看不了窗口」，
            # 不能把「还没弹出来」标成看不了，否则监视会立刻停。
            return CertDialogResult(False, "", absent=True)
        rows = _read_rows(dialog)
        selectable = _selectable_rows(dialog)

        def cancel() -> None:
            button = _find_button(dialog, "取消")
            if button is not None:
                button.GetInvokePattern().Invoke()

        if not rows or len(selectable) != len(rows):
            with contextlib.suppress(Exception):
                cancel()
            reason = "证书窗口没有读到单位列" if not rows else "证书窗口行对不上"
            return CertDialogResult(False, reason, needs_windows=True)

        def select(index: int) -> None:
            selectable[index].GetSelectionItemPattern().Select()

        def selected(index: int) -> bool:
            pattern = selectable[index].GetSelectionItemPattern()
            flag = getattr(pattern, "IsSelected", None)
            if callable(flag):
                flag = flag()
            return bool(flag)

        def ok() -> None:
            button = _find_button(dialog, "确定")
            if button is None:
                raise RuntimeError("证书窗口没有确定按钮")
            button.GetInvokePattern().Invoke()

        result = apply_dialog_choice(rows, keyword, select, selected, ok, cancel)
        return CertDialogResult(
            result.ok, result.reason, result.row_index, needs_windows=True,
        )


def _find_dialog(root: object) -> object | None:
    """优先找标题里带「证书选择」的窗口，排除常驻证书助手与浏览器/终端。"""
    fallback = None
    try:
        children = root.GetChildren()
    except Exception:
        return None
    for window in children:
        name = str(getattr(window, "Name", "") or "")
        if not _is_cert_dialog_title(name):
            continue
        cls = str(getattr(window, "ClassName", "") or "")
        if cls in _IGNORED_FALLBACK_CLASSES:
            continue
        if "证书选择" in name:
            return window
        if fallback is None:
            fallback = window
    return fallback


def _read_rows(dialog: object) -> list[CertDialogRow]:
    """把表格读成单位行。列对不上时返回空，调用方就不会点确定。"""
    headers = [
        str(getattr(item, "Name", "") or "").strip()
        for item in _walk(dialog)
        if str(getattr(item, "ControlTypeName", "") or "") == "HeaderItemControl"
        and str(getattr(item, "Name", "") or "").strip()
    ]
    list_rows = [item for item in _walk(dialog) if _is_list_row(item)]
    if list_rows and headers:
        assembled = assemble_certificate_rows(headers, [_row_texts(item) for item in list_rows])
        if assembled:
            return assembled
    cells = [
        str(getattr(item, "Name", "") or "").strip()
        for item in _walk(dialog)
        if str(getattr(item, "ControlTypeName", "") or "") == "DataItemControl"
        and str(getattr(item, "Name", "") or "").strip()
    ]
    width = len(headers)
    if width >= 4 and cells:
        grouped = [cells[start:start + width] for start in range(0, len(cells), width)]
        assembled = assemble_certificate_rows(headers, grouped)
        if assembled:
            return assembled
    # ComCtl32 v5 原生 SysListView32 跨进程时 UIA 不暴露 HeaderItemControl 与子列 TextControl，
    # 兜底通过 Win32 HDM_GETITEMW / LVM_GETITEMTEXTW 跨进程直读表头和单元格。
    if sys.platform == "win32":
        try:
            hwnd = int(getattr(dialog, "NativeWindowHandle", 0) or 0)
        except Exception:
            hwnd = 0
        if hwnd:
            return _read_win32_listview_rows(hwnd)
    return []


def _read_win32_listview_rows(dialog_hwnd: int) -> list[CertDialogRow]:
    """通过 Win32 消息跨进程读取 ``SysListView32`` + ``SysHeader32`` 的四列表头与单元格。"""
    if sys.platform != "win32" or not dialog_hwnd:
        return []
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.SendMessageW.argtypes = [
            wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        ]
        user32.SendMessageW.restype = ctypes.c_ssize_t
        user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND, ctypes.POINTER(wintypes.DWORD),
        ]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD

        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.VirtualAllocEx.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD,
        ]
        kernel32.VirtualAllocEx.restype = ctypes.c_void_p
        kernel32.VirtualFreeEx.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD,
        ]
        kernel32.VirtualFreeEx.restype = wintypes.BOOL
        kernel32.WriteProcessMemory.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t),
        ]
        kernel32.WriteProcessMemory.restype = wintypes.BOOL
        kernel32.ReadProcessMemory.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t),
        ]
        kernel32.ReadProcessMemory.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        lv_hwnd = 0
        enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumChildWindows.argtypes = [wintypes.HWND, enum_proc_type, wintypes.LPARAM]
        user32.EnumChildWindows.restype = wintypes.BOOL

        def _find_lv(ch: int, _lp: int) -> bool:
            nonlocal lv_hwnd
            buf = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(ch, buf, 128)
            if buf.value == "SysListView32":
                lv_hwnd = int(ch)
                return False
            return True

        user32.EnumChildWindows(dialog_hwnd, enum_proc_type(_find_lv), 0)
        if not lv_hwnd:
            return []

        lvm_getheader = 0x101F
        lvm_getitemcount = 0x1004
        lvm_getitemtextw = 0x1073
        hdm_getitemcount = 0x1200
        hdm_getitemw = 0x120B
        hdi_text = 0x0002
        lvif_text = 0x0001

        hdr_hwnd = int(user32.SendMessageW(lv_hwnd, lvm_getheader, 0, 0))
        if not hdr_hwnd:
            return []
        col_count = int(user32.SendMessageW(hdr_hwnd, hdm_getitemcount, 0, 0))
        row_count = int(user32.SendMessageW(lv_hwnd, lvm_getitemcount, 0, 0))
        if col_count <= 0 or row_count <= 0:
            return []

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(lv_hwnd, ctypes.byref(pid))
        if not pid.value:
            return []

        # VM_OP | VM_READ | VM_WRITE | QUERY_INFO
        process_access = 0x0008 | 0x0010 | 0x0020 | 0x0400
        hproc = kernel32.OpenProcess(process_access, False, pid.value)
        if not hproc:
            return []

        is_wow64 = wintypes.BOOL(False)
        with contextlib.suppress(Exception):
            kernel32.IsWow64Process.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
            kernel32.IsWow64Process.restype = wintypes.BOOL
            kernel32.IsWow64Process(hproc, ctypes.byref(is_wow64))
        ptr_type = ctypes.c_uint32 if is_wow64.value else ctypes.c_uint64

        class _HDITEMW(ctypes.Structure):
            _fields_ = [
                ("mask", wintypes.UINT),
                ("cxy", ctypes.c_int),
                ("pszText", ptr_type),
                ("hbm", ptr_type),
                ("cchTextMax", ctypes.c_int),
                ("fmt", ctypes.c_int),
                ("lParam", ptr_type),
                ("iImage", ctypes.c_int),
                ("iOrder", ctypes.c_int),
                ("type", wintypes.UINT),
                ("pvFilter", ptr_type),
                ("state", wintypes.UINT),
            ]

        class _LVITEMW(ctypes.Structure):
            _fields_ = [
                ("mask", wintypes.UINT),
                ("iItem", ctypes.c_int),
                ("iSubItem", ctypes.c_int),
                ("state", wintypes.UINT),
                ("stateMask", wintypes.UINT),
                ("pszText", ptr_type),
                ("cchTextMax", ctypes.c_int),
                ("iImage", ctypes.c_int),
                ("lParam", ptr_type),
                ("iIndent", ctypes.c_int),
                ("iGroupId", ctypes.c_int),
                ("cColumns", wintypes.UINT),
                ("puColumns", ptr_type),
                ("piColFmt", ptr_type),
                ("iGroup", ctypes.c_int),
            ]

        max_chars = 512
        text_bytes = max_chars * 2
        struct_bytes = max(ctypes.sizeof(_HDITEMW), ctypes.sizeof(_LVITEMW))
        mem_commit_reserve = 0x3000
        page_readwrite = 0x04
        mem_release = 0x8000

        remote_struct = kernel32.VirtualAllocEx(
            hproc, None, struct_bytes, mem_commit_reserve, page_readwrite,
        )
        remote_text = kernel32.VirtualAllocEx(
            hproc, None, text_bytes, mem_commit_reserve, page_readwrite,
        )
        if not remote_struct or not remote_text:
            if remote_struct:
                kernel32.VirtualFreeEx(hproc, remote_struct, 0, mem_release)
            if remote_text:
                kernel32.VirtualFreeEx(hproc, remote_text, 0, mem_release)
            kernel32.CloseHandle(hproc)
            return []

        try:
            written = ctypes.c_size_t(0)
            read = ctypes.c_size_t(0)
            zero_buf = ctypes.create_string_buffer(text_bytes)
            local_text = ctypes.create_unicode_buffer(max_chars)

            headers: list[str] = []
            for col in range(col_count):
                kernel32.WriteProcessMemory(
                    hproc, remote_text, zero_buf, text_bytes, ctypes.byref(written),
                )
                hdi = _HDITEMW()
                hdi.mask = hdi_text
                hdi.pszText = remote_text
                hdi.cchTextMax = max_chars
                kernel32.WriteProcessMemory(
                    hproc, remote_struct, ctypes.byref(hdi),
                    ctypes.sizeof(hdi), ctypes.byref(written),
                )
                user32.SendMessageW(hdr_hwnd, hdm_getitemw, col, remote_struct)
                kernel32.ReadProcessMemory(
                    hproc, remote_text, local_text, text_bytes, ctypes.byref(read),
                )
                headers.append(local_text.value.strip())

            row_cells: list[list[str]] = []
            for row in range(row_count):
                cells: list[str] = []
                for col in range(col_count):
                    kernel32.WriteProcessMemory(
                        hproc, remote_text, zero_buf, text_bytes, ctypes.byref(written),
                    )
                    lvi = _LVITEMW()
                    lvi.mask = lvif_text
                    lvi.iItem = row
                    lvi.iSubItem = col
                    lvi.pszText = remote_text
                    lvi.cchTextMax = max_chars
                    kernel32.WriteProcessMemory(
                        hproc, remote_struct, ctypes.byref(lvi),
                        ctypes.sizeof(lvi), ctypes.byref(written),
                    )
                    user32.SendMessageW(lv_hwnd, lvm_getitemtextw, row, remote_struct)
                    kernel32.ReadProcessMemory(
                        hproc, remote_text, local_text, text_bytes, ctypes.byref(read),
                    )
                    cells.append(local_text.value.strip())
                row_cells.append(cells)
            return assemble_certificate_rows(headers, row_cells)
        finally:
            kernel32.VirtualFreeEx(hproc, remote_struct, 0, mem_release)
            kernel32.VirtualFreeEx(hproc, remote_text, 0, mem_release)
            kernel32.CloseHandle(hproc)
    except Exception:
        return []


def _is_list_row(item: object) -> bool:
    """列表行本身可以选择。单元格不是行。"""
    if str(getattr(item, "ControlTypeName", "") or "") != "ListItemControl":
        return False
    try:
        item.GetSelectionItemPattern()
    except Exception:
        return False
    return True


def _row_texts(item: object) -> list[str]:
    """一行里按从左到右收集文字。

    Win32 ``SysListView32`` 的 ``ListItemControl.Name`` 通常就是第 0 列文本，
    同时其首个 ``TextControl`` 子节点也会重复第 0 列；这里去重首列，避免「单位」列错位。
    """
    child_texts: list[str] = []
    for child in _walk(item)[1:]:
        kind = str(getattr(child, "ControlTypeName", "") or "")
        if kind in {"ListItemControl", "HeaderControl", "HeaderItemControl"}:
            continue
        name = str(getattr(child, "Name", "") or "").strip()
        if name and kind in {"TextControl", "EditControl", "DataItemControl", "CustomControl"}:
            child_texts.append(name)
    own = str(getattr(item, "Name", "") or "").strip()
    if own and (not child_texts or child_texts[0] != own):
        return [own, *child_texts]
    return child_texts


def _selectable_rows(dialog: object) -> list[object]:
    """返回与读出的行同一顺序、可以选中的列表行。"""
    rows = [item for item in _walk(dialog) if _is_list_row(item)]
    if rows:
        return rows
    return _table_rows(dialog)


def _table_rows(dialog: object) -> list[object]:
    """返回可以选择的数据行控件。"""
    return [
        item for item in _walk(dialog)
        if str(getattr(item, "ControlTypeName", "") or "") in {"DataItemControl", "ListItemControl"}
        and hasattr(item, "GetSelectionItemPattern")
    ]


def _find_button(dialog: object, title: str) -> object | None:
    """只在这个证书窗口里找按钮。"""
    for item in _walk(dialog):
        if str(getattr(item, "ControlTypeName", "") or "") != "ButtonControl":
            continue
        if str(getattr(item, "Name", "") or "").strip() == title:
            return item
    return None


def _walk(control: object) -> list[object]:
    """深度优先读子控件。在 Windows 上若存在 NativeWindowHandle，同时补扫 Win32 子窗口句柄。"""
    found: list[object] = []
    seen_ids: set[tuple[object, ...]] = set()

    def _add_node(node: object) -> None:
        key: tuple[object, ...]
        try:
            rid = node.GetRuntimeId()
            key = ("rid", tuple(rid)) if rid else ("id", id(node))
        except Exception:
            key = ("id", id(node))
        if key in seen_ids:
            return
        seen_ids.add(key)
        found.append(node)

    def _dfs(node: object) -> None:
        _add_node(node)
        try:
            children = node.GetChildren()
        except Exception:
            return
        for child in children:
            _dfs(child)

    _dfs(control)

    if sys.platform == "win32":
        try:
            hwnd = int(getattr(control, "NativeWindowHandle", 0) or 0)
        except Exception:
            hwnd = 0
        if hwnd:
            try:
                import uiautomation as auto
                import win32gui

                child_hwnds: list[int] = []
                win32gui.EnumChildWindows(hwnd, lambda c, _: child_hwnds.append(c), None)
                for ch in child_hwnds:
                    try:
                        _dfs(auto.ControlFromHandle(ch))
                    except Exception:
                        continue
            except Exception:
                pass
    return found


def _cli_main(argv: list[str] | None = None) -> int:
    """子进程隔离入口：在干净的主线程 STA 中执行一次证书窗口探测并输出 JSON。"""
    parser = argparse.ArgumentParser(description="Windows 证书选择窗口单次探测")
    parser.add_argument("--keyword", required=True, help="场站单位关键字")
    args = parser.parse_args(argv)
    if sys.platform != "win32":
        result = CertDialogResult(
            False,
            "原生证书窗口需要在 Windows 现场验收",
            needs_windows=True,
            absent=True,
        )
    else:
        result = _confirm_on_windows_inproc(args.keyword)
    print(json.dumps(asdict(result), ensure_ascii=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main())
