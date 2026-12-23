"""Windows / Mac 本地 UKey 证书选择弹窗模拟器（零第三方依赖）。

用途：
- 在没有插入真实 UKey 的开发/测试机上，模拟 UKey 驱动的行为：
  - **单 UKey 模式（single）**：收到登录校验请求后直接放行，**不弹窗**；
  - **多 UKey 模式（multi）**：阻塞登录 HTTP 请求，弹出原生四列「证书选择」窗口
    （表头：``颁发给 | 单位 | 截止日期 | 颁发者``，按钮：``确定`` / ``取消``），
    与 ``spider_gd.infrastructure.windows.cert_dialog.CertificateWatch`` 的 UIA 选择器完全对齐。
- 即使 `mock_site` 部署在公网（如 ``http://101.42.135.46:18800``），
  只要本机启动本工具，浏览器页面会直接请求 ``http://127.0.0.1:18899/select-cert``；
  本工具未启动时，模拟站自动跳过并正常登录，不影响线上其他访问者。

启动方式：
    python mock_site/mock_cert_agent.py
    python mock_site/mock_cert_agent.py --mode multi --port 18899
"""

from __future__ import annotations

import argparse
import json
import queue
import threading
import tkinter as tk
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tkinter import ttk
from typing import Any

DEFAULT_CERTS: list[dict[str, str]] = [
    {"issued_to": "操作员A", "org_name": "示例发电一有限公司", "expires": "2028-12-31", "issuer": "MOCK-CA"},
    {"issued_to": "操作员B", "org_name": "示例发电二有限公司", "expires": "2028-12-31", "issuer": "MOCK-CA"},
    {"issued_to": "操作员C", "org_name": "示例发电三有限公司", "expires": "2028-12-31", "issuer": "MOCK-CA"},
]


class AgentState:
    def __init__(self, mode: str = "multi") -> None:
        self.lock = threading.Lock()
        self.mode: str = "single" if mode == "single" else "multi"
        self.truncate_org: bool = False
        self.duplicate_org: bool = False
        self.certs: list[dict[str, str]] = [dict(item) for item in DEFAULT_CERTS]
        self.ui_queue: queue.Queue[dict[str, Any]] = queue.Queue()

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "mode": self.mode,
                "truncate_org": self.truncate_org,
                "duplicate_org": self.duplicate_org,
                "certs": [dict(c) for c in self.certs],
            }

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            if patch.get("mode") in ("single", "multi"):
                self.mode = patch["mode"]
            if isinstance(patch.get("truncate_org"), bool):
                self.truncate_org = patch["truncate_org"]
            if isinstance(patch.get("duplicate_org"), bool):
                self.duplicate_org = patch["duplicate_org"]
            if isinstance(patch.get("certs"), list) and patch["certs"]:
                cleaned = []
                for row in patch["certs"]:
                    if isinstance(row, dict) and str(row.get("org_name") or "").strip():
                        cleaned.append({
                            "issued_to": str(row.get("issued_to") or "操作员").strip(),
                            "org_name": str(row.get("org_name") or "").strip(),
                            "expires": str(row.get("expires") or "2028-12-31").strip(),
                            "issuer": str(row.get("issuer") or "MOCK-CA").strip(),
                        })
                if cleaned:
                    self.certs = cleaned
            return {
                "mode": self.mode,
                "truncate_org": self.truncate_org,
                "duplicate_org": self.duplicate_org,
                "certs": [dict(c) for c in self.certs],
            }

    def effective_certs(self) -> list[dict[str, str]]:
        snap = self.snapshot()
        rows = snap["certs"]
        if snap["mode"] == "single":
            return rows[:1]
        if snap["duplicate_org"] and rows:
            first = dict(rows[0])
            first["issued_to"] = f"{first['issued_to']}(副)"
            rows = [rows[0], first, *rows[1:]]
        if snap["truncate_org"]:
            truncated = []
            for r in rows:
                org = r["org_name"]
                if len(org) > 4:
                    org = org[:4] + "..."
                truncated.append({**r, "org_name": org})
            return truncated
        return rows


