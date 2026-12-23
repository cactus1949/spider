"""Windows 原生 Win32 SysListView32 「证书选择」弹窗（供 mock_cert_agent.py 调用）。

与真实 UKey 驱动（NETCA / GDCA / 深圳CA）使用完全一致的 Win32 控件类：
- 窗口标题：``证书选择``
- 列表控件：``SysListView32``（``LVS_REPORT | LVS_SINGLESEL | LVS_SHOWSELALWAYS``）
  原生向 UI Automation 暴露：
  - 4 个 ``HeaderItemControl``：``颁发给``、``单位``、``截止日期``、``颁发者``
  - 可选中 ``ListItemControl``（支持 ``SelectionItemPattern.Select()`` 与 ``IsSelected``）
- 按钮：``确定``（IDOK）、``取消``（IDCANCEL）

无需修改生产代码 ``cert_dialog.py``，即可完整验收 Windows UIA 真实点击路径。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import threading
from typing import Any

# Win32 常量
WS_OVERLAPPED = 0x00000000
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_VISIBLE = 0x10000000
WS_CHILD = 0x40000000
WS_BORDER = 0x00800000
WS_TABSTOP = 0x00010000
WS_EX_TOPMOST = 0x00000008

BS_DEFPUSHBUTTON = 0x00000001
BS_PUSHBUTTON = 0x00000000

LVS_REPORT = 0x0001
LVS_SINGLESEL = 0x0004
LVS_SHOWSELALWAYS = 0x0008
LVS_EX_FULLROWSELECT = 0x00000020
LVS_EX_GRIDLINES = 0x00000001

LVM_FIRST = 0x1000
LVM_SETEXTENDEDLISTVIEWSTYLE = LVM_FIRST + 54
LVM_INSERTCOLUMNW = LVM_FIRST + 97
LVM_INSERTITEMW = LVM_FIRST + 77
LVM_SETITEMTEXTW = LVM_FIRST + 116
LVM_GETNEXTITEM = LVM_FIRST + 12
LVM_SETITEMSTATE = LVM_FIRST + 43

LVNI_SELECTED = 0x0002
LVIS_SELECTED = 0x0002
LVIS_FOCUSED = 0x0001

LVCF_WIDTH = 0x0002
LVCF_TEXT = 0x0004
LVIF_TEXT = 0x0001
LVIF_STATE = 0x0008

WM_CREATE = 0x0001
WM_COMMAND = 0x0111
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_SETFONT = 0x0030
WM_NOTIFY = 0x004E
NM_DBLCLK = -3

IDOK = 1
IDCANCEL = 2
IDC_LISTVIEW = 1001

DEFAULT_GUI_FONT = 17
SW_SHOW = 5
COLOR_BTNFACE = 15

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class INITCOMMONCONTROLSEX(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("dwICC", wintypes.DWORD)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HICON),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class LVCOLUMNW(ctypes.Structure):
    _fields_ = [
        ("mask", wintypes.UINT),
        ("fmt", ctypes.c_int),
        ("cx", ctypes.c_int),
        ("pszText", wintypes.LPWSTR),
        ("cchTextMax", ctypes.c_int),
        ("iSubItem", ctypes.c_int),
        ("iImage", ctypes.c_int),
        ("iOrder", ctypes.c_int),
        ("cxMin", ctypes.c_int),
        ("cxDefault", ctypes.c_int),
        ("cxIdeal", ctypes.c_int),
    ]


class LVITEMW(ctypes.Structure):
    _fields_ = [
        ("mask", wintypes.UINT),
        ("iItem", ctypes.c_int),
        ("iSubItem", ctypes.c_int),
        ("state", wintypes.UINT),
        ("stateMask", wintypes.UINT),
        ("pszText", wintypes.LPWSTR),
        ("cchTextMax", ctypes.c_int),
        ("iImage", ctypes.c_int),
        ("lParam", wintypes.LPARAM),
    ]


class NMHDR(ctypes.Structure):
    _fields_ = [
        ("hwndFrom", wintypes.HWND),
        ("idFrom", ctypes.c_size_t),
        ("code", ctypes.c_int),
    ]


_CLASS_REGISTERED = False
_CLASS_NAME = "SpiderMockCertDialogClass"


def show_win32_cert_dialog(
    rows: list[dict[str, str]],
    done: threading.Event,
    holder: dict[str, Any],
) -> None:
    """在当前线程弹出原生 Win32 SysListView32「证书选择」窗口并阻塞到确定/取消。"""
    global _CLASS_REGISTERED

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    gdi32 = ctypes.windll.gdi32
    comctl32 = ctypes.windll.comctl32

    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = LRESULT

    icc = INITCOMMONCONTROLSEX(ctypes.sizeof(INITCOMMONCONTROLSEX), 0x00000001)  # ICC_LISTVIEW_CLASSES
    comctl32.InitCommonControlsEx(ctypes.byref(icc))

    hinst = kernel32.GetModuleHandleW(None)
    state_box: dict[str, Any] = {"lv": None, "finished": False}

    def finish(hwnd: int, ok: bool) -> None:
        if state_box["finished"]:
            return
        state_box["finished"] = True
        if ok and state_box["lv"]:
            idx = int(user32.SendMessageW(state_box["lv"], LVM_GETNEXTITEM, -1, LVNI_SELECTED))
            if 0 <= idx < len(rows):
                holder["ok"] = True
                holder["cancelled"] = False
                holder["selected"] = rows[idx]
            else:
                state_box["finished"] = False
                return
        else:
            holder["ok"] = False
            holder["cancelled"] = True
            holder["selected"] = None
        if not done.is_set():
            done.set()
        user32.DestroyWindow(hwnd)

    def wndproc(hwnd, msg, wparam, lparam):
        if msg == WM_COMMAND:
            cmd_id = wparam & 0xFFFF
            if cmd_id == IDOK:
                finish(hwnd, True)
                return 0
            if cmd_id == IDCANCEL:
                finish(hwnd, False)
                return 0
        elif msg == WM_NOTIFY and lparam:
            hdr = ctypes.cast(lparam, ctypes.POINTER(NMHDR)).contents
            if hdr.idFrom == IDC_LISTVIEW and hdr.code == NM_DBLCLK:
                finish(hwnd, True)
                return 0
        elif msg == WM_CLOSE:
            finish(hwnd, False)
            return 0
        elif msg == WM_DESTROY:
            if not done.is_set():
                holder["ok"] = False
                holder["cancelled"] = True
                holder["selected"] = None
                done.set()
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    proc = WNDPROC(wndproc)
    # 防止 GC 回收 WNDPROC 回调
    _keepalive = [proc]

    if not _CLASS_REGISTERED:
        wc = WNDCLASSW()
        wc.lpfnWndProc = proc
        wc.hInstance = hinst
        wc.hbrBackground = wintypes.HBRUSH(COLOR_BTNFACE + 1)
        wc.lpszClassName = _CLASS_NAME
        atom = user32.RegisterClassW(ctypes.byref(wc))
        if not atom:
            err = ctypes.get_last_error()
            if err != 1410:  # ERROR_CLASS_ALREADY_EXISTS
                # 使用每次唯一的类名即可避免热重载冲突
                pass
        _CLASS_REGISTERED = True

    unique_class = f"{_CLASS_NAME}_{threading.get_ident()}_{id(rows)}"
    wc2 = WNDCLASSW()
    wc2.lpfnWndProc = proc
    wc2.hInstance = hinst
    wc2.hbrBackground = wintypes.HBRUSH(COLOR_BTNFACE + 1)
    wc2.lpszClassName = unique_class
    user32.RegisterClassW(ctypes.byref(wc2))

    dlg_w, dlg_h = 650, 340
    screen_w = user32.GetSystemMetrics(0)
    screen_h = user32.GetSystemMetrics(1)
    pos_x = max(40, (screen_w - dlg_w) // 2)
    pos_y = max(40, (screen_h - dlg_h) // 2)

    hwnd = user32.CreateWindowExW(
        WS_EX_TOPMOST,
        unique_class,
        "证书选择",
        WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_VISIBLE,
        pos_x, pos_y, dlg_w, dlg_h,
        None, None, hinst, None,
    )
    font = gdi32.GetStockObject(DEFAULT_GUI_FONT)

    lbl = user32.CreateWindowExW(
        0, "STATIC", "检测到多个 UKey 证书，请选择本次登录使用的单位证书：",
        WS_CHILD | WS_VISIBLE,
        16, 12, 600, 22,
        hwnd, None, hinst, None,
    )
    user32.SendMessageW(lbl, WM_SETFONT, font, 1)

    lv = user32.CreateWindowExW(
        0, "SysListView32", "",
        WS_CHILD | WS_VISIBLE | WS_BORDER | WS_TABSTOP | LVS_REPORT | LVS_SINGLESEL | LVS_SHOWSELALWAYS,
        16, 40, 604, 210,
        hwnd, IDC_LISTVIEW, hinst, None,
    )
    state_box["lv"] = lv
    user32.SendMessageW(lv, LVM_SETEXTENDEDLISTVIEWSTYLE, 0, LVS_EX_FULLROWSELECT | LVS_EX_GRIDLINES)
    user32.SendMessageW(lv, WM_SETFONT, font, 1)

    # 严格按 cert_dialog.py 的四列表头创建
    columns = [("颁发给", 115), ("单位", 240), ("截止日期", 120), ("颁发者", 120)]
    for col_idx, (title, width) in enumerate(columns):
        buf = ctypes.create_unicode_buffer(title)
        lvc = LVCOLUMNW()
        lvc.mask = LVCF_TEXT | LVCF_WIDTH
        lvc.cx = width
        lvc.pszText = ctypes.cast(buf, wintypes.LPWSTR)
        user32.SendMessageW(lv, LVM_INSERTCOLUMNW, col_idx, ctypes.addressof(lvc))

    for row_idx, row in enumerate(rows):
        vals = [
            str(row.get("issued_to") or ""),
            str(row.get("org_name") or ""),
            str(row.get("expires") or ""),
            str(row.get("issuer") or ""),
        ]
        b0 = ctypes.create_unicode_buffer(vals[0])
        lvi = LVITEMW()
        lvi.mask = LVIF_TEXT
        lvi.iItem = row_idx
        lvi.iSubItem = 0
        lvi.pszText = ctypes.cast(b0, wintypes.LPWSTR)
        user32.SendMessageW(lv, LVM_INSERTITEMW, 0, ctypes.addressof(lvi))
        for sub_idx in range(1, 4):
            bs = ctypes.create_unicode_buffer(vals[sub_idx])
            lvs = LVITEMW()
            lvs.mask = LVIF_TEXT
            lvs.iItem = row_idx
            lvs.iSubItem = sub_idx
            lvs.pszText = ctypes.cast(bs, wintypes.LPWSTR)
            user32.SendMessageW(lv, LVM_SETITEMTEXTW, row_idx, ctypes.addressof(lvs))

    btn_ok = user32.CreateWindowExW(
        0, "BUTTON", "确定",
        WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_DEFPUSHBUTTON,
        436, 264, 88, 30,
        hwnd, IDOK, hinst, None,
    )
    user32.SendMessageW(btn_ok, WM_SETFONT, font, 1)

    btn_cancel = user32.CreateWindowExW(
        0, "BUTTON", "取消",
        WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
        532, 264, 88, 30,
        hwnd, IDCANCEL, hinst, None,
    )
    user32.SendMessageW(btn_cancel, WM_SETFONT, font, 1)

    user32.ShowWindow(hwnd, SW_SHOW)
    user32.UpdateWindow(hwnd)
    user32.SetForegroundWindow(hwnd)

    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))

    user32.UnregisterClassW(unique_class, hinst)
    del _keepalive
