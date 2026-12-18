"""瑞数（Ruishu）反爬 HTTP 400 全局熔断保护。

一旦任意采集/登录步骤触发瑞数反爬（同源接口 HTTP 400 空 HTML / 页面白屏 / 签名拒绝），
说明有操作踩到风控或目标站点已升级：
1. 必须**立即停止当前任务**，禁止静默清 Cookie 或盲目重试；
2. 持久化写入全局熔断状态，阻止后续自动/手动任务在问题修复前继续撞风控；
3. 自动打包脱敏诊断包供研发排查，直至操作员确认排查/修复后手动解除熔断。
"""

from __future__ import annotations

import json
import time
from typing import Any

from loguru import logger

RUISHU_GUARD_SETTING_KEY = "ruishuAntiBotFuseState"

_RUISHU_400_MARKERS = (
    "瑞数",
    "网关形态",
    "空 html 400",
    "空html 400",
    "http 400 空 html",
    "http 400 text/html",
    "http 400（瑞数",
    "被网关以空 html 400 拒绝",
    "被网关拒绝（http 400",
    "网关拦截（http 400",
    "文档的请求签名已失效",
)


def is_ruishu_400_message(message: str) -> bool:
    """判断失败原因是否属于瑞数反爬 / 网关 HTTP 400 拦截。"""
    text = (message or "").strip().lower()
    if not text:
        return False
    if any(marker in text for marker in _RUISHU_400_MARKERS):
        return True
    if "400" in text and any(tok in text for tok in ("网关", "text/html", "签名", "白屏", "反爬")):
        return True
    return False


def get_ruishu_fuse(store: Any) -> dict[str, Any] | None:
    """读取当前生效的瑞数全局熔断记录；未熔断返回 None。"""
    getter = getattr(store, "get_setting", None)
    if not callable(getter):
        return None
    try:
        raw = getter(RUISHU_GUARD_SETTING_KEY) or ""
        parsed = json.loads(raw) if raw else None
        if isinstance(parsed, dict) and parsed.get("tripped"):
            return parsed
    except Exception as exc:
        logger.warning("读取瑞数熔断状态失败: {}", exc)
    return None


def trip_ruishu_guard(
    store: Any,
    *,
    task_name: str = "",
    station: str = "",
    indicator: str = "",
    url: str = "",
    reason: str = "",
    diag_zip_path: str = "",
    diag_filename: str = "",
) -> dict[str, Any]:
    """触发并持久化瑞数全局熔断。"""
    entry: dict[str, Any] = {
        "tripped": True,
        "tripped_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "task_name": (task_name or "")[:120],
        "station": (station or "")[:120],
        "indicator": (indicator or "")[:120],
        "url": (url or "")[:240],
        "reason": (reason or "触发瑞数反爬 HTTP 400")[:260],
        "diag_zip_path": str(diag_zip_path or ""),
        "diag_filename": str(diag_filename or ""),
    }
    saver = getattr(store, "save_settings", None)
    if callable(saver):
        try:
            saver({RUISHU_GUARD_SETTING_KEY: json.dumps(entry, ensure_ascii=False)})
        except Exception as exc:
            logger.warning("写入瑞数熔断状态失败: {}", exc)
    return entry


def clear_ruishu_guard(store: Any) -> None:
    """人工确认排查/修复后解除瑞数全局熔断。"""
    saver = getattr(store, "save_settings", None)
    if not callable(saver):
        return
    try:
        saver({RUISHU_GUARD_SETTING_KEY: ""})
    except Exception as exc:
        logger.warning("清除瑞数熔断状态失败: {}", exc)


def format_ruishu_block_message(entry: dict[str, Any]) -> str:
    """格式化面向操作员的瑞数熔断阻断提示。"""
    at = entry.get("tripped_at") or ""
    where = " / ".join(p for p in (entry.get("task_name"), entry.get("station"), entry.get("indicator")) if p)
    diag = entry.get("diag_filename") or entry.get("diag_zip_path") or ""
    diag_hint = f"；诊断包已自动生成：{diag}" if diag else "；请立即导出诊断包发给维护人员"
    prefix = f"已触发瑞数反爬熔断（{at}" + (f" · {where}" if where else "") + "）"
    return (
        f"{prefix}：{entry.get('reason') or '接口返回 HTTP 400'}"
        f"{diag_hint}。修复前已禁止继续自动执行，排查修复后请在顶部状态条手动解除熔断。"
    )