def make_handler(state: AgentState):
    class CertAgentHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_cors(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Private-Network", "true")

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self._send_cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self) -> None:
            self.send_response(204)
            self._send_cors()
            self.end_headers()

        def do_GET(self) -> None:
            if self.path == "/health":
                snap = state.snapshot()
                self._send_json(200, {"ok": True, "mode": snap["mode"], "cert_count": len(state.effective_certs())})
                return
            if self.path == "/config":
                self._send_json(200, {"ok": True, **state.snapshot()})
                return
            self._send_json(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or "0")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:
                body = {}

            if self.path == "/config":
                updated = state.update(body if isinstance(body, dict) else {})
                self._send_json(200, {"ok": True, **updated})
                return

            if self.path == "/select-cert":
                snap = state.snapshot()
                rows = state.effective_certs()
                # 单 UKey：不弹窗，直接返回唯一证书并放行登录
                if snap["mode"] == "single" or len(rows) <= 1:
                    chosen = rows[0] if rows else None
                    self._send_json(200, {
                        "ok": True,
                        "mode": "single",
                        "dialog_shown": False,
                        "selected": chosen,
                    })
                    return

                # 多 UKey：阻塞等待原生「证书选择」窗口点击确定或取消
                done = threading.Event()
                holder: dict[str, Any] = {"ok": False, "cancelled": True, "selected": None}
                state.ui_queue.put({
                    "rows": rows,
                    "done": done,
                    "holder": holder,
                })
                finished = done.wait(timeout=120.0)
                if not finished:
                    self._send_json(200, {
                        "ok": False,
                        "mode": "multi",
                        "dialog_shown": True,
                        "cancelled": True,
                        "message": "证书选择超时",
                    })
                    return
                self._send_json(200, {
                    "ok": bool(holder.get("ok")),
                    "mode": "multi",
                    "dialog_shown": True,
                    "cancelled": bool(holder.get("cancelled")),
                    "selected": holder.get("selected"),
                    "message": "" if holder.get("ok") else "用户取消了证书选择",
                })
                return

            self._send_json(404, {"ok": False, "error": "not found"})

    return CertAgentHandler


def show_cert_dialog(root: tk.Tk, req: dict[str, Any]) -> None:
    """渲染与真实 UKey 驱动一致的四列「证书选择」弹窗。

    Windows 上优先使用原生 Win32 ``SysListView32`` 控件（``win32_cert_dialog.py``），
    让 Spider 的 ``CertificateWatch`` 走 100% 真实的 Windows UI Automation 路径；
    非 Windows 回退为 ``tkinter`` ``ttk.Treeview``。
    """
    import sys

    rows: list[dict[str, str]] = req["rows"]
    done: threading.Event = req["done"]
    holder: dict[str, Any] = req["holder"]

    if sys.platform == "win32":
        try:
            from win32_cert_dialog import show_win32_cert_dialog
        except Exception:
            try:
                from mock_site.win32_cert_dialog import show_win32_cert_dialog
            except Exception:
                show_win32_cert_dialog = None
        if show_win32_cert_dialog is not None:
            threading.Thread(
                target=show_win32_cert_dialog,
                args=(rows, done, holder),
                name="win32-mock-cert-dlg",
                daemon=True,
            ).start()
            return

    win = tk.Toplevel(root)
    win.title("证书选择")
    win.geometry("620x310")
    win.resizable(True, True)
    win.attributes("-topmost", True)
    win.grab_set()

    header_lbl = ttk.Label(win, text="检测到多个 UKey 证书，请选择本次登录使用的单位证书：", padding=(14, 12, 14, 6))
    header_lbl.pack(anchor="w")

    frame = ttk.Frame(win, padding=(14, 0, 14, 8))
    frame.pack(fill="both", expand=True)

    cols = ("颁发给", "单位", "截止日期", "颁发者")
    tree = ttk.Treeview(frame, columns=cols, show="headings", selectmode="browse")
    widths = {"颁发给": 110, "单位": 230, "截止日期": 115, "颁发者": 120}
    for col in cols:
        tree.heading(col, text=col)
        tree.column(col, width=widths[col], anchor="w")

    for idx, row in enumerate(rows):
        tree.insert("", "end", iid=str(idx), values=(
            row.get("issued_to", ""),
            row.get("org_name", ""),
            row.get("expires", ""),
            row.get("issuer", ""),
        ))
    tree.pack(fill="both", expand=True)

    def finish(ok: bool) -> None:
        if done.is_set():
            return
        if ok:
            sel = tree.selection()
            if not sel:
                return
            idx = int(sel[0])
            holder["ok"] = True
            holder["cancelled"] = False
            holder["selected"] = rows[idx]
        else:
            holder["ok"] = False
            holder["cancelled"] = True
            holder["selected"] = None
        done.set()
        win.destroy()

    btn_bar = ttk.Frame(win, padding=(14, 4, 14, 12))
    btn_bar.pack(fill="x")
    ttk.Button(btn_bar, text="取消", command=lambda: finish(False)).pack(side="right", padx=(8, 0))
    ttk.Button(btn_bar, text="确定", command=lambda: finish(True)).pack(side="right")

    win.protocol("WM_DELETE_WINDOW", lambda: finish(False))
    tree.bind("<Double-1>", lambda _e: finish(True))
    win.lift()
    win.focus_force()


