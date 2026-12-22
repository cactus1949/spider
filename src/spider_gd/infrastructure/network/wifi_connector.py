"""Connect the host to a configured WiFi network before network preflight."""

from __future__ import annotations

import ctypes
import hashlib
import html
import platform
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

from spider_gd.infrastructure.proc import decode_console_bytes, ensure_text

#: 发出连接请求后，等无线网卡完成切换再读当前 SSID。
WIFI_SWITCH_CHECK_DELAY_SEC = 3.0
#: Windows 主动触发 WlanScan 的最小冷却间隔（秒），避免连续轮询过度刷扫无线网卡。
_WINDOWS_WLAN_SCAN_COOLDOWN_SEC = 5.0
#: 触发 WlanScan 后等待驱动回填 BSS 扫描缓存的时长（秒）。
_WINDOWS_WLAN_SCAN_SETTLE_SEC = 2.2
_last_windows_wlan_scan_ts: float = 0.0


def _trigger_windows_wlan_scan(force: bool = False) -> bool:
    """调用 Windows 原生 wlanapi.dll WlanScan 触发一次无干扰主动射频扫描。

    Windows 无线网卡在已连某个热点时，``netsh wlan show networks`` 默认只读过期缓存
    （往往只返回当前已连的 1 个 SSID），导致切站扫描看不到附近其他热点。
    主动调用 ``WlanScan`` 不会断开当前连接，约 2s 后 ``netsh`` 即可列出全部附近热点。
    """
    global _last_windows_wlan_scan_ts
    if sys.platform != "win32":
        return False
    now = time.monotonic()
    if not force and now - _last_windows_wlan_scan_ts < _WINDOWS_WLAN_SCAN_COOLDOWN_SEC:
        return False
    try:
        wlanapi = ctypes.WinDLL("wlanapi.dll")

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", ctypes.c_uint32),
                ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_uint8 * 8),
            ]

        class _WLAN_INTERFACE_INFO(ctypes.Structure):
            _fields_ = [
                ("InterfaceGuid", _GUID),
                ("strInterfaceDescription", ctypes.c_wchar * 256),
                ("isState", ctypes.c_uint32),
            ]

        wlanapi.WlanOpenHandle.argtypes = [
            ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_void_p),
        ]
        wlanapi.WlanOpenHandle.restype = ctypes.c_uint32
        wlanapi.WlanEnumInterfaces.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
        ]
        wlanapi.WlanEnumInterfaces.restype = ctypes.c_uint32
        wlanapi.WlanScan.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ]
        wlanapi.WlanScan.restype = ctypes.c_uint32
        wlanapi.WlanFreeMemory.argtypes = [ctypes.c_void_p]
        wlanapi.WlanFreeMemory.restype = None
        wlanapi.WlanCloseHandle.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        wlanapi.WlanCloseHandle.restype = ctypes.c_uint32

        negotiated = ctypes.c_uint32(0)
        handle = ctypes.c_void_p(0)
        if wlanapi.WlanOpenHandle(2, None, ctypes.byref(negotiated), ctypes.byref(handle)) != 0:
            return False
        list_ptr = ctypes.c_void_p(0)
        triggered = False
        try:
            if wlanapi.WlanEnumInterfaces(handle, None, ctypes.byref(list_ptr)) == 0 and list_ptr.value:
                count = ctypes.c_uint32.from_address(list_ptr.value).value
                item_size = ctypes.sizeof(_WLAN_INTERFACE_INFO)
                base_addr = list_ptr.value + 8
                for i in range(min(count, 16)):
                    info = _WLAN_INTERFACE_INFO.from_address(base_addr + i * item_size)
                    if wlanapi.WlanScan(handle, ctypes.byref(info.InterfaceGuid), None, None, None) == 0:
                        triggered = True
        finally:
            if list_ptr.value:
                wlanapi.WlanFreeMemory(list_ptr)
            wlanapi.WlanCloseHandle(handle, None)
        if triggered:
            _last_windows_wlan_scan_ts = time.monotonic()
        return triggered
    except Exception:
        return False


