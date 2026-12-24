"""Excel 多版式智能完整度体检引擎与单指标可配置规则管理。

支持真实电力交易 Excel 常见的 5 类结构（零配置自动识别，也可按指标可视化定制）：
1. ``table_cols``       — 标准竖表（首行表头，列为指标）
2. ``time_matrix_rows`` — 二维时间横轴表（表头为 00:00..23:45 / 0时..23时，按行指标或数据项聚合体检）
3. ``kv_blocks``        — 多区块键值表单（合并分组头 + 奇偶列 Label:Value 配对，如日清算概况）
4. ``single_col``       — 单列纯文本表（如线路停运情况）
5. 多 Sheet 动态日期后缀归一化（自动剥离 ``(YYYY-MM-DD)`` / ``（YYYY-MM-DD）`` / 尾部日期）与通配符 ``*`` 匹配。

注意：仅处理 Excel（.xlsx），PDF / ZIP / CSV 沿用原有轻量校验逻辑。
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

RULE_SETTING_KEY = "excelCompletenessRules"
RULE_SEEDED_SETTING_KEY = "excelCompletenessRulesSeededIds"

LAYOUT_LABELS: dict[str, str] = {
    "auto": "自动识别",
    "table_cols": "标准竖表（按列检）",
    "time_matrix_rows": "时间横轴表（按行/数据项检）",
    "kv_blocks": "键值块表单（Label:Value）",
    "single_col": "单列文本表",
}

SHEET_MODE_LABELS: dict[str, str] = {
    "required": "必检",
    "optional": "事件型（0行放过）",
    "ignore": "忽略不管",
}

VALID_SHEET_MODES = frozenset({"required", "optional", "ignore"})
VALID_LAYOUTS = frozenset({"auto", "table_cols", "time_matrix_rows", "kv_blocks", "single_col"})
VALID_METRIC_MODES = frozenset({"exclude", "require_only"})

_EMPTY_TEXT_VALUES = frozenset({"", "-", "--", "—", "——", "/", "n/a", "na", "null", "none", "nan"})

_SHEET_DATE_PATTERNS = (
    re.compile(r"\s*[（(]\s*\d{4}[-/.]?\d{2}(?:[-/.]?\d{2})?\s*[)）]\s*$"),
    re.compile(r"[\s_-]*\d{4}-\d{2}-\d{2}\s*$"),
    re.compile(r"[\s_-]*\d{8}\s*$"),
    re.compile(r"[\s_-]*\d{4}-\d{2}\s*$"),
)

_TIME_SLOT_RE = re.compile(
    r"^(?:\d{1,2}:\d{2}(?:\s*[-~～]\s*\d{1,2}:\d{2})?|\d{1,2}[时点]|T\d{1,2}|时段\d{1,2})$",
    re.IGNORECASE,
)

_LEADING_META_COL_NAMES = frozenset({
    "序号", "编号", "id", "日期", "运行日", "交易日", "业务日期",
    "时刻", "时间", "时段", "周期", "月份", "年月", "年份",
})

_SUMMARY_COL_NAMES = frozenset({"合计", "合计值", "总计", "小计", "平均", "平均值", "均值"})

_METRIC_KEY_TIERS: tuple[tuple[str, ...], ...] = (
    ("数据项", "数据类型", "指标名称", "指标项", "指标"),
    ("通道名称", "通道", "项目名称", "项目"),
    ("类型", "类别"),
)

_CJK_OR_ALPHA_RE = re.compile(r"[\u4e00-\u9fffA-Za-z]")


def normalize_sheet_name(name: str) -> str:
    """剥离 Sheet 名称尾部的动态日期后缀，使同一条规则跨日复用。"""
    text = str(name or "").strip()
    if not text:
        return ""
    cur = text
    for _ in range(3):
        changed = False
        for pat in _SHEET_DATE_PATTERNS:
            updated = pat.sub("", cur).strip()
            if updated and updated != cur:
                cur = updated
                changed = True
        if not changed:
            break
    return cur or text


def is_non_empty_cell(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, bool):
        return True
    if isinstance(val, (int, float)):
        try:
            return not math.isnan(float(val))
        except Exception:
            return True
    s = str(val).strip()
    return bool(s) and s.lower() not in _EMPTY_TEXT_VALUES


def is_numeric_like(val: Any) -> bool:
    if val is None or isinstance(val, bool):
        return False
    if isinstance(val, (int, float)):
        try:
            return not math.isnan(float(val))
        except Exception:
            return False
    s = str(val).strip().replace(",", "").replace("，", "").rstrip("%")
    if not s:
        return False
    try:
        num = float(s)
        return not math.isnan(num)
    except ValueError:
        return False


def is_non_zero_cell(val: Any) -> bool:
    if not is_non_empty_cell(val):
        return False
    if isinstance(val, bool):
        return True
    if isinstance(val, (int, float)):
        try:
            f = float(val)
            return not math.isnan(f) and abs(f) > 1e-12
        except Exception:
            return False
    s = str(val).strip().replace(",", "").replace("，", "").rstrip("%")
    try:
        f = float(s)
        return not math.isnan(f) and abs(f) > 1e-12
    except ValueError:
        return True


def _format_sample(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, float):
        if math.isnan(val):
            return ""
        if val.is_integer():
            return str(int(val))
        return f"{val:.4f}".rstrip("0").rstrip(".")
    text = str(val).strip().replace("\r\n", " ").replace("\n", " ")
    return text[:32] + ("…" if len(text) > 32 else "")


def _clean_str_list(raw: Any) -> list[str]:
    if not isinstance(raw, (list, tuple, set)):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        s = str(item or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def normalize_completeness_rule(raw: Any) -> dict[str, Any]:
    """将用户/存储的体检规则清洗成标准结构。"""
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return {"version": 1, "default_sheet_mode": "required", "sheets": []}
        try:
            raw = json.loads(text)
        except json.JSONDecodeError:
            return {"version": 1, "default_sheet_mode": "required", "sheets": []}
    if not isinstance(raw, dict):
        return {"version": 1, "default_sheet_mode": "required", "sheets": []}

    default_mode = str(raw.get("default_sheet_mode") or "required").strip().lower()
    if default_mode not in VALID_SHEET_MODES:
        default_mode = "required"

    sheets_out: list[dict[str, Any]] = []
    seen_patterns: set[str] = set()
    raw_sheets = raw.get("sheets") if isinstance(raw.get("sheets"), list) else []
    for item in raw_sheets:
        if not isinstance(item, dict):
            continue
        pattern = str(item.get("pattern") or "").strip()
        if not pattern or pattern in seen_patterns:
            continue
        seen_patterns.add(pattern)
        mode = str(item.get("mode") or "required").strip().lower()
        if mode not in VALID_SHEET_MODES:
            mode = "required"
        layout = str(item.get("layout") or "auto").strip().lower()
        if layout not in VALID_LAYOUTS:
            layout = "auto"
        metric_mode = str(item.get("metric_mode") or "exclude").strip().lower()
        if metric_mode not in VALID_METRIC_MODES:
            metric_mode = "exclude"
        allow_zero_raw = item.get("allow_zero_default")
        allow_zero_default: bool | None = None
        if isinstance(allow_zero_raw, bool):
            allow_zero_default = allow_zero_raw
        sheets_out.append({
            "pattern": pattern,
            "mode": mode,
            "layout": layout,
            "metric_mode": metric_mode,
            "required_metrics": _clean_str_list(item.get("required_metrics")),
            "ignore_metrics": _clean_str_list(item.get("ignore_metrics")),
            "allow_zero_metrics": _clean_str_list(item.get("allow_zero_metrics")),
            "allow_zero_default": allow_zero_default,
        })

    return {
        "version": 1,
        "default_sheet_mode": default_mode,
        "sheets": sheets_out,
    }


def is_default_rule(rule: dict[str, Any] | None) -> bool:
    if not rule:
        return True
    norm = normalize_completeness_rule(rule)
    return norm["default_sheet_mode"] == "required" and len(norm["sheets"]) == 0


def rule_signature(rule: dict[str, Any] | None) -> str:
    """生成规则内容短签名，用于区分缓存键；默认规则返回空字符串。"""
    if is_default_rule(rule):
        return ""
    norm = normalize_completeness_rule(rule)
    payload = json.dumps(norm, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def load_completeness_rules(state_store: Any) -> dict[str, dict[str, Any]]:
    """从 SQLite settings 表加载全部指标的 Excel 体检规则映射。"""
    if state_store is None:
        return {}
    getter = getattr(state_store, "get_setting", None)
    raw = getter(RULE_SETTING_KEY) if callable(getter) else None
    if not raw:
        return {}
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return {}
    if not isinstance(parsed, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for k, v in parsed.items():
        key = str(k or "").strip()
        if not key:
            continue
        norm = normalize_completeness_rule(v)
        if not is_default_rule(norm):
            out[key] = norm
    return out


def save_completeness_rule(
    state_store: Any,
    indicator_key: str,
    rule: dict[str, Any] | None,
) -> dict[str, Any]:
    """保存或重置单个指标的 Excel 体检规则，返回清洗后的规则对象。"""
    key = str(indicator_key or "").strip()
    if not key:
        raise ValueError("指标标识不能为空")
    current = load_completeness_rules(state_store)
    norm = normalize_completeness_rule(rule)
    if is_default_rule(norm):
        current.pop(key, None)
    else:
        current[key] = norm
    serialized = json.dumps(current, ensure_ascii=False, indent=2) if current else "{}"
    state_store.save_settings({RULE_SETTING_KEY: serialized})
    return norm


def resolve_indicator_rule(
    rules_map: dict[str, dict[str, Any]],
    *candidate_keys: str,
) -> dict[str, Any] | None:
    if not rules_map:
        return None
    for raw_k in candidate_keys:
        k = str(raw_k or "").strip()
        if k and k in rules_map:
            return rules_map[k]
    return None


def builtin_preset_rule_for_indicator(indicator_name: str) -> dict[str, Any] | None:
    """为已知广东电力交易中心标准报表提供开箱即用的内置完整度体检规则。

    仅在首次初始化时按指标名幂等写入 SQLite（不覆盖用户手动修改或主动重置的规则）：
    - 信息披露包（含「披露中心」「信息披露实际/预测」）：放过 4 张无事件时合法 0 行的事件型 Sheet，
      忽略恒空的「其他(MW)」，允许「一次调频备用(MW)」与「机组检修容量实际信息」为 0；
    - 场站日前交易结果（发电侧）：忽略平时恒空的「标签」列。
    """
    name = str(indicator_name or "").strip()
    if not name:
        return None
    # 排除公开频道的「发电企业」信息披露单表（标准竖表无需特殊规则）
    if "发电企业" not in name and (
        "披露中心" in name
        or "信息披露查询" in name
        or "信息披露实际" in name
        or "信息披露预测" in name
    ):
        return normalize_completeness_rule({
            "version": 1,
            "default_sheet_mode": "required",
            "sheets": [
                {"pattern": "人工主动安全调控情况信息", "mode": "optional"},
                {"pattern": "输变电设备投产退役计划执行情况", "mode": "optional"},
                {"pattern": "发电设备检修计划执行情况", "mode": "optional"},
                {"pattern": "实时出清情况-机组详情", "mode": "optional"},
                {
                    "pattern": "地方电*信息",
                    "mode": "required",
                    "metric_mode": "exclude",
                    "ignore_metrics": ["其他(MW)"],
                },
                {
                    "pattern": "备用*信息",
                    "mode": "required",
                    "metric_mode": "exclude",
                    "allow_zero_metrics": ["一次调频备用(MW)"],
                },
                {
                    "pattern": "机组检修容量实际信息",
                    "mode": "required",
                    "allow_zero_default": True,
                },
            ],
        })
    if "日前交易结果" in name and ("场站" in name or "发电侧" in name):
        return normalize_completeness_rule({
            "version": 1,
            "default_sheet_mode": "required",
            "sheets": [
                {
                    "pattern": "*",
                    "mode": "required",
                    "metric_mode": "exclude",
                    "ignore_metrics": ["标签"],
                },
            ],
        })
    return None


def seed_builtin_completeness_rules(
    state_store: Any,
    workflows: list[dict[str, Any]] | None = None,
) -> list[str]:
    """为尚未配置或重置过的标准广东电力指标一次性预置内置 Excel 体检规则。

    通过 ``excelCompletenessRulesSeededIds`` 记录已预置过的指标，确保用户后续在弹窗里
    修改或点击「恢复默认」后绝不会被再次覆盖。
    """
    if state_store is None or not hasattr(state_store, "save_settings"):
        return []
    getter = getattr(state_store, "get_setting", None)
    if not callable(getter):
        return []

    raw_seeded = getter(RULE_SEEDED_SETTING_KEY)
    seeded_ids: set[str] = set()
    if raw_seeded:
        try:
            parsed = json.loads(raw_seeded) if isinstance(raw_seeded, str) else raw_seeded
            if isinstance(parsed, list):
                seeded_ids = {str(x).strip() for x in parsed if str(x).strip()}
        except Exception:
            seeded_ids = set()

    if workflows is None:
        workflows = (
            state_store.list_workflow_configs()
            if hasattr(state_store, "list_workflow_configs")
            else []
        )

    current_rules = load_completeness_rules(state_store)
    added: list[str] = []
    seeded_changed = False

    for wf in workflows or []:
        wf_id = str(wf.get("id") or "").strip()
        wf_name = str(wf.get("name") or "").strip()
        key = wf_id or wf_name
        if not key:
            continue
        preset = builtin_preset_rule_for_indicator(wf_name or wf_id) or (
            builtin_preset_rule_for_indicator(wf_id) if wf_id and wf_id != wf_name else None
        )
        if preset is None:
            continue
        if key in seeded_ids or (wf_name and wf_name in seeded_ids):
            continue
        seeded_ids.add(key)
        seeded_changed = True
        if key in current_rules or (wf_name and wf_name in current_rules):
            continue
        current_rules[key] = preset
        added.append(key)

    if added or seeded_changed:
        updates: dict[str, str] = {
            RULE_SEEDED_SETTING_KEY: json.dumps(sorted(seeded_ids), ensure_ascii=False),
        }
        if added:
            updates[RULE_SETTING_KEY] = json.dumps(current_rules, ensure_ascii=False, indent=2)
        state_store.save_settings(updates)
    return added


def _match_sheet_rule(
    raw_name: str,
    norm_name: str,
    rule: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    """按 精确原名 → 精确归一化名 → 通配符 的优先级匹配 Sheet 规则。"""
    sheets = rule.get("sheets") or []
    for item in sheets:
        if item["pattern"] == raw_name:
            return item, item["pattern"]
    for item in sheets:
        if item["pattern"] == norm_name or normalize_sheet_name(item["pattern"]) == norm_name:
            return item, item["pattern"]
    for item in sheets:
        pat = item["pattern"]
        if any(ch in pat for ch in "*?[]"):
            if fnmatch.fnmatchcase(norm_name, pat) or fnmatch.fnmatchcase(raw_name, pat):
                return item, pat
    return {
        "pattern": norm_name,
        "mode": rule.get("default_sheet_mode") or "required",
        "layout": "auto",
        "metric_mode": "exclude",
        "required_metrics": [],
        "ignore_metrics": [],
        "allow_zero_metrics": [],
        "allow_zero_default": None,
    }, ""


def _trim_row(row: tuple[Any, ...] | list[Any]) -> list[Any]:
    vals = list(row)
    while vals and (vals[-1] is None or str(vals[-1]).strip() == ""):
        vals.pop()
    return vals


def _is_time_slot_header(text: str) -> bool:
    s = str(text or "").strip()
    return bool(s) and bool(_TIME_SLOT_RE.match(s))


def _is_label_text(val: Any) -> bool:
    if val is None or isinstance(val, (int, float, bool)):
        return False
    s = str(val).strip()
    if not s or is_numeric_like(s):
        return False
    return bool(_CJK_OR_ALPHA_RE.search(s))


def _detect_kv_blocks(rows: list[list[Any]]) -> tuple[bool, int]:
    """检测多区块横向 Label:Value 表单（如日清算概况），返回 (是否命中, 数据起始行号)。"""
    if len(rows) < 2:
        return False, 1
    max_cols = max((len(r) for r in rows[:15]), default=0)
    if max_cols < 4:
        return False, 1

    hdr = [str(v).strip() if v is not None else "" for v in rows[0]]
    time_hits = sum(1 for h in hdr if _is_time_slot_header(h))
    if time_hits >= 6:
        return False, 1

    # 首行呈现稀疏分组头特征（合并单元格在 read_only 下表现为分组名后跟若干 None）
    r0_non_empty = sum(1 for v in rows[0] if is_non_empty_cell(v))
    r0_len = max(len(rows[0]), max_cols)
    r0_sparse = r0_non_empty >= 2 and (r0_non_empty / max(1, r0_len)) <= 0.65

    best_start = -1
    best_score = 0.0
    for body_start in (2, 1, 3):
        if body_start >= len(rows):
            continue
        sample_rows = rows[body_start : min(len(rows), body_start + 15)]
        if not sample_rows:
            continue
        total_pairs = 0
        valid_kv_pairs = 0
        numeric_value_pairs = 0
        populated_even_cols: set[int] = set()
        for r in sample_rows:
            limit = len(r) + (len(r) % 2)
            for c in range(0, limit, 2):
                lbl = r[c] if c < len(r) else None
                val = r[c + 1] if (c + 1) < len(r) else None
                if not is_non_empty_cell(lbl) and not is_non_empty_cell(val):
                    continue
                total_pairs += 1
                if _is_label_text(lbl):
                    populated_even_cols.add(c)
                    if is_numeric_like(val):
                        valid_kv_pairs += 1
                        numeric_value_pairs += 1
                    elif not is_non_empty_cell(val):
                        valid_kv_pairs += 1
        if total_pairs >= 4 and len(populated_even_cols) >= 2 and numeric_value_pairs >= 3:
            ratio = valid_kv_pairs / total_pairs
            if ratio >= 0.75 and (r0_sparse or len(populated_even_cols) >= 3):
                # 优先挑选次级表头下面紧邻的正文行（如第 2 行全是分组子标题）
                if body_start == 2 and len(rows) > 1:
                    r1 = rows[1]
                    r1_odd_non_empty = sum(1 for c in range(1, len(r1), 2) if is_non_empty_cell(r1[c]))
                    r1_even_non_empty = sum(1 for c in range(0, len(r1), 2) if is_non_empty_cell(r1[c]))
                    if r1_even_non_empty >= 2 and r1_odd_non_empty == 0:
                        return True, 2
                if ratio > best_score:
                    best_score = ratio
                    best_start = body_start

    return (best_start >= 1), (best_start if best_start >= 1 else 1)


def _detect_sheet_layout(rows: list[list[Any]]) -> tuple[str, dict[str, Any]]:
    """零配置自动判定单个 Sheet 的最佳体检版式。"""
    if not rows:
        return "table_cols", {}
    max_cols = max((len(r) for r in rows[:30]), default=0)
    if max_cols <= 1:
        return "single_col", {}

    hdr = [str(v).strip() if v is not None else "" for v in rows[0]]
    time_indices = [i for i, h in enumerate(hdr) if _is_time_slot_header(h)]
    if len(time_indices) >= 6:
        return "time_matrix_rows", {"time_indices": time_indices}

    is_kv, body_start = _detect_kv_blocks(rows)
    if is_kv:
        return "kv_blocks", {"body_start": body_start}

    return "table_cols", {}


def _pick_time_matrix_key_col(headers: list[str], first_time_idx: int) -> tuple[int | None, str]:
    """在时间横轴表前置元数据列中挑选最代表“业务指标/数据项”的列。"""
    meta_indices = [
        i for i in range(first_time_idx)
        if headers[i] and headers[i] not in _SUMMARY_COL_NAMES
    ]
    if not meta_indices:
        return None, ""

    for tier in _METRIC_KEY_TIERS:
        # 优先精确匹配（如「数据类型」优先于「结算数据类型」），并从靠近时间列的右侧开始找
        for i in reversed(meta_indices):
            h = headers[i]
            if h in tier:
                return i, h
        for i in reversed(meta_indices):
            h = headers[i]
            if any(kw in h for kw in tier):
                return i, h

    # 未命中显式指标列名时，优先取紧邻时间列的前一列（如 断面名称）
    chosen = meta_indices[-1]
    return chosen, headers[chosen]


def _extract_metrics_single_col(rows: list[list[Any]]) -> tuple[list[dict[str, Any]], int, dict[str, Any]]:
    header = str(rows[0][0]).strip() if rows and rows[0] and rows[0][0] is not None else "内容"
    data_rows = rows[1:]
    ne = 0
    nz = 0
    sample = ""
    for r in data_rows:
        v = r[0] if r else None
        if is_non_empty_cell(v):
            ne += 1
            if not sample:
                sample = _format_sample(v)
        if is_non_zero_cell(v):
            nz += 1
            sample = sample or _format_sample(v)
    return (
        [{
            "key": header or "内容",
            "group": "",
            "non_empty": ne,
            "non_zero": nz,
            "sample": sample,
        }],
        len(data_rows),
        {},
    )


def _extract_metrics_table_cols(rows: list[list[Any]]) -> tuple[list[dict[str, Any]], int, dict[str, Any]]:
    raw_hdr = rows[0]
    headers = [str(v).strip() if v is not None else "" for v in raw_hdr]
    while headers and not headers[-1]:
        headers.pop()
    col_count = len(headers)

    data_rows = rows[1:]
    # 仅在数据行真实存在非空值且超出表头宽度时才扩展列，绝不因尾部空白单元格编造幽灵列
    for r in data_rows:
        if len(r) > col_count:
            for extra_idx in range(col_count, len(r)):
                if is_non_empty_cell(r[extra_idx]):
                    while len(headers) <= extra_idx:
                        headers.append(f"列{len(headers) + 1}")
            col_count = len(headers)

    # 补齐中间偶发空表头名称
    headers = [h if h else f"列{i + 1}" for i, h in enumerate(headers)]

    # 识别左侧纯索引/维度列（序号、日期、时刻等），避免“仅日期列有值但业务指标全 0”被误当成有数
    leading_meta: list[int] = []
    if len(headers) > 1:
        for i, h in enumerate(headers):
            hl = h.lower()
            if hl in _LEADING_META_COL_NAMES:
                leading_meta.append(i)
            else:
                break
        if not leading_meta:
            leading_meta = [0]
        if len(leading_meta) >= len(headers):
            leading_meta = [0]

    metric_indices = [i for i in range(len(headers)) if i not in leading_meta]
    if not metric_indices:
        metric_indices = list(range(len(headers)))

    metrics: list[dict[str, Any]] = []
    for c_idx in metric_indices:
        ne = 0
        nz = 0
        sample = ""
        for r in data_rows:
            if c_idx >= len(r):
                continue
            v = r[c_idx]
            if is_non_empty_cell(v):
                ne += 1
                if not sample:
                    sample = _format_sample(v)
            if is_non_zero_cell(v):
                nz += 1
                if not sample or sample in ("0", "0.0", "0.00"):
                    sample = _format_sample(v)
        metrics.append({
            "key": headers[c_idx],
            "group": "",
            "non_empty": ne,
            "non_zero": nz,
            "sample": sample,
        })

    return (
        metrics,
        len(data_rows),
        {"skipped_leading_cols": [headers[i] for i in leading_meta]},
    )


def _extract_metrics_time_matrix(
    rows: list[list[Any]],
    hint_time_indices: list[int] | None = None,
) -> tuple[list[dict[str, Any]], int, dict[str, Any]]:
    headers = [str(v).strip() if v is not None else "" for v in rows[0]]
    while headers and not headers[-1]:
        headers.pop()

    time_indices = hint_time_indices or [i for i, h in enumerate(headers) if _is_time_slot_header(h)]
    if not time_indices:
        # 用户手动指定按时间矩阵时，若表头未命中标准时间格式，则把第 1 列以后视为数据区
        time_indices = list(range(1, len(headers))) if len(headers) > 1 else [0]

    first_time_idx = min(time_indices)
    key_col_idx, key_col_name = _pick_time_matrix_key_col(headers, first_time_idx)
    data_rows = rows[1:]

    if key_col_idx is None:
        # 没有行维度列，退化为整体时段数值检查
        ne = 0
        nz = 0
        sample = ""
        for r in data_rows:
            for ci in time_indices:
                if ci < len(r):
                    v = r[ci]
                    if is_non_empty_cell(v):
                        ne += 1
                        sample = sample or _format_sample(v)
                    if is_non_zero_cell(v):
                        nz += 1
        return (
            [{"key": "时段数据", "group": "", "non_empty": ne, "non_zero": nz, "sample": sample}],
            len(data_rows),
            {"time_slots": len(time_indices), "key_col": ""},
        )

    # 先按行维度键聚合（同一数据项跨多机组/多节点自动聚合，防止单台停机风机误报）
    agg: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for r in data_rows:
        raw_k = r[key_col_idx] if key_col_idx < len(r) else None
        k = str(raw_k).strip() if raw_k is not None else ""
        if not k:
            continue
        rec = agg.get(k)
        if rec is None:
            rec = {"key": k, "group": key_col_name, "non_empty": 0, "non_zero": 0, "sample": "", "rows": 0}
            agg[k] = rec
            order.append(k)
        rec["rows"] += 1
        for ci in time_indices:
            if ci >= len(r):
                continue
            v = r[ci]
            if is_non_empty_cell(v):
                rec["non_empty"] += 1
                if not rec["sample"]:
                    rec["sample"] = _format_sample(v)
            if is_non_zero_cell(v):
                rec["non_zero"] += 1
                if not rec["sample"] or rec["sample"] in ("0", "0.0", "0.00"):
                    rec["sample"] = _format_sample(v)

    # 动态实体行特别多且列不是显式数据项列（如 实时出清断面 112 条动态线路），聚合成整体指标避免 100+ 噪声项
    is_explicit_metric_col = any(
        any(key_col_name == kw or kw in key_col_name for kw in tier)
        for tier in _METRIC_KEY_TIERS
    )
    if len(order) > 25 and not is_explicit_metric_col:
        total_ne = sum(agg[k]["non_empty"] for k in order)
        total_nz = sum(agg[k]["non_zero"] for k in order)
        first_sample = next((agg[k]["sample"] for k in order if agg[k]["sample"]), "")
        return (
            [{
                "key": f"{key_col_name or '明细行'}（共 {len(order)} 项）",
                "group": key_col_name,
                "non_empty": total_ne,
                "non_zero": total_nz,
                "sample": first_sample,
            }],
            len(data_rows),
            {"time_slots": len(time_indices), "key_col": key_col_name, "aggregated_entities": len(order)},
        )

    metrics = [
        {
            "key": agg[k]["key"],
            "group": agg[k]["group"],
            "non_empty": agg[k]["non_empty"],
            "non_zero": agg[k]["non_zero"],
            "sample": agg[k]["sample"],
        }
        for k in order
    ]
    return (
        metrics,
        len(data_rows),
        {"time_slots": len(time_indices), "key_col": key_col_name},
    )


def _extract_metrics_kv_blocks(
    rows: list[list[Any]],
    body_start: int = 2,
) -> tuple[list[dict[str, Any]], int, dict[str, Any]]:
    max_cols = max((len(r) for r in rows), default=0)
    # 沿第 0 行向前填充合并分组标题
    group_map: dict[int, str] = {}
    cur_group = ""
    if rows:
        for c in range(max_cols):
            if c < len(rows[0]) and is_non_empty_cell(rows[0][c]):
                cur_group = str(rows[0][c]).strip()
            group_map[c] = cur_group

    # 自适应确认正文起始行（防止手动选 kv_blocks 时 body_start 越界）
    if body_start >= len(rows):
        body_start = 1 if len(rows) > 1 else 0

    body_rows = rows[body_start:]
    metrics: list[dict[str, Any]] = []
    seen_keys: dict[str, int] = {}

    for r in body_rows:
        limit = len(r) + (len(r) % 2)
        for c in range(0, limit, 2):
            raw_lbl = r[c] if c < len(r) else None
            if not _is_label_text(raw_lbl):
                continue
            lbl = str(raw_lbl).strip()
            val = r[c + 1] if (c + 1) < len(r) else None
            grp = group_map.get(c, "")
            base_key = f"{grp} / {lbl}" if grp else lbl
            cnt = seen_keys.get(base_key, 0) + 1
            seen_keys[base_key] = cnt
            final_key = base_key if cnt == 1 else f"{base_key} #{cnt}"
            ne = 1 if is_non_empty_cell(val) else 0
            nz = 1 if is_non_zero_cell(val) else 0
            metrics.append({
                "key": final_key,
                "group": grp,
                "non_empty": ne,
                "non_zero": nz,
                "sample": _format_sample(val),
            })

    return (
        metrics,
        len(body_rows),
        {"body_start": body_start, "kv_pairs": len(metrics)},
    )


def analyze_xlsx_workbook(
    path: str | Path,
    *,
    rule: dict[str, Any] | None = None,
    include_details: bool = False,
    max_scan_rows: int = 2000,
) -> dict[str, Any]:
    """分析并体检一个 .xlsx 工作簿，返回标准状态与（可选）完整 Sheet/指标结构明细。"""
    import openpyxl

    p = Path(path)
    norm_rule = normalize_completeness_rule(rule)

    # 通过二进制文件流打开，兼容 .tmp 临时下载文件或实际为 xlsx 内容的 .xls 文件（绕开 openpyxl 扩展名校验）
    fp = p.open("rb")
    wb = None
    try:
        wb = openpyxl.load_workbook(fp, read_only=True, data_only=True)
        sheet_names = list(wb.sheetnames)
        if not sheet_names:
            return {
                "status": "empty",
                "summary": "工作簿无任何 Sheet",
                "inspect": [{"sheet": "工作簿", "status": "empty", "detail": "0 个 Sheet"}],
                **({"sheets_detail": [], "file_name": p.name, "file_path": str(p)} if include_details else {}),
            }

        inspect_rows: list[dict[str, str]] = []
        sheets_detail: list[dict[str, Any]] = []

        active_total = 0
        non_empty_data_sheets = 0
        empty_sheets = 0
        partial_sheets = 0
        ignored_sheets = 0
        optional_empty_sheets = 0

        for sname in sheet_names:
            ws = wb[sname]
            # 关键修复：Java POI / EasyExcel 导出的 xlsx 常含错误 <dimension ref="A1:A1"/>，
            # read_only=True 不重置会截断到仅 1 行，把 5521 行正常文件误判为 0 行空表！
            ws.reset_dimensions()

            rows: list[list[Any]] = []
            truncated = False
            for r_idx, raw_row in enumerate(ws.iter_rows(values_only=True)):
                if r_idx >= max_scan_rows:
                    truncated = True
                    break
                trimmed = _trim_row(raw_row)
                if trimmed:
                    rows.append(trimmed)

            norm_name = normalize_sheet_name(sname)
            s_rule, matched_pattern = _match_sheet_rule(sname, norm_name, norm_rule)
            mode = s_rule["mode"]

            auto_layout, layout_meta = _detect_sheet_layout(rows)
            configured_layout = s_rule["layout"]
            eff_layout = auto_layout if configured_layout == "auto" else configured_layout

            # 提取该 Sheet 的全部指标项
            if not rows:
                extracted_metrics: list[dict[str, Any]] = []
                data_rows_count = 0
                extra_meta: dict[str, Any] = {}
            elif eff_layout == "single_col":
                extracted_metrics, data_rows_count, extra_meta = _extract_metrics_single_col(rows)
            elif eff_layout == "kv_blocks":
                bs = int(layout_meta.get("body_start", 2))
                extracted_metrics, data_rows_count, extra_meta = _extract_metrics_kv_blocks(rows, body_start=bs)
            elif eff_layout == "time_matrix_rows":
                extracted_metrics, data_rows_count, extra_meta = _extract_metrics_time_matrix(
                    rows,
                    hint_time_indices=layout_meta.get("time_indices"),
                )
            else:
                extracted_metrics, data_rows_count, extra_meta = _extract_metrics_table_cols(rows)

            allow_zero_default = (
                s_rule["allow_zero_default"]
                if s_rule["allow_zero_default"] is not None
                else (eff_layout == "kv_blocks")
            )
            metric_mode = s_rule["metric_mode"]
            req_set = set(s_rule["required_metrics"])
            ign_set = set(s_rule["ignore_metrics"])
            az_set = set(s_rule["allow_zero_metrics"])

            # 标注每个指标的原始数据态、规则策略与最终判定
            annotated_metrics: list[dict[str, Any]] = []
            found_keys: set[str] = set()
            for m in extracted_metrics:
                k = m["key"]
                found_keys.add(k)
                raw_state = "ok" if m["non_zero"] > 0 else ("zero" if m["non_empty"] > 0 else "empty")
                if metric_mode == "require_only" and req_set:
                    if k not in req_set:
                        policy = "ignore"
                    elif k in az_set or allow_zero_default:
                        policy = "allow_zero"
                    else:
                        policy = "check"
                else:
                    if k in ign_set:
                        policy = "ignore"
                    elif k in az_set or allow_zero_default:
                        policy = "allow_zero"
                    else:
                        policy = "check"

                if policy == "ignore":
                    passed = True
                elif policy == "allow_zero":
                    passed = m["non_empty"] > 0
                else:
                    passed = m["non_zero"] > 0

                annotated_metrics.append({
                    **m,
                    "raw_state": raw_state,
                    "policy": policy,
                    "passed": passed,
                })

            # 白名单模式：若某个必检指标压根没出现在文件里（如实时行/列整个缺失），也标记为缺失！
            if metric_mode == "require_only" and req_set and data_rows_count > 0:
                for rk in s_rule["required_metrics"]:
                    if rk not in found_keys:
                        annotated_metrics.append({
                            "key": rk,
                            "group": "",
                            "non_empty": 0,
                            "non_zero": 0,
                            "sample": "",
                            "raw_state": "missing",
                            "policy": "allow_zero" if (rk in az_set or allow_zero_default) else "check",
                            "passed": False,
                        })

            # 判定单个 Sheet 状态
            if mode == "ignore":
                ignored_sheets += 1
                sheet_status = "ignored"
                detail_text = f"已按规则忽略（{data_rows_count} 行）"
            else:
                active_total += 1
                if data_rows_count == 0:
                    if mode == "optional":
                        optional_empty_sheets += 1
                        sheet_status = "ok"
                        detail_text = "事件型 Sheet，当前 0 行（规则放过）"
                    else:
                        empty_sheets += 1
                        sheet_status = "empty"
                        detail_text = "仅含表头，0 行数据"
                else:
                    checked = [m for m in annotated_metrics if m["policy"] != "ignore"]
                    passed_list = [m for m in checked if m["passed"]]
                    failed_list = [m for m in checked if not m["passed"]]
                    if not checked:
                        non_empty_data_sheets += 1
                        sheet_status = "ok"
                        detail_text = f"{data_rows_count} 行数据（全部指标项已忽略）"
                    elif not passed_list:
                        empty_sheets += 1
                        sheet_status = "empty"
                        shown = "、".join(m["key"] for m in failed_list[:4]) + (" 等" if len(failed_list) > 4 else "")
                        detail_text = f"{data_rows_count} 行骨架存在，但必检指标全空/全 0：{shown}"
                    elif failed_list:
                        non_empty_data_sheets += 1
                        partial_sheets += 1
                        sheet_status = "partial"
                        shown = "、".join(m["key"] for m in failed_list[:4]) + (" 等" if len(failed_list) > 4 else "")
                        detail_text = f"{len(passed_list)}/{len(checked)} 项有效；空/全0：{shown}"
                    else:
                        non_empty_data_sheets += 1
                        sheet_status = "ok"
                        suffix = "+" if truncated else ""
                        detail_text = f"{data_rows_count}{suffix} 行有效数据，{len(checked)} 项指标完整"

            # inspect_rows 保持精简，但优先保留异常 Sheet，方便悬浮提示直接展示问题原因
            inspect_rows.append({
                "sheet": sname,
                "status": "ok" if sheet_status == "ignored" else ("empty" if sheet_status in ("empty", "partial") else "ok"),
                "sheet_status": sheet_status,
                "detail": detail_text,
            })

            if include_details:
                sheets_detail.append({
                    "name": sname,
                    "normalized_name": norm_name,
                    "matched_pattern": matched_pattern,
                    "mode": mode,
                    "auto_layout": auto_layout,
                    "layout": eff_layout,
                    "configured_layout": configured_layout,
                    "allow_zero_default": allow_zero_default,
                    "metric_mode": metric_mode,
                    "data_rows": data_rows_count,
                    "truncated": truncated,
                    "status": sheet_status,
                    "detail": detail_text,
                    "metrics": annotated_metrics,
                    "meta": extra_meta,
                })

        # 异常 Sheet 优先排在 inspect 列表前面，避免 23 个 Sheet 时异常项被截断在 12 条之外
        bad_first = [r for r in inspect_rows if r.get("sheet_status") in ("empty", "partial")]
        good_rest = [r for r in inspect_rows if r.get("sheet_status") not in ("empty", "partial")]
        ordered_inspect = [
            {"sheet": r["sheet"], "status": r["status"], "detail": r["detail"]}
            for r in (bad_first + good_rest)[:16]
        ]

        # 汇总整个工作簿的最终状态
        if active_total == 0:
            overall_status = "ok"
            overall_summary = f"全部 {ignored_sheets} 个 Sheet 已按规则忽略"
        elif empty_sheets == 0 and partial_sheets == 0:
            overall_status = "ok"
            overall_summary = ""
        elif non_empty_data_sheets == 0 and optional_empty_sheets == 0:
            overall_status = "empty"
            overall_summary = f"{empty_sheets}/{active_total} 个必检 Sheet 为空或全 0"
        elif non_empty_data_sheets == 0 and empty_sheets > 0:
            overall_status = "empty"
            overall_summary = f"{empty_sheets} 个必检 Sheet 为空或全 0"
        else:
            overall_status = "partial"
            parts: list[str] = []
            if empty_sheets:
                parts.append(f"{empty_sheets}/{active_total} 个 Sheet 为空")
            if partial_sheets:
                parts.append(f"{partial_sheets} 个 Sheet 存在空/全0指标")
            overall_summary = "，".join(parts)

        out: dict[str, Any] = {
            "status": overall_status,
            "summary": overall_summary,
            "inspect": ordered_inspect,
        }
        if include_details:
            out.update({
                "file_name": p.name,
                "file_path": str(p),
                "total_sheets": len(sheet_names),
                "active_sheets": active_total,
                "ignored_sheets": ignored_sheets,
                "optional_empty_sheets": optional_empty_sheets,
                "empty_sheets": empty_sheets,
                "partial_sheets": partial_sheets,
                "sheets_detail": sheets_detail,
            })
        return out
    finally:
        if wb is not None:
            wb.close()
        fp.close()
