"""共享浏览器：单例 CDP Chrome，跨工作流复用。

提供：
- :func:`start` — 启动 CDP Chrome 并连接，导航到指定 URL
- :func:`close` — 关闭 Chrome
- :func:`status` — 返回运行状态和当前页面 URL
- :func:`inject_into` — 将浏览器状态注入 WorkflowRunner
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from loguru import logger

from spider_gd.config.user_home import validate_write_path

# 完整性级别 RID：Low=0x1000、Medium=0x2000（Mandatory Integrity Control）
_IL_LOW = 0x1000
_IL_MEDIUM = 0x2000

# 门户工作台与现货子系统使用不同组件；用户栏来自 10291600 现场 DOM。
GD_WORKBENCH_USER = '[class*="userInfoContainer"] [class*="userName"]'
GD_LOGIN_SUCCESS_SELECTOR = f".ant-menu-horizontal, .el-menu, {GD_WORKBENCH_USER}"
# 多场站单位核对默认选择器：同时兼容广东电力生产门户与统一演练门户顶部单位栏。
GD_IDENTITY_SELECTOR = f"{GD_WORKBENCH_USER}, #portal-user-greeting"


def _migrate_login_selector(config: dict[str, Any]) -> None:
    selector = str(config.get("success_selector") or "")
    parts = [part.strip() for part in selector.split(",")]
    legacy_defaults = ([".el-menu"], [".ant-menu-horizontal", ".el-menu"])
    if config.get("target_origin") == "https://pm.gd.csg.cn" and parts in legacy_defaults:
        config["success_selector"] = GD_LOGIN_SUCCESS_SELECTOR
    if not str(config.get("identity_selector") or "").strip():
        config["identity_selector"] = GD_IDENTITY_SELECTOR


def _windows_uac_disabled() -> bool:
    """UAC 关闭时 Chromium 沙箱无法初始化。"""
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System",
        ) as key:
            return winreg.QueryValueEx(key, "EnableLUA")[0] == 0
    except OSError:
        return False


def _windows_process_integrity() -> int | None:
    """返回当前进程令牌的完整性级别 RID（Low=0x1000、Medium=0x2000…）。

    进程的完整性级别取自可执行文件上的强制标签：程序文件若带 Low 标签
    （``icacls <dir> /setintegritylevel L``，可被整个目录继承），进程就会以
    Low 完整性运行。低完整性进程无法初始化 Chrome 沙箱，浏览器会在启动
    瞬间以 0x80000003 (STATUS_BREAKPOINT) 退出。
    """
    if sys.platform != "win32":
        return None
    import ctypes
    import ctypes.wintypes as wt

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wt.HANDLE
    advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
    advapi32.OpenProcessToken.restype = wt.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wt.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wt.DWORD,
        ctypes.POINTER(wt.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wt.BOOL

    token = wt.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        return None
    try:
        needed = wt.DWORD()
        advapi32.GetTokenInformation(token, 25, None, 0, ctypes.byref(needed))
        if not needed.value:
            return None
        buf = ctypes.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(token, 25, buf, needed, ctypes.byref(needed)):
            return None
        # TOKEN_MANDATORY_LABEL.Label.Sid → SID 的 SubAuthority[0]
        sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        if not sid:
            return None
        return ctypes.cast(sid + 8, ctypes.POINTER(ctypes.c_uint32))[0]
    except OSError:
        return None
    finally:
        kernel32.CloseHandle(token)


def _chrome_exit_hint() -> str:
    """Chrome 启动即崩（0x80000003）时补充本机环境线索，便于定位而不改启动参数。"""
    if sys.platform != "win32":
        return ""
    if _windows_uac_disabled():
        return "检测到 Windows UAC 已关闭（EnableLUA=0），Chromium 沙箱无法初始化"
    integrity = _windows_process_integrity()
    if integrity is not None and integrity < _IL_MEDIUM:
        return (
            f"检测到当前进程完整性级别过低（0x{integrity:04X}），Chrome 沙箱无法初始化；"
            '通常是项目目录被打了 Low 完整性标签，可用 icacls <项目目录> '
            '/setintegritylevel "(OI)(CI)M" 恢复'
        )
    return ""


def _headless_requested() -> bool:
    import os

    return os.environ.get("SPIDER_BROWSER_HEADLESS", "").lower() in ("1", "true", "yes")


def _allocate_cdp_port() -> int:
    """由系统分配空闲端口，再把非零端口显式传给 Chrome。

    Chrome 的 --remote-debugging-port=0 会启用自动化标记，导致门户空白。
    """
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _use_system_proxy() -> bool:
    import os

    return os.environ.get("SPIDER_BROWSER_USE_SYSTEM_PROXY", "").lower() in ("1", "true", "yes")


def _build_launch_args(
    chrome_path: str, profile: Path, *, headless: bool, cdp_port: int
) -> list[str]:
    """普通方式启动本机 Chrome：保留默认沙箱，不追加 --no-sandbox 之类的开关。"""
    if not 0 < cdp_port < 65536:
        raise ValueError("CDP 必须使用非零有效端口")
    args = [
        chrome_path,
        f"--remote-debugging-port={cdp_port}",
        "--remote-debugging-address=127.0.0.1",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        # 目标站点用瑞数动态令牌，令牌由页面自身定时器/心跳维护。
        # 窗口被遮挡或标签被判定为后台时 Chrome 会节流渲染与定时器，
        # 令牌随之过期，之后的 XHR 会得到网关的 400 空响应（text/html 6 字节）。
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        "--disable-background-timer-throttling",
        # 证书/UKey 控件在 127.0.0.1:10443 建 WebSocket。Chrome 147+ 的
        # 本地网络访问检查会以 ERR_BLOCKED_BY_LOCAL_NETWORK_ACCESS_CHECKS
        # 拦掉它，页面因此报“数字证书连接失败”。该检查只影响公网页面访问
        # 本机地址，这里关闭的是这一项特性，不关闭其他安全特性。
        "--disable-features=CalculateNativeWinOcclusion,LocalNetworkAccessChecks",
    ]
    # 专用交易浏览器必须直连双网卡 /32 专网路由与本机 127.0.0.1:10443 证书控件，
    # 绕过 Clash/企业代理等系统代理（否则请求被本机代理截走导致 HTTP 502 或走错网卡）。
    if not _use_system_proxy():
        args.append("--no-proxy-server")
    if headless:
        args.append("--headless=new" if sys.platform != "win32" else "--headless")
    return args


def _get_chrome_path() -> str | None:
    if sys.platform == "win32":
        for p in [
            "%PROGRAMFILES%\\Google\\Chrome\\Application\\chrome.exe",
            "%PROGRAMFILES(X86)%\\Google\\Chrome\\Application\\chrome.exe",
            "%LOCALAPPDATA%\\Google\\Chrome\\Application\\chrome.exe",
        ]:
            import os

            expanded = os.path.expandvars(p)
            if os.path.exists(expanded):
                return expanded
        return None
    elif sys.platform == "darwin":
        path = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        return path if Path(path).exists() else None
    else:
        import shutil

        for name in ("google-chrome", "google-chrome-stable", "chromium-browser", "chromium"):
            found = shutil.which(name)
            if found:
                return found
        return None


def default_profile_dir() -> Path:
    import os

    from spider_gd.config.user_home import user_home
    from spider_gd.release_channel import runtime_release

    if runtime_release()["channel"] == "beta":
        return user_home() / "browser-profiles" / "default"
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "SpiderGD/browser-profiles/default"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/SpiderGD/browser-profiles/default"
    return Path.home() / ".local/share/spider-gd/browser-profiles/default"


# 专用浏览器没打开业务站、停在 Chrome 错误页时给操作人员的说明。
PAGE_LOAD_FAILED_MESSAGE = (
    "业务页面加载失败（chrome-error），请在专用浏览器中刷新并确认 U-Key 证书客户端已运行后重新登录"
)


def is_browser_error_page(url: str) -> bool:
    """判断标签是浏览器错误页，不能当作业务页。

    ``about:blank`` 不算。专用浏览器启动时会短暂停在空白页再跳转。

    Args:
        url: 标签地址，例如 ``chrome-error://chromewebdata/``。

    Returns:
        bool: Chrome / Edge 错误页、崩溃页或 ``chromewebdata`` 时为 True。

    Examples:
        >>> is_browser_error_page("chrome-error://chromewebdata/")
        True
        >>> is_browser_error_page("https://pm.gd.csg.cn/portal/#/home")
        False
        >>> is_browser_error_page("about:blank")
        False
    """
    text = (url or "").strip()
    if not text:
        return False
    lowered = text.lower()
    if "chromewebdata" in lowered:
        return True
    parts = urlsplit(text)
    scheme = parts.scheme.lower()
    if scheme in {"chrome-error", "edge-error"}:
        return True
    host = (parts.netloc or "").lower()
    path = (parts.path or "").lower()
    chrome_hosts = {"crash", "kill", "hang", "badcastcrash", "system"}
    blank_error = scheme == "about" and path == "neterror"
    crashed = scheme == "chrome" and host in chrome_hosts
    return blank_error or crashed


def is_public_portal_url(url: str) -> bool:
    """广东门户首页和登录页也有导航菜单，不能据此认定已登录。"""
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    route = parts.fragment.split("?", 1)[0].rstrip("/")
    return (parts.hostname == "pm.gd.csg.cn" and parts.path.rstrip("/") == "/portal"
            and route in ("", "/home", "/login", "/user/login"))


def classify_page_kind(url: str, target_origin: str = "") -> str:
    """把页面分类成 workbench / business / error / blank / other，供顶栏与页签调度使用。"""
    from urllib.parse import urlsplit

    raw = str(url or "").strip()
    if not raw or raw == "about:blank":
        return "blank"
    if is_browser_error_page(raw):
        return "error"
    parts = urlsplit(raw)
    if target_origin:
        origin_host = urlsplit(target_origin).netloc
        if origin_host and parts.netloc != origin_host:
            return "other"
    path = parts.path.rstrip("/")
    route = parts.fragment.split("?", 1)[0].rstrip("/")
    if path == "/portal":
        if route in ("", "/home", "/login", "/user/login"):
            return "other"
        return "workbench"
    if parts.scheme in ("http", "https"):
        return "business" if target_origin else "other"
    return "other"


def _build_auth_probe_expr(success_selector: str, identity_selector: str = "") -> str:
    """构造在 CDP 隔离世界运行的只读 DOM 探针表达式。

    绝不注入页面主世界、不创建 ElementHandle、不读 localStorage/sessionStorage、
    不伪造任何 fetch/XHR 请求，避免触发瑞数动态风控。
    """
    import json

    sel_json = json.dumps(str(success_selector or ""), ensure_ascii=False)
    id_json = json.dumps(str(identity_selector or ""), ensure_ascii=False)
    return f"""(() => {{
  const isVis = (el) => {{
    if (!el || el.nodeType !== 1) return false;
    const style = window.getComputedStyle(el);
    if (!style || style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') <= 0.02) return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 1 && rect.height > 1;
  }};
  const queryAllSafe = (raw) => {{
    const s = String(raw || '').trim();
    if (!s) return [];
    const parts = s.split(',').map(p => p.trim()).filter(Boolean);
    const out = [];
    for (const part of parts) {{
      if (part.startsWith('text=')) {{
        const needle = part.slice(5).trim().replace(/^['"]|['"]$/g, '');
        if (!needle) continue;
        const nodes = document.querySelectorAll('a,button,span,div,li,p,h1,h2,h3,h4,label');
        for (const n of nodes) {{
          if ((n.innerText || n.textContent || '').trim().includes(needle)) out.push(n);
        }}
      }} else {{
        try {{
          document.querySelectorAll(part).forEach(n => out.push(n));
        }} catch (_e) {{}}
      }}
    }}
    return out;
  }};
  const successNodes = queryAllSafe({sel_json});
  let successVisible = false;
  for (const n of successNodes) {{
    if (isVis(n)) {{ successVisible = true; break; }}
  }}
  const pwInputs = Array.from(document.querySelectorAll('input[type="password"]')).filter(isVis);
  const loginBtns = Array.from(document.querySelectorAll('button,a,input[type="submit"]')).filter((el) => {{
    if (!isVis(el)) return false;
    const txt = (el.innerText || el.textContent || el.value || '').replace(/\\s+/g, '');
    return txt === '登录' || txt === '立即登录' || txt === '证书登录';
  }});
  const userBar = Array.from(document.querySelectorAll('.head-user, .user-name, [class*="logout"]')).filter(isVis);
  const loginFormVisible = (pwInputs.length > 0 && loginBtns.length > 0 && userBar.length === 0);

  let errorModal = '';
  const modalSelectors = '.ant-modal-confirm, .el-message-box, .ant-modal-wrap:not([style*="display: none"]) .ant-modal-body';
  for (const m of queryAllSafe(modalSelectors)) {{
    if (!isVis(m)) continue;
    const txt = (m.innerText || m.textContent || '').replace(/\\s+/g, ' ').trim();
    if (txt) {{ errorModal = txt.slice(0, 140); break; }}
  }}

  const idNodes = queryAllSafe({id_json});
  let identityCount = idNodes.length;
  let identityVisible = false;
  let identityText = '';
  if (idNodes.length > 0) {{
    identityVisible = isVis(idNodes[0]);
    identityText = (idNodes[0].innerText || idNodes[0].textContent || '').trim();
  }}
  return {{
    successVisible,
    loginFormVisible,
    errorModal,
    identityCount,
    identityVisible,
    identityText
  }};
}})()"""


def startup_url(target_origin: str, entry_url: str = "") -> str:
    """业务站点只保留 origin，再拼入口。

    target_origin 若已经带路径或 hash，先收成 scheme://host，
    避免再拼出 ``#/home/portal/#/home``。entry_url 有值时单独作为入口。
    """
    from urllib.parse import urlsplit

    parts = urlsplit((target_origin or "").strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("业务站点必须是 http/https 地址")
    origin = f"{parts.scheme}://{parts.netloc}"
    entry = (entry_url or "").strip()
    if not entry:
        return origin + "/portal/#/home"
    entry_parts = urlsplit(entry)
    if entry_parts.scheme or entry_parts.netloc:
        if f"{entry_parts.scheme}://{entry_parts.netloc}" != origin:
            raise ValueError("入口地址必须属于业务站点")
        return entry
    suffix = entry if entry.startswith("/") else "/" + entry
    return origin + suffix


def validate_local_endpoint(endpoint: str) -> None:
    from urllib.parse import urlsplit
    value = urlsplit(endpoint)
    if (value.scheme not in ("http", "https", "ws", "wss")
            or value.hostname not in ("127.0.0.1", "localhost", "::1")
            or value.username or value.password or value.fragment):
        raise ValueError("只允许本机 loopback Chrome 调试端点")
    if not value.port:
        raise ValueError("请指定 Chrome 调试端口")


def read_authorized_endpoint(profile: Path) -> str:
    import re
    profile = profile.expanduser()
    endpoint_file = profile / "DevToolsActivePort"
    if not endpoint_file.is_file() and re.fullmatch(r"Default|Profile \d+|Guest Profile", profile.name):
        # chrome://version 显示的是具体 Profile；调试端点写在其上一级用户数据根目录。
        profile = profile.parent
        endpoint_file = profile / "DevToolsActivePort"
    if not endpoint_file.is_file():
        raise FileNotFoundError(
            f"未找到 Chrome 授权调试端点：{endpoint_file}。"
            "请先在 Chrome 的 chrome://inspect/#remote-debugging 启用远程调试，"
            "并填写用户数据根目录（不包含末尾的 Default / Profile 目录）。"
        )
    parts = endpoint_file.read_text(encoding="utf-8").splitlines()
    if len(parts) < 2 or not parts[0].isdigit() or not 0 < int(parts[0]) < 65536:
        raise ValueError("DevToolsActivePort 端口无效，请在 Chrome 启用远程调试")
    if not re.fullmatch(r"/devtools/browser/[A-Za-z0-9-]+", parts[1]):
        raise ValueError("DevToolsActivePort 路径无效")
    return f"ws://127.0.0.1:{int(parts[0])}{parts[1]}"


@contextlib.asynccontextmanager
async def station_auth_scope(session: Any):
    previous = getattr(session, "_station_org_name", "")
    session._station_org_name = ""
    try:
        yield
    finally:
        session._station_org_name = previous


class SharedBrowser:
    """本机浏览器会话。接管已有 Context，任务独占，外部进程永不关闭。"""

    def __init__(self, config_path: Path | None = None) -> None:
        self._browser: Any = None
        self._context: Any = None
        self._pages: list[Any] = []
        self._chrome_proc: subprocess.Popen | None = None
        self._owns_deelevated: bool = False
        self._playwright: Any = None
        self._current_page_idx = 0
        self._profile_dir: Path | None = None
        self._managed_download_dir: Path | None = None
        self._download_root: Path | None = None
        self._managed_download_tasks: set[asyncio.Task[Any]] = set()
        self._chrome_log: Path | None = None
        self._chrome_log_file: Any = None
        self._page_ids: dict[Any, str] = {}
        self._visibility_probes: dict[Any, tuple[Any, int]] = {}
        self._passive_observers: dict[Any, Any] = {}
        self._poisoned_pages: set[Any] = set()
        self._session_invalidated_reason: str = ""
        self._active_session: dict[str, Any] = {}
        self._lifecycle_lock = asyncio.Lock()
        self._execution_lock = asyncio.Lock()
        self._config_path = config_path
        if config_path is not None:
            validate_write_path(config_path, "浏览器状态")
        self._config: dict[str, Any] = {
            "mode": "managed", "endpoint": "http://127.0.0.1:9222",
            "profile_dir": str(default_profile_dir()), "auth_policy": "reuse_only",
            "target_origin": "https://pm.gd.csg.cn",
            "entry_url": "",
            "success_selector": GD_LOGIN_SUCCESS_SELECTOR,
            "identity_selector": GD_IDENTITY_SELECTOR, "expected_identity": "",
        }
        self._run: dict[str, Any] | None = None
        self._resume_event = asyncio.Event()
        self._station_skip = False
        self._cancel_requested = False
        self._manual_pause_requested = False
        self._manual_pause_reason = ""
        self._active_runner: Any = None
        if config_path and config_path.exists():
            import json
            try:
                saved = json.loads(config_path.read_text(encoding="utf-8"))
                self._config.update(saved.get("config", {}))
                # 旧默认值只认现货页的 Element 菜单；门户工作台使用 Ant 菜单。
                # 只迁移原默认值，保留用户自行设置的成功标志。
                _migrate_login_selector(self._config)
                self._run = saved.get("run")
                if isinstance(saved.get("active_session"), dict):
                    self._active_session = dict(saved["active_session"])
                if self._run and self._run.get("state") in ("running", "paused"):
                    self._run.update(state="interrupted", reason="软件已重启，请重新连接并检查现场后重新执行")
            except (OSError, ValueError):
                logger.warning("浏览器配置读取失败，使用默认配置")

    def _save(self) -> None:
        config_path = getattr(self, "_config_path", None)
        if config_path is None:
            return
        import json
        temporary = config_path.with_suffix(".tmp")
        validate_write_path(config_path, "浏览器状态")
        validate_write_path(temporary, "浏览器临时状态")
        config_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "config": getattr(self, "_config", {}),
            "run": getattr(self, "_run", None),
            "active_session": getattr(self, "_active_session", {}),
        }
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        temporary.replace(config_path)

    def configure(self, **values: Any) -> None:
        self._require_idle()
        if self._lifecycle_lock.locked():
            raise RuntimeError("浏览器正在连接或断开，请稍后重试")
        allowed = set(self._config)
        unknown = set(values) - allowed
        if unknown:
            raise ValueError(f"未知浏览器配置: {sorted(unknown)}")
        merged = {**self._config, **values}
        if merged["mode"] not in ("managed", "cdp", "authorized"):
            raise ValueError("不支持的浏览器连接方式")
        if merged["mode"] == "managed":
            validate_write_path(merged["profile_dir"], "浏览器 Profile")
        if merged["auth_policy"] not in ("reuse_only", "reuse_or_auto", "manual"):
            raise ValueError("不支持的登录策略")
        validate_local_endpoint(merged["endpoint"])
        from urllib.parse import urlsplit
        origin = urlsplit(str(merged["target_origin"]).strip())
        if origin.scheme not in ("http", "https") or not origin.netloc:
            raise ValueError("业务站点必须是 http/https 地址")
        merged["target_origin"] = f"{origin.scheme}://{origin.netloc}"
        _migrate_login_selector(merged)
        if merged["expected_identity"] and not merged["identity_selector"]:
            raise ValueError("核对业务身份需要填写身份元素选择器")
        if self.is_running and any(merged[k] != self._config[k] for k in ("mode", "endpoint", "profile_dir")):
            raise RuntimeError("请先断开当前浏览器再修改连接方式")
        self._config = merged
        self._save()

    @property
    def is_running(self) -> bool:
        return self._browser is not None and bool(self._browser.is_connected())

    def _bind_page(self, page: Any) -> None:
        """把这一页设成当前业务页。

        Args:
            page: Playwright 页面对象。

        Returns:
            None: 结果写在实例上。

        Examples:
            >>> browser = SharedBrowser()
            >>> page = type("P", (), {"context": "ctx"})()
            >>> browser._bind_page(page)
            >>> browser._pages == [page] and browser._context == "ctx"
            True
        """
        self._context = page.context
        self._pages = [page]
        self._current_page_idx = 0

    def _bind_failed_page_if_alone(self) -> None:
        """只有错误页时也绑定它，让界面能标出加载失败。

        旁边还有正常网页时不改绑定，避免把错误页盖过业务页。

        Returns:
            None: 没有单独的错误页时保持原绑定。

        Examples:
            >>> callable(SharedBrowser._bind_failed_page_if_alone)
            True
        """
        live = [page for page in self._page_ids if not page.is_closed()]
        failed = [
            page for page in live
            if is_browser_error_page(str(getattr(page, "url", "") or ""))
        ]
        if live and len(failed) == len(live):
            self._bind_page(failed[-1])
            logger.warning("专用浏览器当前页加载失败：{}", getattr(failed[-1], "url", ""))

    @property
    def page(self) -> Any:
        if not self.is_running:
            raise RuntimeError("浏览器未连接或尚未选择业务页面")
        if self._pages:
            page = self._pages[self._current_page_idx]
            if page.is_closed():
                raise RuntimeError("已绑定的业务页面被关闭，请重新选择页面")
            url = str(getattr(page, "url", "") or "")
            if is_browser_error_page(url):
                raise RuntimeError(PAGE_LOAD_FAILED_MESSAGE)
            return page
        live = [page for page in self._page_ids if not page.is_closed()]
        failed = [
            page for page in live
            if is_browser_error_page(str(getattr(page, "url", "") or ""))
        ]
        if live and len(failed) == len(live):
            raise RuntimeError(PAGE_LOAD_FAILED_MESSAGE)
        raise RuntimeError("浏览器未连接或尚未选择业务页面")

    def _require_idle(self) -> None:
        if self._execution_lock.locked():
            raise RuntimeError("浏览器正被任务占用，请先结束当前任务")

    def status(self) -> dict[str, Any]:
        pages = getattr(self, "_pages", [])
        idx = getattr(self, "_current_page_idx", 0)
        page_ids = getattr(self, "_page_ids", {})
        current_url = ""
        if pages and idx < len(pages):
            with contextlib.suppress(Exception):
                current_url = pages[idx].url
        chrome_proc = getattr(self, "_chrome_proc", None)
        managed_dir = getattr(self, "_managed_download_dir", None)
        exec_lock = getattr(self, "_execution_lock", None)
        active_session = getattr(self, "_active_session", None)
        return {
            "running": self.is_running, "page_count": len(page_ids) or len(pages),
            "current_url": current_url, "current_page_idx": idx,
            "selected_page_id": page_ids.get(pages[idx]) if pages else None,
            "owns_process": (chrome_proc is not None and chrome_proc.poll() is None) or (self.is_running and getattr(self, "_owns_deelevated", False)),
            "pid": chrome_proc.pid if chrome_proc else None,
            "download_dir": str(managed_dir) if self.is_running and managed_dir else "",
            "busy": bool(exec_lock.locked()) if exec_lock is not None else False,
            "run": getattr(self, "_run", None),
            "config": dict(getattr(self, "_config", {})),
            "active_session": dict(active_session) if active_session else None,
            "session_invalidated_reason": getattr(self, "_session_invalidated_reason", ""),
        }

    def record_active_session(
        self,
        *,
        station_name: str = "",
        ukey_serial: str = "",
        wifi_ssid: str = "",
        login_identity: str = "",
    ) -> None:
        """记录当前专用浏览器中已登录生效的场站/U-Key/WiFi 身份，供跨任务复用与切换判定。"""
        from datetime import datetime

        self._active_session = {
            "station_name": str(station_name or "").strip(),
            "ukey_serial": str(ukey_serial or "").strip(),
            "wifi_ssid": str(wifi_ssid or "").strip(),
            "login_identity": str(login_identity or "").strip(),
            "logged_in_at": datetime.now().isoformat(timespec="seconds"),
        }
        self._session_invalidated_reason = ""
        self._save()

    def clear_active_session(self) -> None:
        """清除已记录的活跃场站登录态（切站或退出登录后调用）。"""
        self._active_session = {}
        self._session_invalidated_reason = ""
        self._save()

    def active_session_matches(
        self,
        *,
        station_name: str = "",
        ukey_serial: str = "",
        wifi_ssid: str = "",
    ) -> bool:
        """判断当前专用浏览器记录的已登录场站是否与目标场站一致。"""
        active = getattr(self, "_active_session", None)
        if not active:
            return False
        cur_serial = str(active.get("ukey_serial") or "").strip().lower()
        cur_ssid = str(active.get("wifi_ssid") or "").strip()
        cur_name = str(active.get("station_name") or "").strip()
        want_serial = str(ukey_serial or "").strip().lower()
        want_ssid = str(wifi_ssid or "").strip()
        want_name = str(station_name or "").strip()
        compared = 0
        if want_serial and cur_serial:
            compared += 1
            if want_serial != cur_serial:
                return False
        if want_ssid and cur_ssid:
            compared += 1
            if want_ssid != cur_ssid:
                return False
        if want_name and cur_name:
            compared += 1
            if want_name != cur_name:
                return False
        return compared > 0

    def mark_session_invalidated(self, reason: str) -> None:
        """被动观测到非公开页 HTTP 401 等会话失效信号时置位，提示下次检查走重登。"""
        text = str(reason or "").strip()
        if text:
            self._session_invalidated_reason = text[:200]

    def clear_session_invalidation(self) -> None:
        """重新登录或复核通过后清除会话失效标记。"""
        self._session_invalidated_reason = ""

    def mark_page_poisoned(self, page: Any) -> None:
        """标记触发过瑞数空 HTML 400 的失效文档页。"""
        if page is not None:
            poisoned = getattr(self, "_poisoned_pages", None)
            if poisoned is None:
                poisoned = set()
                self._poisoned_pages = poisoned
            poisoned.add(page)

    def is_page_poisoned(self, page: Any) -> bool:
        return page in getattr(self, "_poisoned_pages", ())

    def sync_bound_page(self, page: Any) -> None:
        """实时同步工作流当前聚焦标签页到共享会话，避免顶栏与实际操作页错位。"""
        if page is None:
            return
        try:
            if page.is_closed():
                return
        except Exception:
            return
        import uuid

        page_ids = getattr(self, "_page_ids", None)
        if page_ids is None:
            page_ids = {}
            self._page_ids = page_ids
        page_ids.setdefault(page, uuid.uuid4().hex)
        self._bind_page(page)
        if getattr(self, "_busy", False):
            self._attach_passive_observer(page)

    def _attach_passive_observer(self, page: Any) -> None:
        """只读被动挂载响应监听器：不改请求/响应体，仅感知业务 401 与网关 400。"""
        observers = getattr(self, "_passive_observers", None)
        if observers is None:
            observers = {}
            self._passive_observers = observers
        if page is None or page in observers:
            return
        on_fn = getattr(page, "on", None)
        if not callable(on_fn):
            return

        def _on_response(response: Any) -> None:
            try:
                from urllib.parse import urlsplit

                status = int(getattr(response, "status", 0) or 0)
                if status not in (400, 401):
                    return
                resp_url = str(getattr(response, "url", "") or "")
                cfg = getattr(self, "_config", {})
                target_host = urlsplit(cfg.get("target_origin", "")).netloc
                if target_host and urlsplit(resp_url).netloc != target_host:
                    return
                page_url = str(getattr(page, "url", "") or "")
                if status == 401 and not is_public_portal_url(page_url):
                    path = urlsplit(resp_url).path or resp_url[:80]
                    self.mark_session_invalidated(f"业务接口返回 HTTP 401（{path}）")
                elif status == 400:
                    headers = getattr(response, "headers", None) or {}
                    ct = str(headers.get("content-type", "") if isinstance(headers, dict) else "").lower()
                    if "text/html" in ct:
                        self.mark_page_poisoned(page)
            except Exception:
                return

        try:
            on_fn("response", _on_response)
            observers[page] = _on_response
        except Exception:
            return

    def _detach_passive_observers(self, pages: Any = None) -> None:
        """卸载被动响应监听器，避免执行结束或断开连接后残留页面 listener。"""
        observers = getattr(self, "_passive_observers", None)
        if not observers:
            return
        targets = list(observers.keys()) if pages is None else [p for p in pages if p in observers]
        for page in targets:
            cb = observers.pop(page, None)
            if cb is None:
                continue
            rem = getattr(page, "remove_listener", None) or getattr(page, "off", None)
            if callable(rem):
                with contextlib.suppress(Exception):
                    rem("response", cb)

    async def clear_origin_session(self, origin: str = "") -> None:
        """切换场站时清理目标源的 Cookie 与前端存储，避免不同 U-Key 会话串台。"""
        cfg = getattr(self, "_config", {})
        target = (origin or cfg.get("target_origin") or "").strip()
        pages = getattr(self, "_pages", [])
        idx = getattr(self, "_current_page_idx", 0)
        page = pages[idx] if pages and idx < len(pages) else getattr(self, "page", None)
        if page is not None and not getattr(page, "is_closed", lambda: False)():
            with contextlib.suppress(Exception):
                new_cdp = getattr(getattr(page, "context", None), "new_cdp_session", None)
                if callable(new_cdp):
                    cdp = await new_cdp(page)
                    try:
                        if target:
                            await cdp.send("Storage.clearDataForOrigin", {
                                "origin": target,
                                "storageTypes": "cookies,local_storage,session_storage,indexeddb,cache_storage",
                            })
                    finally:
                        with contextlib.suppress(Exception):
                            await cdp.detach()
        context = getattr(self, "_context", None) or (getattr(page, "context", None) if page is not None else None)
        if context is not None and hasattr(context, "clear_cookies"):
            with contextlib.suppress(Exception):
                await context.clear_cookies()
        self.clear_active_session()

    async def list_pages(self) -> list[dict[str, Any]]:
        if not self.is_running:
            return []
        import uuid
        result = []
        live = set()
        target_origin = str(self._config.get("target_origin") or "")
        for context_index, context in enumerate(self._browser.contexts):
            for page in context.pages:
                if page.is_closed():
                    continue
                live.add(page)
                self._attach_passive_observer(page)
                page_id = self._page_ids.setdefault(page, uuid.uuid4().hex)
                title = ""
                with contextlib.suppress(Exception):
                    title = await asyncio.wait_for(page.title(), 2)
                url = str(page.url or "")
                result.append({
                    "id": page_id,
                    "context": context_index,
                    "title": title,
                    "url": url,
                    "load_error": is_browser_error_page(url),
                    "kind": classify_page_kind(url, target_origin),
                    "poisoned": page in self._poisoned_pages,
                })
        self._page_ids = {p: key for p, key in self._page_ids.items() if p in live}
        self._poisoned_pages = {p for p in getattr(self, "_poisoned_pages", set()) if p in live}
        stale_obs = [p for p in getattr(self, "_passive_observers", {}) if p not in live]
        if stale_obs:
            self._detach_passive_observers(stale_obs)
        for page in [page for page in self._visibility_probes if page not in self._page_ids]:
            await self._discard_visibility_probe(page)
        return result

    async def select_page(self, page_id: str) -> None:
        async with self._lifecycle_lock:
            self._require_idle()
            await self.list_pages()
            self._require_idle()
            page = next((p for p, key in self._page_ids.items() if key == page_id), None)
            if page is None:
                raise ValueError("页面已关闭或不属于当前连接，请刷新页面列表")
            self._context = page.context
            self._pages = [page]
            self._current_page_idx = 0
            await self._activate_bound_tab(page)

    async def _activate_bound_tab(self, page: Any) -> None:
        """把页面设成窗口里选中的标签。

        关闭当前标签或新开业务页之后如果不激活，Chrome 标签栏会没有任何选中项。
        后台标签的签名也容易被网关拒绝。

        Args:
            page: 要激活的页面。

        Returns:
            None: 没有 bring_to_front 或调用失败时只记警告。

        Examples:
            >>> SharedBrowser._activate_bound_tab.__name__
            '_activate_bound_tab'
        """
        bring = getattr(page, "bring_to_front", None)
        if not callable(bring):
            return
        try:
            result = bring()
            if inspect.isawaitable(result):
                await result
        except Exception as exc:
            logger.warning("未能把绑定页带到前台: {}", exc)

    async def follow_active_page(self) -> list[dict[str, Any]]:
        """空闲时把绑定页改成专用浏览器里当前可见的网页标签，并返回页面列表。

        任务占用期间不改绑定。读取可见性走独立脚本环境，不进页面自己的脚本。
        多个窗口同时各有一个可见标签时不猜测，保持原绑定。
        """
        if not self.is_running:
            return []
        if self._execution_lock.locked() or self._lifecycle_lock.locked():
            return await self.list_pages()
        async with self._lifecycle_lock:
            if self._execution_lock.locked() or not self.is_running:
                return await self.list_pages()
            pages = await self.list_pages()
            page, _focused = await self._foreground_http_page()
            if page is not None and self._pages != [page]:
                self._context = page.context
                self._pages = [page]
                self._current_page_idx = 0
                logger.info("已跟随浏览器当前标签页: {}", self._page_label(page))
                # 只在改绑定时激活一次。页面列表会反复调用这里，
                # 浏览器只是在后台时不能每次都把它抢到前台。
                await self._activate_bound_tab(page)
            return pages

    async def reset_cookies_and_reload(self) -> dict[str, Any]:
        """清掉绑定页站点的 cookie 再刷新该页。

        现场常见的半登录/残留会话靠这一下回到干净状态。
        httpOnly cookie 要走 CDP ``Storage.clearDataForOrigin``；
        取不到 CDP 时退回上下文级的 clear_cookies。
        localStorage / sessionStorage 不动（那是工作流里的 reset_site_storage 的事）。
        """
        from urllib.parse import urlsplit

        async with self._lifecycle_lock:
            self._require_idle()
            page = self.page
            url = page.url or ""
            parts = urlsplit(url)
            if not parts.scheme.startswith("http"):
                raise RuntimeError(f"当前绑定页不是网页，无法重置刷新: {url or '空页'}")
            origin = f"{parts.scheme}://{parts.netloc}"

            cleared_by = ""
            try:
                cdp = await page.context.new_cdp_session(page)
                try:
                    await cdp.send(
                        "Storage.clearDataForOrigin",
                        {"origin": origin, "storageTypes": "cookies"},
                    )
                finally:
                    with contextlib.suppress(Exception):
                        await cdp.detach()
                cleared_by = "cdp"
            except Exception as exc:
                logger.warning("CDP 清 cookie 失败，退回 context.clear_cookies: {}", exc)
                await page.context.clear_cookies()
                cleared_by = "context"

            await page.reload(wait_until="domcontentloaded", timeout=30000)
            self._poisoned_pages.discard(page)
            self.clear_active_session()
            logger.info("已清 cookie 并刷新: {}（{}）", origin, cleared_by)
            return {"origin": origin, "url": page.url, "cleared_by": cleared_by}

    async def _foreground_http_page(self) -> tuple[Any, bool]:
        """找出要绑定的网页标签。

        第二个值表示这个标签当前是否已在窗口里获得焦点。
        跟随逻辑只在绑定对象发生变化时把它带到前台。

        Returns:
            tuple[Any, bool]: 页面，以及它是否已有焦点。没有候选页时页面为 None。
        """
        candidates = [
            page for page in self._page_ids
            if not page.is_closed() and str(getattr(page, "url", "")).startswith(("http://", "https://"))
        ]
        # Chrome can report hasFocus() and visibilityState as true for two tabs
        # in the same window. On macOS, ask Chrome which tab is actually selected.
        if sys.platform == "darwin" and len(candidates) > 1:
            active_urls = await self._macos_active_tab_urls()
            native_matches = [page for page in candidates if page.url in active_urls]
            if len(native_matches) == 1:
                return native_matches[0], True
        states = await asyncio.gather(*(self._tab_focus(page) for page in candidates), return_exceptions=True)
        visible: list[Any] = []
        focused: list[Any] = []
        for page, state in zip(candidates, states):
            if not isinstance(state, tuple):
                continue
            is_visible, is_focused = state
            if is_focused:
                focused.append(page)
            elif is_visible:
                visible.append(page)
        if len(focused) == 1:
            return focused[0], True
        if len(visible) == 1 and not focused:
            return visible[0], False
        if not focused and not visible and len(candidates) > 1:
            # 浏览器在后台（最小化/被别的窗口盖住）时没有“当前标签”，
            # 各页的 hasFocus 全是 false。此时跟随最右侧（最新）的业务页：
            # 旧文档的动态签名可能已经失效，新文档才是有效的那份。
            flag = str(self._config.get("follow_newest_tab", "true")).lower()
            if flag not in ("false", "0", "off", "no"):
                target = str(self._config.get("target_origin") or "")
                if not target:
                    with contextlib.suppress(Exception):
                        binding_url = urlsplit(self._pages[0].url)
                        target = f"{binding_url.scheme}://{binding_url.netloc}"
                scoped = [
                    page for page in candidates
                    if target and str(getattr(page, "url", "")).startswith(target)
                ] or candidates
                return scoped[-1], False
        return None, False

    async def _macos_active_tab_urls(self) -> set[str]:
        script = (
            'tell application "Google Chrome"\n'
            'set activeURLs to {}\n'
            'repeat with browserWindow in windows\n'
            'set end of activeURLs to URL of active tab of browserWindow\n'
            'end repeat\n'
            'set AppleScript\'s text item delimiters to linefeed\n'
            'return activeURLs as text\n'
            'end tell'
        )
        try:
            result = await asyncio.to_thread(
                subprocess.run, ["osascript", "-e", script],
                capture_output=True, text=True, timeout=1.5, check=False,
            )
            if result.returncode == 0:
                return {url.strip() for url in result.stdout.splitlines() if url.strip()}
        except (OSError, subprocess.TimeoutExpired):
            pass
        return set()

    async def _tab_focus(self, page: Any) -> tuple[bool, bool] | None:
        try:
            return await asyncio.wait_for(self._read_tab_focus(page), 0.8)
        except Exception:
            await self._discard_visibility_probe(page)
            return None

    async def _read_tab_focus(self, page: Any) -> tuple[bool, bool]:
        session, context_id = self._visibility_probes.get(page, (None, None))
        if session is None:
            session = await page.context.new_cdp_session(page)
            tree = await session.send("Page.getFrameTree")
            world = await session.send("Page.createIsolatedWorld", {
                "frameId": tree["frameTree"]["frame"]["id"],
                "worldName": "spider-gd-tab-visibility",
            })
            context_id = world["executionContextId"]
            self._visibility_probes[page] = (session, context_id)
        result = await session.send("Runtime.evaluate", {
            "expression": (
                "(document.visibilityState==='visible'?'visible':'hidden')"
                "+ ' ' + (document.hasFocus()?'1':'0')"
            ),
            "contextId": context_id,
            "returnByValue": True,
        })
        value = str((result.get("result") or {}).get("value") or "")
        visible, _, focused = value.partition(" ")
        return visible == "visible", focused == "1"

    async def _discard_visibility_probe(self, page: Any) -> None:
        probe = self._visibility_probes.pop(page, None)
        if probe is None:
            return
        with contextlib.suppress(Exception):
            await probe[0].detach()

    async def isolated_evaluate(
        self, page: Any, expression: str, *, timeout: float = 2.0
    ) -> tuple[bool, Any]:
        """在 CDP 隔离世界执行只读 JS，绝不污染页面主世界或注入 Playwright InjectedScript。

        Returns:
            tuple[bool, Any]: ``(True, value)`` 表示成功；``(False, None)`` 表示页面不支持 CDP 隔离世界。
        """
        ctx = getattr(page, "context", None)
        new_cdp = getattr(ctx, "new_cdp_session", None)
        if not callable(new_cdp):
            return False, None
        probes = getattr(self, "_visibility_probes", None)
        if probes is None:
            probes = {}
            self._visibility_probes = probes
        for attempt in range(2):
            try:
                probe = probes.get(page)
                if probe is None:
                    cdp = await asyncio.wait_for(new_cdp(page), timeout)
                    tree = await asyncio.wait_for(cdp.send("Page.getFrameTree"), timeout)
                    world = await asyncio.wait_for(
                        cdp.send("Page.createIsolatedWorld", {
                            "frameId": tree["frameTree"]["frame"]["id"],
                            "worldName": "spider-gd-tab-visibility",
                        }),
                        timeout,
                    )
                    context_id = world["executionContextId"]
                    probes[page] = (cdp, context_id)
                else:
                    cdp, context_id = probe
                result = await asyncio.wait_for(
                    cdp.send("Runtime.evaluate", {
                        "expression": expression,
                        "contextId": context_id,
                        "returnByValue": True,
                    }),
                    timeout,
                )
                if result.get("exceptionDetails"):
                    if attempt == 0:
                        await self._discard_visibility_probe(page)
                        continue
                    return False, None
                return True, (result.get("result") or {}).get("value")
            except Exception:
                await self._discard_visibility_probe(page)
                if attempt == 1:
                    return False, None
        return False, None

    @staticmethod
    def _page_label(page: Any) -> str:
        from urllib.parse import urlsplit, urlunsplit

        parts = urlsplit(str(getattr(page, "url", "")))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", parts.fragment.split("?", 1)[0]))[:160]

    async def _connect(self, endpoint: str) -> None:
        from playwright.async_api import async_playwright
        import httpx
        validate_local_endpoint(endpoint)
        if endpoint.startswith(("http://", "https://")):
            probe_url = endpoint.rstrip("/") + "/json/version"
            try:
                async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=5) as client:
                    response = await client.get(probe_url)
                    response.raise_for_status()
                    endpoint = response.json()["webSocketDebuggerUrl"]
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    raise RuntimeError(
                        f"{endpoint} 有程序响应，但没有提供 Chrome 调试接口（/json/version 返回 404）。"
                        "请用“打开专用浏览器”，或用独立用户数据目录及 --remote-debugging-port 启动 Chrome；"
                        "日常 Chrome 可尝试“Chrome 当前会话授权连接”。"
                    ) from exc
                raise RuntimeError(f"Chrome 调试接口返回 HTTP {exc.response.status_code}：{probe_url}") from exc
            except (httpx.ConnectError, httpx.TimeoutException) as exc:
                raise RuntimeError(
                    f"无法连接 {endpoint}。请确认 Chrome 已使用 --remote-debugging-port 启动，"
                    "或选择“打开专用浏览器”。"
                ) from exc
            except (ValueError, KeyError, TypeError) as exc:
                raise RuntimeError(f"{endpoint} 返回的不是有效 Chrome 调试接口数据") from exc
            validate_local_endpoint(endpoint)
        self._playwright = await async_playwright().start()
        try:
            try:
                self._browser = await self._playwright.chromium.connect_over_cdp(endpoint, timeout=60000)
            except Exception as exc:
                if "Browser.setDownloadBehavior" not in str(exc) or "Browser context management is not supported" not in str(exc):
                    raise
                # Chrome may keep the profile process alive after its last tab is
                # closed. Playwright's download setup fails until a tab exists.
                temporary = await self._playwright.chromium.connect_over_cdp(
                    endpoint, timeout=60000, no_defaults=True,
                )
                try:
                    if temporary.contexts and not any(context.pages for context in temporary.contexts):
                        await temporary.contexts[0].new_page()
                        logger.info("旧专用浏览器没有标签页，已补建空白页以恢复连接")
                finally:
                    with contextlib.suppress(Exception):
                        await temporary.close()
                try:
                    self._browser = await self._playwright.chromium.connect_over_cdp(endpoint, timeout=60000)
                except Exception:
                    logger.warning("Chrome 仍不支持接管下载设置，改用浏览器原有下载设置接入")
                    self._browser = await self._playwright.chromium.connect_over_cdp(
                        endpoint, timeout=60000, no_defaults=True,
                    )
            if not self._browser.contexts:
                raise RuntimeError("浏览器没有可复用的 Context；不会自动创建隔离 Context")
            await self.list_pages()
            # 接管后优先绑定唯一业务页；同域多页时优先选活跃工作台页，避免顶栏指向错页签。
            from urllib.parse import urlsplit
            target_origin = str(self._config["target_origin"])
            matches = [p for p in self._page_ids if urlsplit(p.url).netloc == urlsplit(target_origin).netloc]
            if len(matches) == 1:
                self._bind_page(matches[0])
            elif len(matches) > 1:
                workbenches = [
                    p for p in matches
                    if classify_page_kind(str(getattr(p, "url", "") or ""), target_origin) == "workbench"
                    and p not in self._poisoned_pages
                ]
                if len(workbenches) == 1:
                    self._bind_page(workbenches[0])
            elif not self._pages:
                self._bind_failed_page_if_alone()
        except BaseException:
            await self._detach()
            raise

    async def connect(self, endpoint: str) -> None:
        async with self._lifecycle_lock:
            self._require_idle()
            if self.is_running:
                raise RuntimeError("请先断开当前浏览器")
            await self._detach()
            self._chrome_proc = None  # 手动接入的实例不归本次连接拥有
            self._close_chrome_log()
            await self._connect(endpoint)

    async def connect_authorized(self, profile_dir: str) -> None:
        await self.connect(read_authorized_endpoint(Path(profile_dir).expanduser()))

    async def ensure_connected(self) -> None:
        if self.is_running:
            return
        if self._config["mode"] == "cdp":
            await self.connect(self._config["endpoint"])
        elif self._config["mode"] == "authorized":
            await self.connect_authorized(self._config["profile_dir"])
        else:
            await self.start(startup_url(
                self._config["target_origin"], str(self._config.get("entry_url") or "")
            ))

    async def start(self, url: str = "https://pm.gd.csg.cn/portal/#/home") -> None:
        async with self._lifecycle_lock:
            self._require_idle()
            if self.is_running:
                return
            await self._detach()
            chrome_path = _get_chrome_path()
            if not chrome_path:
                raise RuntimeError("找不到系统 Chrome 浏览器")
            profile = Path(self._config["profile_dir"]).expanduser().resolve()
            validate_write_path(profile, "浏览器 Profile")
            validate_write_path(profile / "chrome.log", "浏览器日志")
            validate_write_path(profile / "spider-cdp-endpoint", "浏览器端点记录")
            validate_write_path(self._download_root or profile / "downloads", "浏览器下载目录")
            profile.mkdir(parents=True, exist_ok=True)
            self._profile_dir = profile
            # 上次软件退出后 Chrome 可能仍在。先尝试其已登记端点，不抢占 Profile。
            endpoint_file = profile / "spider-cdp-endpoint"
            if endpoint_file.exists():
                saved_endpoint = ""
                try:
                    saved_endpoint = endpoint_file.read_text().strip()
                    if not saved_endpoint.startswith("ws://"):
                        raise ValueError("旧端点记录需要重新连接")
                    await self._connect(saved_endpoint)
                    self._configure_managed_downloads(profile)
                    blank_pages = [page for page in self._page_ids if page.url == "about:blank"]
                    if not self._page_ids or len(self._page_ids) == len(blank_pages) == 1:
                        page = blank_pages[0] if blank_pages else await self._browser.contexts[0].new_page()
                        self._context = page.context
                        self._pages = [page]
                        self._current_page_idx = 0
                        await self.list_pages()
                        with contextlib.suppress(Exception):
                            await page.goto(url, wait_until="commit", timeout=10000)
                    return
                except Exception as exc:
                    # A live Chrome owns this profile. Starting a second one only
                    # hands off to it and obscures the real connection error.
                    import httpx
                    from urllib.parse import urlsplit
                    try:
                        parts = urlsplit(saved_endpoint)
                        if parts.scheme == "ws" and parts.hostname in ("127.0.0.1", "localhost") and parts.port:
                            async with httpx.AsyncClient(trust_env=False, timeout=2) as client:
                                probe = await client.get(f"http://127.0.0.1:{parts.port}/json/version")
                                if probe.status_code == 200 and probe.json().get("webSocketDebuggerUrl") == saved_endpoint:
                                    raise RuntimeError(f"已有专用 Chrome 正在运行，但接入失败：{exc}") from exc
                    except (httpx.HTTPError, ValueError):
                        await asyncio.to_thread(self._cleanup_orphan_chrome_for_profile, profile)
            elif (profile / "lockfile").exists():
                # 上次未写下端点文件但遗留了同 Profile 进程时，先清理残留避免新进程退化为交接退出。
                await asyncio.to_thread(self._cleanup_orphan_chrome_for_profile, profile)
            port = _allocate_cdp_port()
            endpoint = f"http://127.0.0.1:{port}"
            self._chrome_log = profile / "chrome.log"
            self._chrome_log_file = self._chrome_log.open("wb")
            self._chrome_proc = subprocess.Popen(
                _build_launch_args(chrome_path, profile, headless=_headless_requested(), cdp_port=port) + [url],
                stdout=subprocess.DEVNULL, stderr=self._chrome_log_file,
            )
            try:
                import httpx
                import time as _time

                # Windows 管理员进程拉起 Chrome 时，Chrome 会自动降权派生 --do-not-de-elevate
                # 子进程监听同一调试端口，父进程随即以 exit code 0 正常退出。
                # 因此仅对非 0 退出码立刻报错；exit code 0 须继续等待最多 8s 确认降权子进程是否已就绪。
                zero_exit_deadline: float | None = None
                async with httpx.AsyncClient(trust_env=False, timeout=1) as client:
                    for _ in range(60):
                        try:
                            response = await client.get(endpoint + "/json/version")
                            response.raise_for_status()
                            if self._chrome_proc is not None and self._chrome_proc.poll() is not None:
                                self._chrome_proc = None
                                self._owns_deelevated = True
                                self._close_chrome_log()
                            break
                        except httpx.HTTPError:
                            pass
                        code = self._chrome_proc.poll() if self._chrome_proc is not None else None
                        if code is not None:
                            if code != 0:
                                raise RuntimeError(self._describe_exit("Chrome 启动失败（请检查 Profile 是否已被占用）", code, self._chrome_log_tail()))
                            now_mono = _time.monotonic()
                            if zero_exit_deadline is None:
                                zero_exit_deadline = now_mono + 8.0
                                logger.info("Chrome 启动进程已正常移交（code=0，可能为 Windows 管理员自动降权），继续等待 CDP 端口 {} 就绪...", port)
                            elif now_mono >= zero_exit_deadline:
                                raise RuntimeError(self._describe_exit("Chrome 启动失败（请检查 Profile 是否已被占用）", code, self._chrome_log_tail()))
                        await asyncio.sleep(0.25)
                    else:
                        raise RuntimeError("Chrome 调试端口启动超时")
                await self._connect(endpoint)
                self._configure_managed_downloads(profile)
                endpoint_file.write_text(response.json()["webSocketDebuggerUrl"])
                if not self._pages:
                    pages = [p for p in self._page_ids if p.url == url or p.url == "about:blank"]
                    if len(pages) == 1:
                        self._context = pages[0].context
                        self._pages = [pages[0]]
            except BaseException:
                await self._detach()
                await self._terminate_owned()
                raise

    def set_download_dir(self, directory: str) -> None:
        """同步应用设置的下载目录，已开始的下载继续保存到原路径。"""
        preferred = Path(directory).expanduser().resolve() if directory.strip() else None
        if preferred is not None:
            validate_write_path(preferred, "下载目录")
        if preferred == self._download_root:
            return
        if self._managed_download_dir is not None:
            destination = preferred or self._profile_dir / "downloads"
            validate_write_path(destination, "浏览器下载目录")
            destination.mkdir(parents=True, exist_ok=True)
            self._managed_download_dir = destination
        self._download_root = preferred

    def _configure_managed_downloads(self, profile: Path) -> None:
        """Save a permanent copy of each managed Chrome download."""
        download_dir = self._download_root or profile / "downloads"
        download_dir.mkdir(parents=True, exist_ok=True)
        self._managed_download_dir = download_dir
        for context in self._browser.contexts:
            for page in context.pages:
                self._track_managed_downloads(page)
            context.on("page", self._track_managed_downloads)

    def _track_managed_downloads(self, page: Any) -> None:
        def received(download: Any) -> None:
            if self._active_runner is not None:
                return
            task = asyncio.create_task(self._save_managed_download(download))
            self._managed_download_tasks.add(task)
            task.add_done_callback(self._managed_download_tasks.discard)
        page.on("download", received)

    async def _save_managed_download(self, download: Any) -> None:
        if self._managed_download_dir is None:
            return
        # WorkflowRunner saves automated exports into the task's configured
        # location. A second managed-browser copy would create stray files in
        # the global root (and suffix duplicates with random IDs).
        if self._active_runner is not None:
            return
        name = Path(download.suggested_filename).name or "download"
        target = self._managed_download_dir / name
        if target.exists():
            import uuid
            target = target.with_name(f"{target.stem}-{uuid.uuid4().hex[:8]}{target.suffix}")
        try:
            validate_write_path(target, "浏览器下载文件")
            await download.save_as(str(target))
            logger.info("专用浏览器下载已保存: {}（原始文件名: {}）", target, name)
        except Exception:
            logger.exception("专用浏览器下载保存失败: {}", target)

    async def _detach(self) -> None:
        if self._managed_download_tasks:
            done, pending = await asyncio.wait(self._managed_download_tasks, timeout=30)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            self._managed_download_tasks.clear()
        probes = list(self._visibility_probes.values())
        self._visibility_probes = {}
        for session, _context_id in probes:
            with contextlib.suppress(Exception):
                await session.detach()
        if self._playwright is not None:
            with contextlib.suppress(Exception):
                await self._playwright.stop()
        self._playwright = self._browser = self._context = None
        self._pages = []
        self._page_ids = {}
        self._detach_passive_observers()
        self._poisoned_pages.clear()
        self._current_page_idx = 0
        self._managed_download_dir = None

    async def detach(self) -> None:
        async with self._lifecycle_lock:
            self._require_idle()
            await self._detach()

    @staticmethod
    def _cleanup_orphan_chrome_for_profile(profile: Path) -> int:
        """清理占着同一 --user-data-dir 但 CDP 已失联的僵尸 Chrome 进程，避免永久 profile 冲突。"""
        marker = str(profile.resolve())
        killed = 0
        try:
            if sys.platform == "win32":
                from spider_gd.infrastructure.proc import run_capture

                escaped = marker.replace("'", "''")
                ps = (
                    f"Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
                    f"Where-Object {{ $_.CommandLine -like '*{escaped}*' }} | "
                    f"ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; $_.ProcessId }}"
                )
                res = run_capture(["powershell", "-NoProfile", "-Command", ps], timeout=10)
                killed = len([ln for ln in (res.stdout or "").splitlines() if ln.strip().isdigit()])
            else:
                res = subprocess.run(["pgrep", "-f", f"--user-data-dir={marker}"], capture_output=True, text=True, timeout=5)
                for ln in (res.stdout or "").splitlines():
                    if ln.strip().isdigit():
                        with contextlib.suppress(OSError):
                            import os, signal
                            os.kill(int(ln.strip()), signal.SIGTERM)
                            killed += 1
            if killed:
                logger.warning("已清理 {} 个占用同一 Profile 且 CDP 失联的僵尸 Chrome 进程 ({})", killed, marker)
        except Exception as exc:
            logger.debug("清理僵尸 Chrome 跳过: {}", exc)
        return killed

    async def _terminate_owned(self) -> None:
        if self._chrome_proc is not None:
            proc, self._chrome_proc = self._chrome_proc, None
            if proc.poll() is None:
                proc.terminate()
                try:
                    await asyncio.to_thread(proc.wait, timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    await asyncio.to_thread(proc.wait, timeout=5)
        if getattr(self, "_owns_deelevated", False):
            self._owns_deelevated = False
            profile = getattr(self, "_profile_dir", None)
            if profile is not None:
                await asyncio.to_thread(self._cleanup_orphan_chrome_for_profile, profile)
        self._close_chrome_log()

    async def close(self) -> None:
        async with self._lifecycle_lock:
            self._require_idle()
            await self._detach()
            await self._terminate_owned()
        # 持久 Profile 不随 close 删除。

    def _chrome_log_tail(self, limit: int = 400) -> str:
        if self._chrome_log is None:
            return ""
        self._close_chrome_log()
        try:
            return self._chrome_log.read_text(encoding="utf-8", errors="replace").strip()[-limit:]
        except OSError:
            return ""

    def _close_chrome_log(self) -> None:
        if self._chrome_log_file is not None:
            self._chrome_log_file.close()
            self._chrome_log_file = None

    @staticmethod
    def _describe_exit(last_error: str, exit_code: int | None, detail: str) -> str:
        message = last_error
        if exit_code is not None:
            message = f"{last_error} (0x{exit_code & 0xFFFFFFFF:08X})"
            if exit_code & 0xFFFFFFFF == 0x80000003:
                message += "；0x80000003 表示断点异常，需结合 Chrome 输出判断崩溃原因"
                hint = _chrome_exit_hint()
                if hint:
                    message += f"，{hint}"
        return f"{message}；Chrome 输出: {detail}" if detail else message

    def inject_into(self, runner: Any) -> None:
        if not self.is_running:
            raise RuntimeError("共享浏览器未启动，无法注入")
        page = self.page
        runner.browser, runner.context = self._browser, page.context
        runner.chrome_proc = None
        runner.pages = [page]
        runner._current_page_idx = 0
        runner._shared_session = self
        runner._protected_pages = set(page.context.pages)

    def sync_from(self, runner: Any) -> None:
        """同步工作流结束时正在聚焦的存活页面到共享会话，避免顶栏与实际标签错位。"""
        page = getattr(runner, "page", None)
        if page is None:
            return
        try:
            if page.is_closed():
                return
        except Exception:
            return
        self.sync_bound_page(page)

    async def check_auth(
        self, page: Any = None, *, require_storage_keys: list[str] | None = None,
    ) -> dict[str, Any]:
        """无感判断当前页是否已经登录业务站。

        优先通过 CDP 隔离世界执行只读 DOM 探针（零主世界注入、零 localStorage 读取、
        零伪造接口请求，杜绝瑞数反爬误伤）；在无 CDP 能力的测试桩中安全回落到 locator。
        """
        from urllib.parse import urlsplit
        try:
            try:
                page = page or self.page
            except RuntimeError as exc:
                reason = str(exc)
                if reason == PAGE_LOAD_FAILED_MESSAGE:
                    return {"state": "unauthenticated", "reason": reason}
                raise
            if is_browser_error_page(str(getattr(page, "url", "") or "")):
                return {"state": "unauthenticated", "reason": PAGE_LOAD_FAILED_MESSAGE}
            if urlsplit(page.url).netloc != urlsplit(self._config["target_origin"]).netloc:
                return {"state": "unauthenticated", "reason": "当前页面不是配置的业务站点"}
            if getattr(self, "_session_invalidated_reason", ""):
                return {
                    "state": "unauthenticated",
                    "reason": f"会话已失效，需重新登录（{self._session_invalidated_reason}）",
                }
            from spider_gd.core.crawler.workbench_popup import read_workbench_popup

            popup = await read_workbench_popup(page)
            if popup:
                text = str(popup.get("text") or "").replace("\n", " ").strip()[:120]
                logger.info("登录检查看到待处理弹窗: {}", text or "无文本")
                return {"state": "challenge", "reason": "业务页面存在待处理弹窗"}
            if is_public_portal_url(page.url):
                return {"state": "unauthenticated", "reason":
                        f"当前是门户公开首页或登录页，尚未进入工作台（检查页：{self._page_label(page)}）"}

            selector = self._config["success_selector"]
            station_org = getattr(self, "_station_org_name", "")
            need_identity = bool(self._config["expected_identity"] or station_org)
            identity_selector = self._config.get("identity_selector", "") if need_identity else ""
            if station_org and not identity_selector:
                return {"state": "unknown", "reason": "核对场站单位需要配置当前业务身份选择器"}

            used_isolated, probe = await self.isolated_evaluate(
                page, _build_auth_probe_expr(selector, identity_selector),
            )
            visible = False
            identity = ""
            if used_isolated and isinstance(probe, dict):
                if probe.get("errorModal"):
                    return {"state": "challenge", "reason": f"业务页面存在待处理弹窗：{probe['errorModal']}"}
                visible = bool(probe.get("successVisible"))
                if probe.get("loginFormVisible") and not visible:
                    return {
                        "state": "unauthenticated",
                        "reason": f"当前页显示登录表单，尚未进入工作台（检查页：{self._page_label(page)}）",
                    }
                if not visible:
                    return {"state": "unauthenticated", "reason":
                            f"尚未出现配置的登录成功标志（检查页：{self._page_label(page)}；选择器：{selector}）"}
                if need_identity:
                    id_count = int(probe.get("identityCount") or 0)
                    id_vis = bool(probe.get("identityVisible"))
                    if station_org and (id_count != 1 or not id_vis):
                        return {"state": "unknown", "reason": "当前业务单位不可读或身份选择器不唯一"}
                    identity = str(probe.get("identityText") or "").strip()
            else:
                matches = page.locator(selector) if selector else None
                if matches is not None:
                    for index in range(await matches.count()):
                        if await matches.nth(index).is_visible():
                            visible = True
                            break
                if not visible:
                    return {"state": "unauthenticated", "reason":
                            f"尚未出现配置的登录成功标志（检查页：{self._page_label(page)}；选择器：{selector}）"}
                if need_identity:
                    identities = page.locator(identity_selector)
                    if station_org and (await identities.count() != 1
                                        or not await identities.first.is_visible()):
                        return {"state": "unknown", "reason": "当前业务单位不可读或身份选择器不唯一"}
                    identity = (await identities.first.inner_text(timeout=3000)).strip()

            if need_identity:
                if (self._config["expected_identity"]
                        and identity != self._config["expected_identity"]):
                    return {"state": "wrong_account", "reason": "当前业务身份与配置不一致"}
                if station_org:
                    import unicodedata

                    from spider_gd.core.station_profile import normalize_org_name

                    folded_identity = "".join(unicodedata.normalize("NFKC", identity).split())
                    if not folded_identity or folded_identity.endswith(("...", "…")):
                        return {
                            "state": "unknown", "reason": "当前业务单位为空或被截断，无法核对场站",
                        }
                    keyword, unit = normalize_org_name(station_org), normalize_org_name(identity)
                    if len(keyword) < 2 or len(unit) < 2 or keyword not in unit:
                        return {
                            "state": "wrong_account",
                            "reason": f"当前业务单位与场站单位关键字「{station_org}」不一致",
                        }
            return {"state": "authenticated", "identity": identity}
        except Exception as exc:
            return {"state": "unknown", "reason": f"登录状态无法确认: {exc}"}

    async def require_auth(
        self, *, allow_auto: bool = False, page: Any = None,
        require_storage_keys: list[str] | None = None,
    ) -> bool:
        auth = await self.check_auth(page, require_storage_keys=require_storage_keys)
        while True:
            if auth["state"] == "authenticated":
                return True
            # 未知状态和身份不符不能靠“继续”放行，也不能当成未登录去自动登录。
            if allow_auto and self._config["auth_policy"] == "reuse_or_auto" and auth["state"] == "unauthenticated":
                return False
            guard = getattr(self._active_runner, "_protect_auth_pause_pages", None)
            # 只与当前场站任务合作；范围包含实际等待与认证重查，取消/异常也会收尾。
            with (guard(self) if callable(guard) and getattr(self, "_station_org_name", "")
                  else contextlib.nullcontext()):
                self.emit({"event": "error_pause", "error": auth["reason"], "message": auth["reason"] + "；请在浏览器完成登录后重新检查"})
                if not await self.wait_continue():
                    raise RuntimeError("用户取消登录检查")
                # 仅场站任务的通用绑定页检查允许人工换页；显式页面/存储参数保持原契约。
                if (page is None and require_storage_keys is None
                        and getattr(self, "_station_org_name", "")):
                    recover = getattr(self._active_runner, "_recover_station_auth_page", None)
                    if callable(recover):
                        recovered = await recover()
                        if recovered is True:
                            # 最终全候选证明已在保护范围内完成；不能在范围外再 await
                            # 单页检查，让歧义页/新增人工页落入旧绑定与清理流程。
                            return True
                        if recovered is False:
                            auth = {"state": "unknown", "reason": "无法确认唯一且稳定的场站业务页"}
                            continue
                # 显式页面/存储参数及原登录流程仍检查原页，且保持暂停保护。
                auth = await self.check_auth(page, require_storage_keys=require_storage_keys)

    @contextlib.asynccontextmanager
    async def execution(
        self,
        name: str,
        on_event=None,
        *,
        hardware_lease=None,
        allow_error_page: bool = False,
    ):
        import uuid
        from spider_gd.infrastructure.hardware_lease import hardware_operation

        if self._execution_lock.locked():
            raise RuntimeError("浏览器正被其他任务占用（包括已暂停任务）")
        with hardware_operation(hardware_lease):
            await self.ensure_connected()
            async with self._lifecycle_lock:
                if self._execution_lock.locked():
                    raise RuntimeError("浏览器正被其他任务占用")
                if not self.is_running:
                    raise RuntimeError("浏览器连接已断开，请重新连接")
                await self._execution_lock.acquire()
            self._cancel_requested = False
            self._manual_pause_requested = False
            self._manual_pause_reason = ""
            self._resume_event.clear()
            self._run = {
                "id": uuid.uuid4().hex,
                "name": name,
                "state": "running",
                "reason": "",
                "step": 0,
                "pause_version": 0,
                "pause_requested": False,
                "station": "",
                "indicator": "",
                "step_label": "",
                "ruishu_fuse": None,
            }
            self._event_sink = on_event
            try:
                self._save()
                await self.list_pages()
                # 必须已经选择；若将先连 WiFi（allow_error_page=True），允许从 chrome-error 起步后续重载。
                if not allow_error_page:
                    _bound = self.page
                    del _bound
                elif not self._pages:
                    self._bind_failed_page_if_alone()
                    if not self._pages:
                        _bound = self.page
                        del _bound
                self.emit({"event": "run_started", "run_id": self._run["id"]})
                self._warn_stale_tabs()
                yield self.emit
                if self._run["state"] == "running":
                    self._run["state"] = "succeeded"
            except asyncio.CancelledError:
                self._run.update(state="cancelled", reason="执行连接已中止")
                raise
            except Exception as exc:
                self._run.update(state="failed", reason=str(exc))
                raise
            finally:
                if self._cancel_requested:
                    self._run.update(state="cancelled", reason="用户取消")
                self._detach_passive_observers()
                self._active_runner = None
                self._event_sink = None
                try:
                    self._save()
                finally:
                    self._execution_lock.release()

    def _warn_stale_tabs(self) -> None:
        """执行前提示同域多标签页：旧文档的请求签名可能已失效。

        现场证据：pm.gd.csg.cn 的请求签名与文档实例绑定，同一浏览器里多个业务
        标签页会共用一套防护 cookie/密钥；旧文档的请求容易被网关直接 400。
        这里只提示，不擅自关闭用户页面。
        """
        try:
            from urllib.parse import urlsplit

            target = urlsplit(self._config["target_origin"]).netloc
            bound = self.page
            # 只看绑定页所在 Context。另一个 Context 的同域页面不是这份共享会话的冲突页。
            others = [
                page for page in bound.context.pages
                if page is not bound and not page.is_closed()
                and urlsplit(page.url).netloc == target
            ]
            if not others:
                return
            urls = [page.url[:120] for page in others[:5]]
            self.emit({
                "event": "stale_tabs_warning",
                "count": len(others),
                "pages": urls,
                "message": (
                    f"检测到 {len(others)} 个另外的业务标签页，旧文档的请求签名可能已失效；"
                    "建议执行前只保留当前绑定页"
                ),
            })
            logger.warning("  检测到 {} 个另外的业务站点标签页：{}（旧文档签名可能失效）",
                           len(others), "；".join(urls))
        except Exception as exc:
            logger.debug("  多标签检查失败: {}", exc)

    def emit(self, event: dict[str, Any]) -> None:
        if self._run:
            kind = event.get("event")
            if kind in ("error_pause", "waiting_input"):
                already_paused = self._run["state"] == "paused"
                if not already_paused:
                    self._resume_event.clear()
                    self._run["pause_version"] += 1
                incoming_reason = str(event.get("error") or event.get("message") or "").strip()
                existing_reason = str(self._run.get("reason") or "").strip()
                generic_pause = incoming_reason in ("", "等待人工操作", "已暂停整个任务，等待人工处理")
                # 紧随 error_pause 之后的 waiting_input 不得用笼统文案覆盖已经记录的具体故障原因
                if kind == "waiting_input" and already_paused and existing_reason and generic_pause:
                    final_reason = existing_reason
                else:
                    final_reason = incoming_reason or existing_reason or "等待人工操作"
                self._run.update(
                    state="paused",
                    pause_requested=False,
                    reason=final_reason,
                )
            elif kind == "ruishu_fuse_tripped":
                self._run.update(
                    state="failed",
                    pause_requested=False,
                    reason=event.get("message") or event.get("reason") or "触发瑞数反爬 HTTP 400 熔断",
                    ruishu_fuse={
                        "reason": event.get("reason") or "",
                        "diag_path": event.get("diag_path") or "",
                        "diag_filename": event.get("diag_filename") or "",
                        "station": event.get("station") or self._run.get("station") or "",
                        "indicator": event.get("indicator") or self._run.get("indicator") or "",
                    },
                )
            elif kind in ("step_error", "workflow_error", "task_error", "aborted"):
                self._run.update(
                    state="failed",
                    pause_requested=False,
                    reason=event.get("error") or event.get("message") or "执行失败",
                )
            elif kind == "station_start":
                st = str(event.get("name") or "").strip()
                if st:
                    self._run["station"] = st
                self._run["step_label"] = f"切换场站：{st}" if st else "切换场站"
                if self._run.get("state") == "failed" and not self._run.get("ruishu_fuse"):
                    self._run.update(state="running", reason="")
            elif kind == "station_wifi":
                st = str(event.get("name") or "").strip()
                if st:
                    self._run["station"] = st
                msg = str(event.get("message") or "").strip()
                if msg:
                    self._run["step_label"] = msg[:80]
                if self._run.get("state") == "failed" and not self._run.get("ruishu_fuse"):
                    self._run.update(state="running", reason="")
            elif kind == "indicator_status":
                ind = str(event.get("indicator") or "").strip()
                if ind:
                    self._run["indicator"] = ind
                msg = str(event.get("message") or "").strip()
                if msg:
                    self._run["step_label"] = msg[:80]
                if self._run.get("state") == "failed" and not self._run.get("ruishu_fuse"):
                    self._run.update(state="running", reason="")
            elif kind == "task_step":
                phase = str(event.get("phase") or "")
                nm = str(event.get("name") or "").strip()
                if phase == "indicator" and nm:
                    self._run["indicator"] = nm
                elif phase == "login":
                    self._run["step_label"] = "场站登录认证"
                status = str(event.get("status") or "").lower()
                if (
                    status not in ("failed", "error", "aborted")
                    and self._run.get("state") == "failed"
                    and not self._run.get("ruishu_fuse")
                ):
                    self._run.update(state="running", reason="")
            elif kind == "step_start":
                self._run["step"] = event.get("step", 0)
                lbl = str(event.get("summary") or event.get("action") or "").strip()
                if lbl:
                    self._run["step_label"] = lbl[:80]
                if self._run.get("state") == "failed" and not self._run.get("ruishu_fuse"):
                    self._run.update(state="running", reason="")
            elif kind == "task_done" and event.get("ok") is False and not self._run.get("ruishu_fuse"):
                self._run.update(
                    state="failed",
                    pause_requested=False,
                    reason=event.get("error") or event.get("message") or self._run.get("reason") or "任务执行未全部成功",
                )
            event = {**event, "run_id": self._run["id"], "pause_version": self._run["pause_version"]}
            self._save()
        sink = getattr(self, "_event_sink", None)
        if sink:
            sink(event)

    def request_pause(self, run_id: str, reason: str = "") -> None:
        """用户点击「暂停」后，在下一个安全步骤边界进入暂停等待人工接管。"""
        if not self._execution_lock.locked() or not self._run or self._run["id"] != run_id:
            raise ValueError("运行实例已结束或发生变化")
        if self._run["state"] == "paused":
            return
        self._manual_pause_requested = True
        self._manual_pause_reason = (reason or "用户手动暂停，等待人工接管").strip()
        self._run["pause_requested"] = True
        self._save()
        self.emit({"event": "pause_requested", "message": self._manual_pause_reason})

    async def wait_if_pause_requested(self) -> bool:
        """若用户请求了手动暂停，在此安全点挂起并等待继续或取消。返回 False 表示已取消。"""
        if getattr(self, "_cancel_requested", False):
            return False
        if not getattr(self, "_manual_pause_requested", False):
            return True
        reason = getattr(self, "_manual_pause_reason", "") or "用户手动暂停，等待人工接管"
        self._manual_pause_requested = False
        self._manual_pause_reason = ""
        self.emit({"event": "waiting_input", "message": reason, "kind": "manual_pause"})
        return await self.wait_continue()

    async def wait_continue(self) -> bool:
        if self._cancel_requested:
            return False
        if self._run and self._run["state"] != "paused":
            self.emit({"event": "waiting_input", "message": "请完成手动操作后继续"})
        try:
            await asyncio.wait_for(self._resume_event.wait(), timeout=1800)
        except TimeoutError as exc:
            raise RuntimeError("等待人工处理超过 30 分钟，请检查现场后重新执行") from exc
        self._resume_event.clear()
        if self._cancel_requested:
            return False
        if self._run:
            self._run.update(state="running", reason="")
        self.emit({"event": "resumed"})
        return True

    def resume(self, run_id: str, pause_version: int) -> None:
        if not self._execution_lock.locked() or not self._run or self._run["id"] != run_id:
            raise ValueError("运行实例已结束或发生变化")
        if self._run["state"] != "paused" or self._run["pause_version"] != pause_version:
            raise ValueError("暂停状态已变化，请刷新后再操作")
        self._resume_event.set()

    def skip_station(self, run_id: str, pause_version: int) -> None:
        """继续等待，但告诉任务跳过当前场站。"""
        if not self._execution_lock.locked() or not self._run or self._run["id"] != run_id:
            raise ValueError("运行实例已结束或发生变化")
        if self._run["state"] != "paused" or self._run["pause_version"] != pause_version:
            raise ValueError("暂停状态已变化，请刷新后再操作")
        self._station_skip = True
        self._resume_event.set()

    def consume_station_skip(self) -> bool:
        """取出并清掉「跳过当前场站」标记。"""
        value = bool(getattr(self, "_station_skip", False))
        self._station_skip = False
        return value

    def cancel(self, run_id: str) -> None:
        if not self._execution_lock.locked() or not self._run or self._run["id"] != run_id:
            raise ValueError("运行实例已结束或发生变化")
        self._cancel_requested = True
        self._manual_pause_requested = False
        self._manual_pause_reason = ""
        self._run["pause_requested"] = False
        self._save()
        if self._active_runner is not None:
            self._active_runner._stopped = True
        self._resume_event.set()


# 模块级单例，供 API 端点共享
_shared_browser: SharedBrowser | None = None


def get_shared_browser() -> SharedBrowser:
    """获取或创建共享浏览器单例。"""
    global _shared_browser
    if _shared_browser is None:
        import os
        _shared_browser = SharedBrowser(Path(os.environ.get("SPIDER_BROWSER_CONFIG", str(default_profile_dir().parents[1] / "browser-session.json"))))
    return _shared_browser