class CommandRunner(Protocol):
    def __call__(self, cmd: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        """Run an OS command."""


@dataclass
class WifiConnectOptions:
    ssid: str
    password: str = ""
    interface_name: str = ""
    timeout_sec: int = 30


@dataclass
class WifiConnectResult:
    ok: bool
    target_ssid: str
    current_ssid: str = ""
    interface_name: str = ""
    platform: str = ""
    changed: bool = False
    message: str = ""
    details: list[str] = field(default_factory=list)
    error: str = ""


@dataclass
class WifiNetwork:
    ssid: str
    signal: str = ""
    security: str = ""
    current: bool = False


def _is_cjk_char(char: str) -> bool:
    """CJK 汉字 / 假名 / 全角 / emoji，即 >= U+2E80 的非 ASCII 字符。

    GBK 字节被误当 UTF-8 时会解出 Latin-1、希伯来文、西里尔等 U+0080–U+2E7F
    区间的字符，所以“非 ASCII 且 >= U+2E80”就是“这段字节确实是 UTF-8”的依据。
    """
    return ord(char) >= 0x2E80


def _is_cjk_text(text: str) -> bool:
    return all(char.isascii() or _is_cjk_char(char) for char in text)


def _has_control_char(text: str) -> bool:
    return any(ord(char) < 0x20 or ord(char) == 0x7F for char in text)


def _decode_ssid_bytes(data: bytes) -> str:
    """SSID 值：合法 UTF-8 且非 ASCII 字符都是 CJK 等字符时按 UTF-8，否则按控制台代码页。

    GBK 字节偶尔也是合法 UTF-8（“状态”→ ``״̬``），但解出来不是 CJK，靠这一点区分。
    """
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return decode_console_bytes(data)
    if _is_cjk_text(text):
        return text
    return decode_console_bytes(data)


#: netsh 对含非 ASCII 字节的 SSID 输出连续十六进制，例如
#: “iPhone什么” → ``6950686F6E65E4BB80E4B988``。
_HEX_SSID_RE = re.compile(r"\A(?:[0-9A-Fa-f]{2})+\Z")
#: 少于 4 字节的十六进制串更可能是 SSID 本身（例如 ``beef``），不还原。
_HEX_SSID_MIN_CHARS = 8


def _try_decode(raw: bytes, encoding: str) -> str:
    try:
        text = raw.decode(encoding)
    except UnicodeDecodeError:
        return ""
    return "" if _has_control_char(text) else text


_SAFE_ASCII_PROFILE_RE = re.compile(r"\A[A-Za-z0-9._ -]{1,32}\Z")


def windows_wlan_profile_name(ssid: str) -> str:
    """为 SSID 生成 Windows WLAN 配置名（与真实 SSID 对应、避免难懂的哈希名）。

    - 纯英文/数字等安全 ASCII SSID（如 ``mFi_2BB870``、``free``）直接使用原名，
      Windows「已知网络」中显示原 WiFi 名，不会多出陌生别名；
    - 含中文或特殊字符的 SSID（如 ``iPhone什么``）因 ``netsh`` 命令行编码限制，
      使用带可读前缀的纯 ASCII 别名 ``gdpower-<英文前缀>-<6位摘要>``。

    Args:
        ssid: 已还原的 WiFi 名称。

    Returns:
        str: 安全且稳定的 Windows WLAN 配置名。

    Examples:
        >>> windows_wlan_profile_name("mFi_2BB870")
        'mFi_2BB870'
        >>> windows_wlan_profile_name("iPhone什么").startswith("gdpower-iPhone-")
        True
        >>> windows_wlan_profile_name("WiFi甲") != windows_wlan_profile_name("WiFi乙")
        True
    """
    clean = (ssid or "").strip()
    if clean and _SAFE_ASCII_PROFILE_RE.match(clean):
        return clean
    digest = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:6]
    ascii_part = re.sub(r"[^A-Za-z0-9_-]+", "", clean)[:12].strip("-_")
    if ascii_part:
        return f"gdpower-{ascii_part}-{digest}"
    return f"gdpower-wifi-{digest}"


def ssid_utf8_hex(ssid: str) -> str:
    """把 SSID 编成 Windows 配置文件里的十六进制。

    中文热点广播的是 UTF-8 字节。配置里的 ``hex`` 才是连接时真正使用的 SSID。

    Args:
        ssid: WiFi 名称。

    Returns:
        str: 大写十六进制。

    Examples:
        >>> ssid_utf8_hex("iPhone什么")
        '6950686F6E65E4BB80E4B988'
    """
    return ssid.encode("utf-8").hex().upper()


def decode_ssid_name(value: str) -> str:
    """把 netsh 输出的 SSID 文本还原成真实名称。

    Windows 的 ``netsh wlan show interfaces`` / ``show networks`` 只对**纯 ASCII**
    的 SSID 输出文本；一旦 SSID 里有中文（或任何 >=0x80 的字节），它就把 802.11
    里的原始字节打成连续十六进制，例如 ``6950686F6E65E4BB80E4B988`` 其实是
    ``iPhone什么``。手机热点和路由器广播的中文 SSID 基本都是 UTF-8，因此先按
    UTF-8 还原，再退回 GBK（老路由器的中文名可能是 GBK 字节）。

    纯 ASCII 的 SSID（``adsx2`` / ``GuestNetwork``）原样返回；不像 SSID 字节、
    或还原不出可读文字的值也原样返回，避免把“名字就是个十六进制串”的网络改坏。
    """
    text = (value or "").strip()
    if len(text) < _HEX_SSID_MIN_CHARS or len(text) % 2 or not _HEX_SSID_RE.match(text):
        return text
    raw = bytes.fromhex(text)
    utf8_text = _try_decode(raw, "utf-8")
    if utf8_text and not utf8_text.isascii() and _is_cjk_text(utf8_text):
        return utf8_text
    gbk_text = _try_decode(raw, "gbk")
    if gbk_text and not gbk_text.isascii() and _is_cjk_text(gbk_text):
        return gbk_text
    if utf8_text and not utf8_text.isascii():
        return utf8_text
    return text


def _decode_netsh_output(data: str | bytes | None) -> str:
    """netsh 输出按行解码：表头走控制台代码页，SSID 值单独判断编码。

    SSID 在 802.11 里是原始字节。纯 ASCII 的 SSID netsh 原样写出，中文 SSID 则
    被打成十六进制（见 :func:`decode_ssid_name`）；旧版输出也可能直接是原始字节，
    跟着整段按 cp936 解码会变成“鍗楃綉鍏变韩…”这类乱码，所以单独判定。
    """
    if not isinstance(data, bytes):
        return ensure_text(data)
    lines: list[str] = []
    for raw_line in data.split(b"\n"):
        key, sep, value = raw_line.partition(b":")
        if sep and key.strip().upper().startswith(b"SSID"):
            lines.append(decode_console_bytes(key + sep) + _decode_ssid_bytes(value))
        else:
            lines.append(decode_console_bytes(raw_line))
    return "\n".join(lines)


def detect_platform(system_name: str | None = None) -> str:
    name = (system_name or platform.system()).lower()
    if name in {"windows", "win32"}:
        return "windows"
    if name in {"darwin", "macos"}:
        return "macos"
    if name == "linux":
        return "linux"
    return "unsupported"


