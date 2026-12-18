"""等待已保存的随身热点出现。有总时限，扫描一次比一次疏。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class WifiWaitResult:
    """一次有界等待的结果。

    Args:
        ok: 已经连上保存的热点。
        status: ``connected``、``missing`` 或 ``cancelled``。
        reason: 没连上时给人看的原因。
        attempts: 扫描次数。

    Examples:
        >>> WifiWaitResult(True, "connected", "", 1).ok
        True
    """

    ok: bool
    status: str
    reason: str
    attempts: int


def wifi_wait_budget(unattended: bool) -> float:
    """无人值守有总时限。有人在旁边时限更长，到点后改为暂停而不是一直扫。

    Args:
        unattended: 定时任务这类没有人守着的执行为 True。

    Returns:
        float: 秒。

    Examples:
        >>> wifi_wait_budget(True)
        45.0
        >>> wifi_wait_budget(False)
        90.0
    """
    return 45.0 if unattended else 90.0


def decode_ssid_name(raw: str) -> str:
    """规范化 Wi-Fi SSID 名称，兼容 Windows/macOS 转义的中文十六进制字节串。"""
    text = str(raw or "").strip()
    if "\\x" not in text:
        return text
    try:
        out = bytearray()
        i = 0
        while i < len(text):
            if text[i:i + 2] == "\\x" and i + 4 <= len(text):
                hex_part = text[i + 2:i + 4]
                if all(ch in "0123456789abcdefABCDEF" for ch in hex_part):
                    out.append(int(hex_part, 16))
                    i += 4
                    continue
            out.extend(text[i].encode("utf-8"))
            i += 1
        return out.decode("utf-8", errors="replace").strip()
    except Exception:
        return text


def wait_for_saved_ssid(
    ssid: str,
    *,
    visible: Callable[[], list[str]],
    connect: Callable[[], bool],
    timeout_sec: float,
    clock: Callable[[], float],
    sleeper: Callable[[float], None],
    cancelled: Callable[[], bool] | None = None,
    current_ssid: Callable[[], str] | None = None,
    wake: Callable[[], bool] | None = None,
    initial_delay: float = 2.0,
    max_delay: float = 8.0,
) -> WifiWaitResult:
    """反复扫描并连接用户已经保存的热点。

    先查是否已在目标 Wi-Fi，再扫描可见列表；仅在首次扫描未发现目标热点且提供了
    ``wake`` 回调时触发一次工作台唤醒，避免在线设备被无谓按键。
    """
    target = decode_ssid_name(ssid)
    if not target:
        return WifiWaitResult(False, "missing", "未配置 WiFi", 0)
    if current_ssid is not None:
        try:
            if decode_ssid_name(current_ssid()) == target:
                return WifiWaitResult(True, "connected", "", 0)
        except Exception:
            pass
    deadline = clock() + max(0.0, timeout_sec)
    delay = max(0.5, initial_delay)
    attempts = 0
    wake_attempted = False
    while True:
        if cancelled and cancelled():
            return WifiWaitResult(False, "cancelled", "已取消", attempts)
        attempts += 1
        names = {decode_ssid_name(item) for item in visible() if item and str(item).strip()}
        if target in names and connect():
            return WifiWaitResult(True, "connected", "", attempts)
        if target not in names and wake is not None and not wake_attempted:
            wake_attempted = True
            try:
                wake()
            except Exception:
                pass
        now = clock()
        if now >= deadline:
            return WifiWaitResult(
                False, "missing", "未搜到已保存的热点，请检查设备电源", attempts,
            )
        remaining = min(delay, deadline - now)
        slept = 0.0
        while slept < remaining - 1e-9:
            if cancelled and cancelled():
                return WifiWaitResult(False, "cancelled", "已取消", attempts)
            step = min(0.5, remaining - slept)
            sleeper(step)
            slept += step
        delay = min(max_delay, delay * 2)