def run_gui(state: AgentState, port: int) -> None:
    root = tk.Tk()
    root.title("模拟 UKey 证书助手")
    root.geometry("420x255")
    root.resizable(False, False)

    mode_var = tk.StringVar(value=state.mode)
    trunc_var = tk.BooleanVar(value=state.truncate_org)
    dup_var = tk.BooleanVar(value=state.duplicate_org)
    status_var = tk.StringVar(value=f"监听中：http://127.0.0.1:{port}")

    def sync_state() -> None:
        state.update({
            "mode": mode_var.get(),
            "truncate_org": bool(trunc_var.get()),
            "duplicate_org": bool(dup_var.get()),
        })

    pad = ttk.Frame(root, padding=14)
    pad.pack(fill="both", expand=True)

    ttk.Label(pad, text="当前模拟 UKey 数量", font=("", 11, "bold")).pack(anchor="w")
    mode_frame = ttk.Frame(pad, padding=(0, 6, 0, 8))
    mode_frame.pack(fill="x")
    ttk.Radiobutton(
        mode_frame,
        text="单个 UKey（不弹窗，直接登录成功）",
        variable=mode_var,
        value="single",
        command=sync_state,
    ).pack(anchor="w", pady=2)
    ttk.Radiobutton(
        mode_frame,
        text="多个 UKey（阻塞登录并弹出「证书选择」窗口）",
        variable=mode_var,
        value="multi",
        command=sync_state,
    ).pack(anchor="w", pady=2)

    ttk.Separator(pad).pack(fill="x", pady=6)
    ttk.Checkbutton(pad, text="模拟单位名末尾截断（...）", variable=trunc_var, command=sync_state).pack(anchor="w", pady=2)
    ttk.Checkbutton(pad, text="模拟重复单位冲突（测试防盲选）", variable=dup_var, command=sync_state).pack(anchor="w", pady=2)

    ttk.Separator(pad).pack(fill="x", pady=6)
    ttk.Label(pad, textvariable=status_var, foreground="#2563eb").pack(anchor="w")

    def poll_queue() -> None:
        # 顺带同步通过 HTTP /config 切换的模式
        snap = state.snapshot()
        if mode_var.get() != snap["mode"]:
            mode_var.set(snap["mode"])
        if bool(trunc_var.get()) != snap["truncate_org"]:
            trunc_var.set(snap["truncate_org"])
        if bool(dup_var.get()) != snap["duplicate_org"]:
            dup_var.set(snap["duplicate_org"])
        try:
            while True:
                req = state.ui_queue.get_nowait()
                show_cert_dialog(root, req)
        except queue.Empty:
            pass
        root.after(120, poll_queue)

    root.after(120, poll_queue)
    root.mainloop()


def main() -> None:
    parser = argparse.ArgumentParser(description="模拟 UKey 证书选择弹窗本地小助手")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18899)
    parser.add_argument("--mode", choices=("single", "multi"), default="multi")
    args = parser.parse_args()

    state = AgentState(mode=args.mode)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(state))
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()
    print(f"Mock UKey Cert Agent listening on http://{args.host}:{args.port} (mode={args.mode})")
    try:
        run_gui(state, args.port)
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