def wait_for_interface_ip_ready(
    interface_name: str,
    *,
    timeout_sec: float = 8.0,
    poll_interval_sec: float = 0.8,
    runner: CommandRunner | None = None,
    sleeper: Callable[[float], None] | None = None,
) -> tuple[bool, str]:
    """切换 WiFi 后等待 DHCP 分配有效 IPv4 与网关，防止立刻写路由时拿不到网关（支持 Windows 与 macOS）。"""
    iface = (interface_name or "").strip()
    plat = detect_platform()
    if plat not in {"windows", "macos"} and runner is None:
        return True, ""
    if not iface:
        return True, ""
    exec_fn = runner or subprocess.run
    sleep_fn = sleeper or time.sleep
    deadline = time.monotonic() + max(0.5, timeout_sec)

    if plat == "macos" and runner is None:
        last_ip = ""
        while True:
            try:
                ip_res = exec_fn(["ipconfig", "getifaddr", iface], capture_output=True, timeout=5)
                ip_clean = ensure_text(ip_res.stdout).strip().split()[0] if ensure_text(ip_res.stdout).strip() else ""
                last_ip = ip_clean
                if ip_clean and not ip_clean.startswith("169.254.") and ip_clean != "0.0.0.0":
                    gw_clean = ""
                    try:
                        gw_res = exec_fn(["ipconfig", "getoption", iface, "router"], capture_output=True, timeout=5)
                        gw_clean = ensure_text(gw_res.stdout).strip().split()[0] if ensure_text(gw_res.stdout).strip() else ""
                    except Exception:
                        gw_clean = ""
                    return True, f"IP={ip_clean}" + (f" 网关={gw_clean}" if gw_clean else "")
            except Exception:
                pass
            if time.monotonic() >= deadline:
                break
            sleep_fn(poll_interval_sec)
        return False, f"网卡 {iface} 切换后未在 {timeout_sec:.0f}s 内获得有效 DHCP IP（当前 {last_ip or '无'}）"

    cmd = [
        "powershell",
        "-NoProfile",
        "-Command",
        f'$cfg = Get-NetIPConfiguration -InterfaceAlias "{iface}" -ErrorAction SilentlyContinue; '
        'if ($cfg) { "$($cfg.IPv4Address.IPAddress)|$($cfg.IPv4DefaultGateway.NextHop)" }',
    ]
    last_ip = ""
    while True:
        try:
            res = exec_fn(cmd, capture_output=True, timeout=5)
            text = ensure_text(res.stdout).strip()
            ip_part, _, gw_part = text.partition("|")
            ip_clean = ip_part.strip().split()[0] if ip_part.strip() else ""
            gw_clean = gw_part.strip().split()[0] if gw_part.strip() else ""
            last_ip = ip_clean
            if ip_clean and not ip_clean.startswith("169.254.") and ip_clean != "0.0.0.0":
                return True, f"IP={ip_clean}" + (f" 网关={gw_clean}" if gw_clean else "")
        except Exception:
            pass
        if time.monotonic() >= deadline:
            break
        sleep_fn(poll_interval_sec)
    return False, f"网卡 {iface} 切换后未在 {timeout_sec:.0f}s 内获得有效 DHCP IP（当前 {last_ip or '无'}）"


