"""全局「目录结构模板库」持久化与内置模板管理。

一处维护，供以下入口统一选择复用：
- 数据总览 → 打包下载 / 导出目录
- 个人单机 → 新建/编辑手动任务与按需补数据（存储结构套用 / 另存为模板）
"""

from __future__ import annotations

import json
import uuid
from typing import Any

SETTINGS_TEMPLATES_KEY = "directoryTemplates"
SETTINGS_DEFAULT_TEMPLATE_KEY = "defaultDirectoryTemplateId"

VALID_LAYOUTS = frozenset({
    "original",
    "station_indicator",
    "station_indicator_month",
    "station_date",
    "date_station",
    "indicator_station",
    "flat",
    "custom_structure",
})

BUILTIN_DIRECTORY_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "builtin_original",
        "name": "原存储目录结构",
        "description": "保持本机规范归档层级：公有数据/市场信息/202612/文件",
        "builtin": True,
        "layout": "original",
        "customStructure": "",
    },
    {
        "id": "builtin_station_indicator",
        "name": "按归属 / 指标分目录",
        "description": "公有数据/运行日报/文件 · 场站一/日前交易结果/文件",
        "builtin": True,
        "layout": "station_indicator",
        "customStructure": "",
    },
    {
        "id": "builtin_station_indicator_month",
        "name": "按归属 / 指标 / 月份分目录",
        "description": "场站一/日前交易结果/202612/文件",
        "builtin": True,
        "layout": "station_indicator_month",
        "customStructure": "",
    },
    {
        "id": "builtin_station_date",
        "name": "按归属 / 日期分目录",
        "description": "公有数据/2026-12-22/文件 · 场站一/2026-12-22/文件",
        "builtin": True,
        "layout": "station_date",
        "customStructure": "",
    },
    {
        "id": "builtin_date_station",
        "name": "按日期 / 归属分目录",
        "description": "2026-12-22/公有数据/文件 · 2026-12-22/场站一/文件",
        "builtin": True,
        "layout": "date_station",
        "customStructure": "",
    },
    {
        "id": "builtin_indicator_station",
        "name": "按指标 / 归属分目录",
        "description": "日前交易结果/场站一/文件 · 日前交易结果/场站二/文件",
        "builtin": True,
        "layout": "indicator_station",
        "customStructure": "",
    },
    {
        "id": "builtin_flat",
        "name": "全部平铺在同一目录",
        "description": "不建子文件夹，所有导出文件直接平铺在一层目录内",
        "builtin": True,
        "layout": "flat",
        "customStructure": "",
    },
]

_BUILTIN_IDS = frozenset(item["id"] for item in BUILTIN_DIRECTORY_TEMPLATES)


def new_template_id() -> str:
    return f"tpl_{uuid.uuid4().hex[:10]}"


def _normalize_custom_item(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    tpl_id = str(raw.get("id") or "").strip()
    if tpl_id in _BUILTIN_IDS:
        return None
    name = str(raw.get("name") or "").strip()
    if not name:
        return None
    layout = str(raw.get("layout") or "custom_structure").strip()
    if layout not in VALID_LAYOUTS:
        layout = "custom_structure"
    structure = raw.get("customStructure")
    if structure is None:
        structure = raw.get("custom_structure") or ""
    if not isinstance(structure, str):
        try:
            structure = json.dumps(structure, ensure_ascii=False)
        except Exception:
            structure = ""
    return {
        "id": tpl_id or new_template_id(),
        "name": name[:64],
        "description": str(raw.get("description") or "").strip()[:160],
        "builtin": False,
        "layout": layout,
        "customStructure": structure.strip(),
    }


def load_directory_templates(store: Any) -> dict[str, Any]:
    """返回 ``{templates, defaultId}``（内置模板始终排在前，用户自定义模板紧随其后）。"""
    raw_json = ""
    raw_default = ""
    getter = getattr(store, "get_setting", None)
    if callable(getter):
        raw_json = str(getter(SETTINGS_TEMPLATES_KEY) or "").strip()
        raw_default = str(getter(SETTINGS_DEFAULT_TEMPLATE_KEY) or "").strip()

    custom: list[dict[str, Any]] = []
    seen_ids: set[str] = set(_BUILTIN_IDS)
    if raw_json:
        try:
            parsed = json.loads(raw_json)
        except json.JSONDecodeError:
            parsed = []
        if isinstance(parsed, list):
            for entry in parsed:
                item = _normalize_custom_item(entry)
                if item and item["id"] not in seen_ids:
                    seen_ids.add(item["id"])
                    custom.append(item)

    templates = [dict(t) for t in BUILTIN_DIRECTORY_TEMPLATES] + custom
    valid_ids = {t["id"] for t in templates}
    default_id = raw_default if raw_default in valid_ids else "builtin_original"
    return {
        "templates": templates,
        "defaultId": default_id,
    }


def save_directory_templates(
    store: Any,
    incoming_templates: list[Any],
    *,
    default_id: str | None = None,
) -> dict[str, Any]:
    """校验并保存用户自定义目录模板与默认模板 id（内置模板不可被删除或改写）。"""
    if not isinstance(incoming_templates, list):
        raise ValueError("templates 必须是数组")

    custom: list[dict[str, Any]] = []
    seen_ids: set[str] = set(_BUILTIN_IDS)
    seen_names: set[str] = set()
    for raw in incoming_templates:
        if not isinstance(raw, dict):
            continue
        if raw.get("builtin") or str(raw.get("id") or "").strip() in _BUILTIN_IDS:
            continue
        name = str(raw.get("name") or "").strip()
        if not name:
            raise ValueError("自定义模板名称不能为空")
        key_name = name.lower()
        if key_name in seen_names:
            raise ValueError(f"自定义模板名称重复：{name}")
        seen_names.add(key_name)
        item = _normalize_custom_item(raw)
        if not item:
            raise ValueError(f"自定义模板「{name}」格式不合法")
        if item["layout"] == "custom_structure" and not item["customStructure"]:
            raise ValueError(f"自定义模板「{name}」尚未编排目录结构")
        if item["id"] in seen_ids:
            item["id"] = new_template_id()
        seen_ids.add(item["id"])
        custom.append(item)

    all_ids = _BUILTIN_IDS | {t["id"] for t in custom}
    updates: dict[str, str] = {
        SETTINGS_TEMPLATES_KEY: json.dumps(custom, ensure_ascii=False),
    }
    if default_id is not None:
        cleaned_default = str(default_id).strip()
        updates[SETTINGS_DEFAULT_TEMPLATE_KEY] = (
            cleaned_default if cleaned_default in all_ids else "builtin_original"
        )
    else:
        existing_default = ""
        getter = getattr(store, "get_setting", None)
        if callable(getter):
            existing_default = str(getter(SETTINGS_DEFAULT_TEMPLATE_KEY) or "").strip()
        if existing_default and existing_default not in all_ids:
            updates[SETTINGS_DEFAULT_TEMPLATE_KEY] = "builtin_original"

    store.save_settings(updates)
    return load_directory_templates(store)
