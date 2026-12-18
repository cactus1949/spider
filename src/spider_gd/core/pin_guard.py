"""U-Key 证书密码（PIN）防锁卡熔断器。

实体 CA U-Key 通常连续输错 3～6 次 PIN 就会锁死，需要去 CA 中心解锁。
在无人值守多时段重试模式下，一旦某场站出现明确的 PIN/证书密码错误，
立即按 ``(station_key, pin_sha256)`` 记入熔断表，阻止后续自动定时重试继续用同一错误密码反复撞卡；
一旦用户在设置中修改了证书密码（哈希变化），或手动清除熔断，自动恢复执行。
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from loguru import logger

PIN_GUARD_SETTING_KEY = "ukeyPinLockoutState"

_PIN_ERROR_MARKERS = (
    "pin错误",
    "pin 错误",
    "pin码错误",
    "pin 码错误",
    "pin不正确",
    "pin 不正确",
    "pin码不正确",
    "pin 码不正确",
    "pin校验失败",
    "pin验证失败",
    "证书密码错误",
    "证书密码(pin)错误",
    "证书密码不正确",
    "证书口令错误",
    "证书校验失败",
    "usbkey 密码不正确",
    "usbkey密码不正确",
    "usbkey 密码错误",
    "usbkey密码错误",
    "ukey密码错误",
    "ukey密码不正确",
    "u-key密码错误",
    "u-key密码不正确",
    "密码验证失败",
    "口令错误",
    "口令不正确",
    "校验口令失败",
    "ckr_pin_incorrect",
    "ckr_pin_locked",
    "密码剩余次数",
    "剩余重试次数",
)


def is_pin_error_message(message: str) -> bool:
    """判断报错信息是否属于明确的 U-Key PIN / 证书密码错误。"""
    text = (message or "").strip().lower()
    if not text:
        return False
    return any(marker in text for marker in _PIN_ERROR_MARKERS)


def _pin_digest(pin: str) -> str:
    return hashlib.sha256((pin or "").encode("utf-8")).hexdigest()[:16]


def _load_state(store: Any) -> dict[str, dict[str, str]]:
    getter = getattr(store, "get_setting", None)
    if not callable(getter):
        return {}
    try:
        raw = getter(PIN_GUARD_SETTING_KEY) or ""
        parsed = json.loads(raw) if raw else {}
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _save_state(store: Any, data: dict[str, dict[str, str]]) -> None:
    saver = getattr(store, "save_settings", None)
    if not callable(saver):
        return
    try:
        saver({PIN_GUARD_SETTING_KEY: json.dumps(data, ensure_ascii=False)})
    except Exception as exc:
        logger.warning("保存 U-Key PIN 熔断状态失败（可能影响防锁卡保护）: {}", exc)


def list_tripped_pins(store: Any) -> list[dict[str, str]]:
    """列出当前处于 PIN 防锁卡熔断状态的全部场站。"""
    state = _load_state(store)
    rows: list[dict[str, str]] = []
    for key, entry in state.items():
        if not isinstance(entry, dict):
            continue
        rows.append({
            "station_key": str(key),
            "reason": str(entry.get("reason") or "证书密码校验失败"),
            "tripped_at": str(entry.get("tripped_at") or ""),
        })
    return rows


def check_pin_tripped(store: Any, station_key: str, current_pin: str) -> str:
    """若该场站当前使用的 PIN 已熔断，返回可读阻断原因；未熔断（或用户已改密码）返回空串。"""
    key = (station_key or "default").strip() or "default"
    state = _load_state(store)
    entry = state.get(key)
    if not isinstance(entry, dict):
        return ""
    digest = _pin_digest(current_pin)
    if entry.get("pin_hash") != digest:
        # 用户已更新密码 → 自动解除熔断
        state.pop(key, None)
        _save_state(store, state)
        return ""
    tripped_at = entry.get("tripped_at", "")
    reason = entry.get("reason", "证书密码校验失败")
    return (
        f"已触发 U-Key 防锁卡保护（{tripped_at} 曾因「{reason}」失败），"
        "已暂停使用同一密码自动重试；请核对并更新证书密码后自动恢复"
    )


def trip_pin_guard(store: Any, station_key: str, failed_pin: str, reason: str) -> None:
    """记录一次明确的 PIN 错误，熔断该场站当前密码的后续无人值守重试。"""
    key = (station_key or "default").strip() or "default"
    state = _load_state(store)
    state[key] = {
        "pin_hash": _pin_digest(failed_pin),
        "reason": (reason or "证书密码错误")[:160],
        "tripped_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    _save_state(store, state)


def clear_pin_guard(store: Any, station_key: str = "") -> None:
    """人工清除单个或全部场站的 PIN 熔断状态。"""
    if not station_key.strip():
        _save_state(store, {})
        return
    state = _load_state(store)
    if station_key.strip() in state:
        state.pop(station_key.strip(), None)
        _save_state(store, state)