class WifiConnector:
    """Best-effort WiFi connector for Windows/macOS/Linux."""

    def __init__(
        self,
        *,
        platform_name: str | None = None,
        runner: CommandRunner | None = None,
        sleeper: Callable[[float], None] | None = None,
        poll_interval_sec: float = 1.0,
    ) -> None:
        self.platform = detect_platform(platform_name)
        self.runner = runner or subprocess.run
        self.sleeper = sleeper or time.sleep
        self.poll_interval_sec = max(0.1, poll_interval_sec)

    def prepare(self, options: WifiConnectOptions) -> WifiConnectResult:
        raw_target = options.ssid.strip()
        # 设置页里选到的 SSID 可能已经是 netsh 的十六进制形态，连接/比较都用还原后的名字。
        target_ssid = decode_ssid_name(raw_target)
        interface_name = options.interface_name.strip()
        result = WifiConnectResult(
            ok=False,
            target_ssid=target_ssid,
            interface_name=interface_name,
            platform=self.platform,
        )
        if raw_target and raw_target != target_ssid:
            result.details.append(f"目标 SSID 为十六进制串，已还原为: {target_ssid}")
        if not target_ssid:
            result.error = "未配置 WiFi SSID"
            result.message = result.error
            return result
        if self.platform == "unsupported":
            result.error = "当前平台不支持自动连接 WiFi"
            result.message = result.error
            return result

        current_ssid = self.current_ssid(interface_name)
        result.current_ssid = current_ssid
        if current_ssid == target_ssid:
            result.ok = True
            result.message = f"已连接目标 WiFi: {target_ssid}"
            result.details.append(result.message)
            return result

        try:
            details = self._connect(replace(options, ssid=target_ssid))
            result.details.extend(details)
        except Exception as exc:
            result.error = str(exc)
            result.message = f"连接 WiFi 失败: {exc}"
            return result

        result.changed = True
        result.details.append(f"等待 {int(WIFI_SWITCH_CHECK_DELAY_SEC)} 秒后核对当前 WiFi")
        self.sleeper(WIFI_SWITCH_CHECK_DELAY_SEC)
        result.current_ssid = self.current_ssid(interface_name)
        if result.current_ssid != target_ssid:
            extra_budget = max(0.0, float(options.timeout_sec or 0) - WIFI_SWITCH_CHECK_DELAY_SEC)
            if extra_budget > 0:
                waited = 0.0
                while waited < extra_budget:
                    step = min(self.poll_interval_sec, extra_budget - waited)
                    self.sleeper(step)
                    waited += step
                    result.current_ssid = self.current_ssid(interface_name)
                    if result.current_ssid == target_ssid:
                        break
        if result.current_ssid == target_ssid:
            result.ok = True
            result.message = f"已切换到目标 WiFi: {target_ssid}"
            result.details.append(result.message)
        elif self.platform == "macos" and not result.current_ssid and self._macos_wifi_link_active(interface_name):
            # macOS 14+/15+/26 在未授予定位服务权限时会把 SSID 回读脱敏为 <redacted>，
            # 若 networksetup 连接命令成功且无线网卡已建立链路/拿到 DHCP 地址，视为切换成功并如实提示。
            result.ok = True
            result.current_ssid = target_ssid
            result.message = f"已切换到目标 WiFi: {target_ssid}（macOS 隐私限制隐藏了 SSID 回读，链路已就绪）"
            result.details.append(result.message)
        else:
            actual = result.current_ssid or "<未连接>"
            result.error = f"WiFi 未切换到 {target_ssid}，当前为 {actual}"
            result.message = result.error
        return result

    def current_ssid(self, interface_name: str = "") -> str:
        if self.platform == "windows":
            return self._current_ssid_windows(interface_name)
        if self.platform == "macos":
            return self._current_ssid_macos(interface_name)
        if self.platform == "linux":
            return self._current_ssid_linux(interface_name)
        return ""

    def scan_networks(
        self, interface_name: str = "", *, active_scan: bool = True, force_scan: bool = False,
    ) -> tuple[list[WifiNetwork], str]:
        """单次扫描可用 WiFi 并返回 ``(networks, current_ssid)``，避免重复触发系统扫描命令。"""
        if self.platform == "unsupported":
            return [], ""
        if self.platform == "macos":
            return self._scan_macos_networks(interface_name)
        if self.platform == "windows":
            networks = self._list_windows_networks(
                interface_name, active_scan=active_scan, force_scan=force_scan,
            )
        elif self.platform == "linux":
            networks = self._list_linux_networks(interface_name)
        else:
            networks = []
        try:
            current = self.current_ssid(interface_name)
        except Exception:
            current = ""
        for item in networks:
            item.current = bool(current and item.ssid == current)
        return networks, current

    def list_networks(
        self, interface_name: str = "", *, active_scan: bool = True, force_scan: bool = False,
    ) -> list[WifiNetwork]:
        networks, _ = self.scan_networks(
            interface_name, active_scan=active_scan, force_scan=force_scan,
        )
        return networks

    def _connect(self, options: WifiConnectOptions) -> list[str]:
        if self.platform == "windows":
            return self._connect_windows(options)
        if self.platform == "macos":
            return self._connect_macos(options)
        if self.platform == "linux":
            return self._connect_linux(options)
        raise RuntimeError("当前平台不支持自动连接 WiFi")

    def _run(
        self,
        cmd: Sequence[str],
        *,
        timeout: int = 20,
        decode: Callable[[str | bytes | None], str] = ensure_text,
    ) -> subprocess.CompletedProcess[str]:
        # 二进制捕获后自行解码：后端以 PYTHONUTF8=1 运行时，text=True 会用 UTF-8
        # 解码 netsh 的 cp936 输出，失败后 stdout 变 None（表现为“命令未返回输出”）。
        result = self.runner(cmd, capture_output=True, timeout=timeout)
        result.stdout = decode(result.stdout)
        result.stderr = ensure_text(result.stderr)
        return result

    def _current_ssid_windows(self, interface_name: str = "") -> str:
        result = self._run(
            ["netsh", "wlan", "show", "interfaces"], timeout=8, decode=_decode_netsh_output
        )
        if result.returncode != 0:
            error = result.stderr.strip() or result.stdout.strip() or "命令未返回输出"
            raise RuntimeError(f"netsh 读取当前 WiFi 失败: {error}")
        if not result.stdout.strip():
            raise RuntimeError("netsh 读取当前 WiFi 失败: 命令未返回输出")
        current_name = ""
        wanted = interface_name.strip()
        for line in result.stdout.splitlines():
            if ":" not in line:
                continue
            key, value = [part.strip() for part in line.split(":", 1)]
            key_l = key.lower()
            if key_l in {"name", "名称"}:
                current_name = value
            elif key_l == "ssid" and (not wanted or current_name == wanted):
                return decode_ssid_name(value)
        return ""

    @staticmethod
    def _is_macos_redacted(value: str) -> bool:
        norm = (value or "").strip().lower()
        return not norm or norm in {"<redacted>", "redacted", "(null)", "none"}

    @staticmethod
    def _macos_cmd(name: str) -> str:
        """优先返回 PATH 中的命令名，若打包环境 PATH 精简则回退 /usr/sbin 绝对路径。"""
        import shutil

        if shutil.which(name):
            return name
        abs_path = Path("/usr/sbin") / name
        if abs_path.exists():
            return str(abs_path)
        return name

    def _probe_macos_current_fast(self, device: str) -> tuple[str, bool]:
        """快速读取当前 SSID 与隐私脱敏状态（< 0.1s，不调用慢速 system_profiler）。"""
        if not device:
            return "", False
        redacted = False
        # 1) 传统 networksetup -getairportnetwork（旧版 macOS 或已授权时直接返回真实 SSID）
        try:
            result = self._run([self._macos_cmd("networksetup"), "-getairportnetwork", device], timeout=6)
            text = result.stdout.strip()
            if result.returncode == 0 and ":" in text and "not associated" not in text.lower():
                cand = text.split(":", 1)[1].strip()
                if not self._is_macos_redacted(cand):
                    return cand, False
                redacted = True
        except Exception:
            pass
        # 2) macOS 14+/15+/26：ipconfig getsummary <device>
        try:
            summary = self._run([self._macos_cmd("ipconfig"), "getsummary", device], timeout=5)
            if summary.returncode == 0 and summary.stdout:
                for line in summary.stdout.splitlines():
                    key, sep, val = line.partition(":")
                    if sep and key.strip() == "SSID":
                        cand = val.strip()
                        if not self._is_macos_redacted(cand):
                            return cand, False
                        redacted = True
        except Exception:
            pass
        return "", redacted

    def _current_ssid_macos(self, interface_name: str = "") -> str:
        device = interface_name.strip() or self._default_macos_wifi_device()
        if not device:
            return ""
        ssid, redacted = self._probe_macos_current_fast(device)
        if ssid:
            return ssid
        # 若 ipconfig 已确认系统正在隐私脱敏（<redacted>），system_profiler 同样脱敏，跳过 4.5s 无效等待
        if redacted:
            return ""
        # 3) 兜底尝试 system_profiler SPAirPortDataType 解析 Current Network Information
        try:
            sp = self._run([self._macos_cmd("system_profiler"), "SPAirPortDataType"], timeout=10)
            if sp.returncode == 0 and sp.stdout:
                cur_ssid, _ = self._parse_macos_system_profiler(sp.stdout)
                if cur_ssid:
                    return cur_ssid
        except Exception:
            pass
        return ""

    def _macos_wifi_link_active(self, interface_name: str = "") -> bool:
        return bool(self.macos_wifi_status(interface_name).get("connected"))

    def macos_wifi_status(self, interface_name: str = "") -> dict[str, Any]:
        """返回 macOS 无线网卡的真实连接状态、IP 与隐私脱敏标记（即使 SSID 被系统隐藏也能确认是否已连网）。"""
        if self.platform != "macos":
            return {"connected": False, "interface": "", "ip": "", "privacy_redacted": False}
        device = interface_name.strip() or self._default_macos_wifi_device()
        if not device:
            return {"connected": False, "interface": "", "ip": "", "privacy_redacted": False}
        ip_val = ""
        connected = False
        redacted = False
        try:
            ip_res = self._run(["ipconfig", "getifaddr", device], timeout=5)
            cand = ip_res.stdout.strip().split()[0] if ip_res.stdout.strip() else ""
            if cand and not cand.startswith("169.254.") and cand != "0.0.0.0":
                ip_val = cand
                connected = True
        except Exception:
            pass
        try:
            summary = self._run(["ipconfig", "getsummary", device], timeout=5)
            for line in summary.stdout.splitlines():
                key, sep, val = line.partition(":")
                if not sep:
                    continue
                k = key.strip()
                v = val.strip()
                if k == "LinkStatusActive" and v.upper() == "TRUE":
                    connected = True
                elif k == "SSID" and self._is_macos_redacted(v):
                    redacted = True
        except Exception:
            pass
        return {
            "connected": connected,
            "interface": device,
            "ip": ip_val,
            "privacy_redacted": connected and redacted,
        }

    def _current_ssid_linux(self, interface_name: str = "") -> str:
        cmd = ["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"]
        if interface_name.strip():
            cmd.extend(["ifname", interface_name.strip()])
        result = self._run(cmd, timeout=8)
        for line in result.stdout.splitlines():
            active, _, ssid = line.partition(":")
            if active == "yes":
                return ssid.strip()
        return ""

    def _connect_windows(self, options: WifiConnectOptions) -> list[str]:
        ssid = options.ssid.strip()
        interface_name = options.interface_name.strip()
        profile_name = windows_wlan_profile_name(ssid)
        details: list[str] = []
        if options.password:
            self._install_windows_profile(
                ssid, options.password, interface_name, profile_name, details,
            )
        cmd = ["netsh", "wlan", "connect", f"name={profile_name}"]
        if interface_name:
            cmd.append(f"interface={interface_name}")
        result = self._run(cmd, timeout=15)
        if result.returncode != 0 and not options.password and ssid != profile_name:
            # 未填密码时，用户可能已在 Windows 系统里保存过该 WiFi（配置名通常就是 SSID）
            fallback_cmd = ["netsh", "wlan", "connect", f"name={ssid}"]
            if interface_name:
                fallback_cmd.append(f"interface={interface_name}")
            fallback_res = self._run(fallback_cmd, timeout=15)
            if fallback_res.returncode == 0:
                details.append(f"复用 Windows 已保存配置连接 WiFi: {ssid}")
                return details
        if result.returncode != 0:
            output = result.stderr.strip() or result.stdout.strip()
            raise RuntimeError(f"netsh connect 失败: {output}")
        details.append(f"已请求 Windows 连接 WiFi: {ssid}")
        return details

    def _install_windows_profile(
        self,
        ssid: str,
        password: str,
        interface_name: str,
        profile_name: str,
        details: list[str],
    ) -> None:
        """写入当前用户的 WLAN 配置；普通同名配置先删掉再写。

        组策略下发、不能覆盖的配置会保留，随后仍按这个配置名去连接。

        Args:
            ssid: 已还原的 WiFi 名称。
            password: WiFi 密码。
            interface_name: 无线网卡名，可空。
            profile_name: ASCII 配置名。
            details: 追加给调用方的说明。

        Returns:
            None: 失败时抛出 RuntimeError。

        Raises:
            RuntimeError: netsh 无法写入配置。

        Examples:
            >>> callable(WifiConnector._install_windows_profile)
            True
        """
        profile_path = self._write_windows_profile(ssid, password, profile_name)
        try:
            result = self._add_windows_profile(profile_path, interface_name)
            output = result.stderr.strip() or result.stdout.strip()
            if result.returncode == 0:
                details.append("已写入 Windows WLAN 配置")
                return
            if self._is_windows_profile_locked(output):
                details.append("Windows 已存在同名 WLAN 配置，跳过写入并复用现有配置")
                return
            if self._is_windows_profile_exists_error(output):
                self._delete_windows_profile(profile_name, interface_name)
                replaced = self._add_windows_profile(profile_path, interface_name)
                replaced_output = replaced.stderr.strip() or replaced.stdout.strip()
                if replaced.returncode != 0:
                    raise RuntimeError(f"netsh add profile 失败: {replaced_output}")
                details.append("已替换 Windows WLAN 配置")
                return
            raise RuntimeError(f"netsh add profile 失败: {output}")
        finally:
            Path(profile_path).unlink(missing_ok=True)

    def _add_windows_profile(
        self, profile_path: str, interface_name: str,
    ) -> subprocess.CompletedProcess[str]:
        """调用 netsh 添加 WLAN 配置。

        Args:
            profile_path: 配置 XML 路径。
            interface_name: 无线网卡名，可空。

        Returns:
            subprocess.CompletedProcess[str]: netsh 的执行结果。

        Examples:
            >>> callable(WifiConnector._add_windows_profile)
            True
        """
        cmd = ["netsh", "wlan", "add", "profile", f"filename={profile_path}", "user=current"]
        if interface_name:
            cmd.append(f"interface={interface_name}")
        return self._run(cmd, timeout=15)

    def _delete_windows_profile(self, profile_name: str, interface_name: str) -> None:
        """删除当前用户里同名的旧 WLAN 配置。

        Args:
            profile_name: ASCII 配置名。
            interface_name: 无线网卡名，可空。

        Returns:
            None: 删除失败时忽略，交给随后的添加命令报错。

        Examples:
            >>> callable(WifiConnector._delete_windows_profile)
            True
        """
        cmd = ["netsh", "wlan", "delete", "profile", f"name={profile_name}"]
        if interface_name:
            cmd.append(f"interface={interface_name}")
        self._run(cmd, timeout=15)

    def _is_windows_profile_locked(self, text: str) -> bool:
        """组策略等不能覆盖的配置，不能删掉重写。

        Args:
            text: netsh 的输出。

        Returns:
            bool: 配置存在且禁止覆盖时为 True。

        Examples:
            >>> WifiConnector._is_windows_profile_locked(None, "组策略且无法覆盖")
            True
        """
        normalized = text.lower()
        return any(
            token in normalized
            for token in ("group policy", "cannot be overwritten", "cannot overwrite")
        ) or any(token in text for token in ("组策略", "无法覆盖"))

    def _is_windows_profile_exists_error(self, text: str) -> bool:
        normalized = text.lower()
        english_tokens = (
            "profile already exists",
            "already exists",
            "exists in group policy",
            "another user scope",
        )
        chinese_tokens = (
            "配置文件已存在",
            "具有此名称的配置文件已存在",
            "组策略",
            "其他用户范围",
            "无法覆盖",
        )
        return any(token in normalized for token in english_tokens) or any(
            token in text for token in chinese_tokens
        )

    def _connect_macos(self, options: WifiConnectOptions) -> list[str]:
        device = options.interface_name.strip() or self._default_macos_wifi_device()
        if not device:
            raise RuntimeError("未找到 macOS WiFi 设备")
        cmd = ["networksetup", "-setairportnetwork", device, options.ssid.strip()]
        if options.password:
            cmd.append(options.password)
        result = self._run(cmd, timeout=20)
        combined = f"{result.stderr}\n{result.stdout}".strip()
        lowered = combined.lower()
        if result.returncode != 0 or any(
            tok in lowered
            for tok in ("could not find network", "failed to join", "is not a wi-fi interface", "error:")
        ):
            raise RuntimeError(f"networksetup 连接失败: {combined or f'exit {result.returncode}'}")
        return [f"已请求 macOS ({device}) 连接 WiFi: {options.ssid.strip()}"]

    def _connect_linux(self, options: WifiConnectOptions) -> list[str]:
        cmd = ["nmcli", "device", "wifi", "connect", options.ssid.strip()]
        if options.password:
            cmd.extend(["password", options.password])
        if options.interface_name.strip():
            cmd.extend(["ifname", options.interface_name.strip()])
        result = self._run(cmd, timeout=20)
        if result.returncode != 0:
            raise RuntimeError(f"nmcli 连接失败: {result.stderr.strip() or result.stdout.strip()}")
        return [f"已请求 Linux 连接 WiFi: {options.ssid.strip()}"]

    def _parse_windows_networks(self, stdout: str) -> list[WifiNetwork]:
        networks: list[WifiNetwork] = []
        current: WifiNetwork | None = None

        def flush() -> None:
            if current and current.ssid and not any(item.ssid == current.ssid for item in networks):
                networks.append(current)

        for line in stdout.splitlines():
            text = line.strip()
            if not text or ":" not in text:
                continue
            key, value = [part.strip() for part in text.split(":", 1)]
            key_l = key.lower()
            if key_l.startswith("ssid ") or key.startswith("SSID "):
                flush()
                current = WifiNetwork(ssid=decode_ssid_name(value))
                continue
            if not current:
                continue
            if key_l in {"authentication", "身份验证"}:
                current.security = value
            elif key_l in {"signal", "信号"} and not current.signal:
                current.signal = value
        flush()
        return networks

    def _list_windows_networks(
        self, interface_name: str = "", *, active_scan: bool = True, force_scan: bool = False,
    ) -> list[WifiNetwork]:
        cmd = ["netsh", "wlan", "show", "networks", "mode=bssid"]
        if interface_name.strip():
            cmd.append(f"interface={interface_name.strip()}")
        is_real_windows = sys.platform == "win32" and self.runner is subprocess.run
        if (active_scan or force_scan) and is_real_windows:
            if _trigger_windows_wlan_scan(force=force_scan):
                self.sleeper(_WINDOWS_WLAN_SCAN_SETTLE_SEC)
        result = self._run(cmd, timeout=12, decode=_decode_netsh_output)
        if result.returncode != 0:
            raise RuntimeError(f"netsh 扫描 WiFi 失败: {result.stderr.strip() or result.stdout.strip()}")
        networks = self._parse_windows_networks(result.stdout)
        # Windows 无线网卡处于已连接状态时，netsh 默认只返回 1 条过期缓存（当前热点）；
        # 若结果 <= 1 条，自动补发一次非侵入式 WlanScan 刷新附近所有可用热点。
        if not active_scan and not force_scan and is_real_windows and len(networks) <= 1:
            if _trigger_windows_wlan_scan():
                self.sleeper(_WINDOWS_WLAN_SCAN_SETTLE_SEC)
                retry = self._run(cmd, timeout=12, decode=_decode_netsh_output)
                if retry.returncode == 0:
                    refreshed = self._parse_windows_networks(retry.stdout)
                    if len(refreshed) >= len(networks):
                        networks = refreshed
        return networks

    def _scan_macos_networks(self, interface_name: str = "") -> tuple[list[WifiNetwork], str]:
        """单次高速扫描 macOS WiFi 列表（< 0.1s 隐私脱敏快速路径），避免重复调用 system_profiler。"""
        default_dev = self._default_macos_wifi_device()
        probe_dev = interface_name.strip() or default_dev
        current, redacted = self._probe_macos_current_fast(probe_dev)
        if not current and not redacted and default_dev and default_dev != probe_dev:
            current, redacted = self._probe_macos_current_fast(default_dev)

        scanned: list[WifiNetwork] = []
        # 1) 旧版 macOS (< 14.4) 若仍存在 airport 工具，优先实时扫描
        airport = self._airport_path()
        if airport:
            try:
                result = self._run([airport, "-s"], timeout=10)
                if result.returncode == 0:
                    scanned = self._parse_macos_airport_scan(result.stdout)
            except Exception:
                scanned = []

        # 2) 未触发系统定位脱敏时，再尝试一次 system_profiler SPAirPortDataType 扫描附近网络
        if not scanned and not redacted:
            try:
                sp = self._run([self._macos_cmd("system_profiler"), "SPAirPortDataType"], timeout=12)
                if sp.returncode == 0 and sp.stdout:
                    sp_cur, scanned = self._parse_macos_system_profiler(sp.stdout)
                    if sp_cur and not current:
                        current = sp_cur
            except Exception:
                pass

        # 3) 读取本机已保存的常用 Wi-Fi 列表（0.04s，macOS 14+/15+/26 脱敏时立即可用）
        saved: list[WifiNetwork] = []
        candidates: list[str] = []
        if interface_name.strip():
            candidates.append(interface_name.strip())
        if default_dev and default_dev not in candidates:
            candidates.append(default_dev)
        for device in candidates:
            try:
                pref = self._run(
                    [self._macos_cmd("networksetup"), "-listpreferredwirelessnetworks", device],
                    timeout=6,
                )
                if pref.returncode == 0 and pref.stdout:
                    saved = self._parse_macos_preferred_networks(pref.stdout)
                    if saved:
                        break
            except Exception:
                continue

        # 合并去重：当前连接/实时扫描在前，已保存网络补足在后
        merged: list[WifiNetwork] = []
        seen: set[str] = set()
        if current:
            seen.add(current)
            matched_cur = next((item for item in scanned if item.ssid == current), None)
            merged.append(
                WifiNetwork(
                    ssid=current,
                    signal=matched_cur.signal if matched_cur else "",
                    security=matched_cur.security if matched_cur else "",
                    current=True,
                )
            )
        for item in (*scanned, *saved):
            if not item.ssid or item.ssid in seen:
                continue
            seen.add(item.ssid)
            item.current = bool(current and item.ssid == current)
            merged.append(item)
        return merged, current

    def _list_macos_networks(self, interface_name: str = "") -> list[WifiNetwork]:
        networks, _ = self._scan_macos_networks(interface_name)
        return networks

    def _parse_macos_system_profiler(self, stdout: str) -> tuple[str, list[WifiNetwork]]:
        """解析 `system_profiler SPAirPortDataType` 输出，过滤 `<redacted>` 脱敏项。"""
        current_ssid = ""
        networks: list[WifiNetwork] = []
        seen: set[str] = set()
        section = ""
        section_indent = -1
        entry_indent = -1
        active_net: WifiNetwork | None = None

        def flush() -> None:
            nonlocal active_net
            if active_net and active_net.ssid and active_net.ssid not in seen:
                seen.add(active_net.ssid)
                networks.append(active_net)
            active_net = None

        for raw_line in (stdout or "").splitlines():
            if not raw_line.strip():
                continue
            indent = len(raw_line) - len(raw_line.lstrip(" "))
            stripped = raw_line.strip()

            if stripped == "Current Network Information:":
                flush()
                section = "current"
                section_indent = indent
                entry_indent = -1
                continue
            if stripped == "Other Local Wi-Fi Networks:":
                flush()
                section = "other"
                section_indent = indent
                entry_indent = -1
                continue
            if section and indent <= section_indent:
                flush()
                section = ""
                section_indent = -1
                entry_indent = -1
                continue
            if not section:
                continue

            if stripped.endswith(":") and ":" not in stripped[:-1]:
                if entry_indent < 0 or indent <= entry_indent:
                    flush()
                    entry_indent = indent
                    name = stripped[:-1].strip()
                    if not self._is_macos_redacted(name):
                        if section == "current" and not current_ssid:
                            current_ssid = name
                        active_net = WifiNetwork(ssid=name, current=(section == "current"))
                    else:
                        active_net = None
                continue

            if active_net is not None and ":" in stripped:
                k, v = [p.strip() for p in stripped.split(":", 1)]
                kl = k.lower()
                if kl == "security" and not active_net.security:
                    active_net.security = v
                elif kl == "signal / noise" and not active_net.signal:
                    rssi_part = v.split("/", 1)[0].strip()
                    active_net.signal = rssi_part

        flush()
        return current_ssid, networks

    def _parse_macos_preferred_networks(self, stdout: str) -> list[WifiNetwork]:
        """解析 `networksetup -listpreferredwirelessnetworks <dev>` 输出。"""
        networks: list[WifiNetwork] = []
        seen: set[str] = set()
        for idx, line in enumerate((stdout or "").splitlines()):
            text = line.strip()
            if not text:
                continue
            if idx == 0 and text.lower().startswith("preferred networks on "):
                continue
            if self._is_macos_redacted(text) or text in seen:
                continue
            seen.add(text)
            networks.append(WifiNetwork(ssid=text, signal="", security="macOS 已保存网络"))
        return networks

    def _list_linux_networks(self, interface_name: str = "") -> list[WifiNetwork]:
        cmd = ["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "dev", "wifi"]
        if interface_name.strip():
            cmd.extend(["ifname", interface_name.strip()])
        result = self._run(cmd, timeout=12)
        if result.returncode != 0:
            raise RuntimeError(f"nmcli 扫描 WiFi 失败: {result.stderr.strip() or result.stdout.strip()}")
        networks: list[WifiNetwork] = []
        seen: set[str] = set()
        for line in result.stdout.splitlines():
            parts = self._split_nmcli_line(line)
            if not parts:
                continue
            ssid = parts[0].strip()
            if not ssid or ssid in seen:
                continue
            seen.add(ssid)
            networks.append(WifiNetwork(
                ssid=ssid,
                signal=f"{parts[1].strip()}%" if len(parts) > 1 and parts[1].strip() else "",
                security=parts[2].strip() if len(parts) > 2 else "",
            ))
        return networks

    def _wait_for_ssid(self, target_ssid: str, interface_name: str, *, timeout_sec: int) -> str:
        deadline = time.monotonic() + timeout_sec
        current = ""
        while time.monotonic() <= deadline:
            current = self.current_ssid(interface_name)
            if current == target_ssid:
                return current
            self.sleeper(self.poll_interval_sec)
        return current

    def _default_macos_wifi_device(self) -> str:
        result = self._run([self._macos_cmd("networksetup"), "-listallhardwareports"], timeout=8)
        current_port = ""
        for line in result.stdout.splitlines():
            text = line.strip()
            if text.startswith("Hardware Port:"):
                current_port = text.split(":", 1)[1].strip().lower()
            elif text.startswith("Device:") and current_port in {"wi-fi", "airport"}:
                return text.split(":", 1)[1].strip()
        return ""

    def _airport_path(self) -> str:
        candidates = [
            "/System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport",
            "/System/Library/PrivateFrameworks/Apple80211.framework/Versions/A/Resources/airport",
        ]
        for path in candidates:
            if Path(path).exists():
                return path
        return ""

    def _parse_macos_airport_scan(self, stdout: str) -> list[WifiNetwork]:
        lines = [line.rstrip("\n") for line in stdout.splitlines() if line.strip()]
        if not lines:
            return []
        header = lines[0]
        bssid_pos = header.find("BSSID")
        if bssid_pos < 0:
            return []
        networks: list[WifiNetwork] = []
        seen: set[str] = set()
        for line in lines[1:]:
            if len(line) <= bssid_pos:
                continue
            ssid = line[:bssid_pos].strip()
            if not ssid or ssid in seen:
                continue
            seen.add(ssid)
            rest = line[bssid_pos:].split()
            signal = rest[1] if len(rest) > 1 else ""
            security = rest[-1] if len(rest) > 5 else ""
            networks.append(WifiNetwork(ssid=ssid, signal=signal, security=security))
        return networks

    def _split_nmcli_line(self, line: str) -> list[str]:
        parts: list[str] = []
        current = []
        escaped = False
        for char in line:
            if escaped:
                current.append(char)
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == ":":
                parts.append("".join(current))
                current = []
            else:
                current.append(char)
        if escaped:
            current.append("\\")
        parts.append("".join(current))
        return parts

    def _write_windows_profile(self, ssid: str, password: str, profile_name: str) -> str:
        ssid_hex = ssid_utf8_hex(ssid)
        profile = f"""<?xml version="1.0"?>
<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">
  <name>{html.escape(profile_name)}</name>
  <SSIDConfig>
    <SSID>
      <hex>{ssid_hex}</hex>
      <name>{html.escape(ssid)}</name>
    </SSID>
  </SSIDConfig>
  <connectionType>ESS</connectionType>
  <connectionMode>manual</connectionMode>
  <MSM>
    <security>
      <authEncryption>
        <authentication>WPA2PSK</authentication>
        <encryption>AES</encryption>
        <useOneX>false</useOneX>
      </authEncryption>
      <sharedKey>
        <keyType>passPhrase</keyType>
        <protected>false</protected>
        <keyMaterial>{html.escape(password)}</keyMaterial>
      </sharedKey>
    </security>
  </MSM>
</WLANProfile>
"""
        tmp = tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False, encoding="utf-16")
        try:
            tmp.write(profile)
            return tmp.name
        finally:
            tmp.close()
