"""内置「公有 / 私有」全量填满任务与缺口驱动补采规划。

职责：
1. 保证 SQLite 中始终内置两条核心任务：
   - ``builtin_public``（公有）：维护全部公有指标，任一可用站即止，默认保留 30 天。
   - ``builtin_private``（私有）：维护全部场站私有指标，全场站轮询，默认保留 60 天。
2. 按本地保留天数扫描磁盘实际落盘与完整度（复用 ``overview_matrix`` 体检逻辑），
   筛出所有 ``miss`` / ``empty`` / ``partial`` 缺口格子，供定时多时段回刷或手动一键补齐，
   已完整到位的日期/场站直接跳过，做到保留期内全量数据自动填满。
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from typing import Any

import yaml

from spider_gd.core.dates import normalize_indicator_windows, read_date_profile
from spider_gd.core.excel_completeness import seed_builtin_completeness_rules
from spider_gd.core.overview_matrix import _shift_month, build_overview_matrix
from spider_gd.core.runtime_ops import RuntimeOpsConfig, check_maintenance_window, load_runtime_ops_config
from spider_gd.core.station_profile import parse_station_profiles
from spider_gd.core.ukey_plan import configured_ukey_ids
from spider_gd.core.workflow_outputs import OutputSpec, workflow_outputs

BUILTIN_PUBLIC_ID = "builtin_public"
BUILTIN_PRIVATE_ID = "builtin_private"
BUILTIN_TASK_IDS = frozenset({BUILTIN_PUBLIC_ID, BUILTIN_PRIVATE_ID})

DEFAULT_PUBLIC_PATH_TEMPLATE = "公有/{指标}/{YYYYMM}"
DEFAULT_PRIVATE_PATH_TEMPLATE = "私有/{场站}/{指标}/{YYYYMM}"
_LEGACY_PUBLIC_TEMPLATES = frozenset({"公有数据/{YYYY-MM}"})
_LEGACY_PRIVATE_TEMPLATES = frozenset({"私有数据/{YYYY-MM}", "私有数据/{SSID}/{YYYY-MM}"})

DEFAULT_PUBLIC_RETENTION_DAYS = 30
DEFAULT_PRIVATE_RETENTION_DAYS = 60
DEFAULT_PUBLIC_TIME = "09:15"
DEFAULT_PRIVATE_TIME = "09:30"
DEFAULT_PUBLIC_RETRY_TIMES = ["11:30", "15:00", "18:30", "21:30"]
DEFAULT_PRIVATE_RETRY_TIMES = ["12:00", "15:30", "19:00", "22:00"]

_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
_PRIVATE_KEYWORDS = ("场站", "私有", "现货组", "结算单", "日清结果", "private", "station")


def normalize_retry_times(raw: Any, primary_time: str = "") -> list[str]:
    """规范化补缺重试时间点列表为去重排序后的 ``HH:MM`` 字符串数组。"""
    items: list[str] = []
    if isinstance(raw, str):
        text = raw.strip()
        if text.startswith("["):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    items = [str(x).strip() for x in parsed]
            except Exception:
                items = []
        if not items and text:
            items = [p.strip() for p in re.split(r"[,，;\s]+", text) if p.strip()]
    elif isinstance(raw, (list, tuple, set)):
        items = [str(x).strip() for x in raw if str(x).strip()]

    primary_norm = _normalize_hhmm(primary_time)
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        norm = _normalize_hhmm(item)
        if not norm or norm == primary_norm or norm in seen:
            continue
        seen.add(norm)
        out.append(norm)
    out.sort()
    return out


def _normalize_hhmm(raw: str) -> str:
    m = _TIME_RE.match(str(raw or "").strip())
    if not m:
        return ""
    hh, mm = int(m.group(1)), int(m.group(2))
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return ""
    return f"{hh:02d}:{mm:02d}"


def _is_login_workflow(wf: dict[str, Any]) -> bool:
    wf_type = str(wf.get("type") or "").strip().lower()
    if wf_type == "login":
        return True
    for key in ("id", "name"):
        val = str(wf.get(key) or "").strip().lower()
        if val in {"login", "登录"} or val.startswith(("login_", "login-", "登录")):
            return True
    return False


def classify_workflow_role(
    wf: dict[str, Any],
    group_names: dict[str, str] | None = None,
) -> str | None:
    """判定单个工作流属于 ``public``、``private`` 还是登录流程（返回 None）。"""
    if _is_login_workflow(wf):
        return None

    yaml_text = str(wf.get("yaml_text") or "")
    if yaml_text.strip():
        try:
            parsed = yaml.safe_load(yaml_text) or {}
        except Exception:
            parsed = {}
        if isinstance(parsed, dict):
            if str(parsed.get("type") or "").strip().lower() == "login":
                return None
            if parsed.get("requires_station") is True:
                return "private"
            explicit = str(parsed.get("scope") or parsed.get("category") or parsed.get("data_scope") or "").strip().lower()
            if explicit in {"public", "公有"}:
                return "public"
            if explicit in {"private", "私有", "station", "场站"} or any(kw in explicit for kw in _PRIVATE_KEYWORDS):
                return "private"

    wf_id = str(wf.get("id") or "").strip()
    name = str(wf.get("name") or "").strip()
    group_id = str(wf.get("group_id") or "").strip()
    group_label = (group_names or {}).get(group_id, "")
    haystack = f"{group_label} {wf_id} {name}".lower()
    if any(kw in haystack for kw in _PRIVATE_KEYWORDS):
        return "private"
    return "public"


def _sanitize_structure_folder(name: str) -> str:
    """把指标名或输出名清洗成单级存储结构文件夹名（不含斜杠与方括号）。"""
    text = str(name or "").strip()
    text = text.replace("/", "-").replace("\\", "-").replace("[", "（").replace("]", "）")
    text = re.sub(r'[<>:"|?*]', "_", text).strip(" .")
    return text or "未命名"


def build_builtin_path_structure(
    role: str,
    indicators: list[str],
    date_kinds: dict[str, str] | None = None,
    outputs_by_indicator: dict[str, list[OutputSpec]] | None = None,
) -> str:
    """按「一目录一类文件 + 日/月维度」为内置「公有 / 私有」任务生成标准 YAML 存储结构树。

    - 单输出指标：
      - 日/周维度：``公有/{指标}/{YYYYMM}/[指标]``、``私有/{场站}/{指标}/{YYYYMM}/[指标]``
      - 月维度：``公有/{指标}/[指标]``、``私有/{场站}/{指标}/[指标]``
    - 多输出指标（如一个流程里导出 5 个不同报表）：
      - 每个输出拆成独立平级文件夹（``公有/{输出名}/{YYYYMM}/[指标::输出key]``），
        严格保证一个文件夹下只有一种文件。
    """
    clean_inds = [str(x).strip() for x in indicators if str(x).strip()]
    if not clean_inds:
        return ""
    kinds = date_kinds or {}
    out_map = outputs_by_indicator or {}
    lines: list[str] = []
    if role == "private":
        lines.append("- 私有")
        lines.append("  - {场站}")
        base_indent = "    "
    else:
        lines.append("- 公有")
        base_indent = "  "

    used_folders: set[str] = set()

    def _claim_folder(preferred: str, fallback_prefix: str) -> str:
        folder = _sanitize_structure_folder(preferred)
        if folder not in used_folders:
            used_folders.add(folder)
            return folder
        alt = _sanitize_structure_folder(f"{fallback_prefix}-{preferred}")
        if alt not in used_folders:
            used_folders.add(alt)
            return alt
        idx = 2
        while f"{alt}_{idx}" in used_folders:
            idx += 1
        final = f"{alt}_{idx}"
        used_folders.add(final)
        return final

    for ind in clean_inds:
        is_month = str(kinds.get(ind) or "day").strip().lower() == "month"
        specs = out_map.get(ind) or []
        if len(specs) > 1:
            for spec in specs:
                label = str(spec.label or spec.key or ind).strip()
                folder = _claim_folder(label, ind)
                tag = f"{ind}::{spec.key}" if spec.key else ind
                lines.append(f"{base_indent}- {folder}")
                if is_month:
                    lines.append(f"{base_indent}  - [{tag}]")
                else:
                    lines.append(f"{base_indent}  - {{YYYYMM}}")
                    lines.append(f"{base_indent}    - [{tag}]")
        else:
            folder = _claim_folder(ind, role)
            lines.append(f"{base_indent}- {folder}")
            if is_month:
                lines.append(f"{base_indent}  - [{ind}]")
            else:
                lines.append(f"{base_indent}  - {{YYYYMM}}")
                lines.append(f"{base_indent}    - [{ind}]")
    return "\n".join(lines)


def _collect_workflows_by_role(
    state_store: Any,
) -> tuple[str, list[str], list[str], dict[str, str], dict[str, list[OutputSpec]]]:
    """从 SQLite 工作流表中分拣默认登录流程、公有/私有指标列表、日期维度及多输出清单。"""
    wf_rows = state_store.list_workflow_configs() if hasattr(state_store, "list_workflow_configs") else []
    groups = state_store.list_workflow_groups() if hasattr(state_store, "list_workflow_groups") else []
    group_names = {str(g.get("id") or ""): str(g.get("name") or "") for g in groups}

    default_login = ""
    public_inds: list[str] = []
    private_inds: list[str] = []
    date_kinds: dict[str, str] = {}
    outputs_by_indicator: dict[str, list[OutputSpec]] = {}
    for wf in wf_rows:
        wf_id = str(wf.get("id") or wf.get("name") or "").strip()
        if not wf_id:
            continue
        if _is_login_workflow(wf):
            if not default_login:
                default_login = wf_id
            continue
        parsed: dict[str, Any] = {}
        yaml_text = str(wf.get("yaml_text") or "")
        if yaml_text.strip():
            try:
                loaded = yaml.safe_load(yaml_text)
                if isinstance(loaded, dict):
                    parsed = loaded
            except Exception:
                parsed = {}
        prof = read_date_profile(parsed)
        date_kinds[wf_id] = str(prof.get("kind") or "day").strip().lower()
        if parsed:
            with_outputs = workflow_outputs(parsed, wf_id)
            if with_outputs:
                outputs_by_indicator[wf_id] = with_outputs
        role = classify_workflow_role(wf, group_names)
        if role == "private":
            private_inds.append(wf_id)
        elif role == "public":
            public_inds.append(wf_id)
    return default_login, public_inds, private_inds, date_kinds, outputs_by_indicator


def ensure_builtin_tasks(state_store: Any) -> list[dict[str, Any]]:
    """幂等初始化并同步内置「公有」和「私有」全量填满任务。"""
    if not hasattr(state_store, "save_task_config") or not hasattr(state_store, "get_task_config"):
        return []

    default_login, public_inds, private_inds, date_kinds, outputs_by_indicator = (
        _collect_workflows_by_role(state_store)
    )
    pub_structure = build_builtin_path_structure(
        "public", public_inds, date_kinds, outputs_by_indicator,
    )
    pri_structure = build_builtin_path_structure(
        "private", private_inds, date_kinds, outputs_by_indicator,
    )
    specs = [
        {
            "id": BUILTIN_PUBLIC_ID,
            "name": "公有",
            "builtin_role": "public",
            "login": default_login,
            "indicators": public_inds,
            "repeat": "daily",
            "time": DEFAULT_PUBLIC_TIME,
            "retry_times": list(DEFAULT_PUBLIC_RETRY_TIMES),
            "retention_days": DEFAULT_PUBLIC_RETENTION_DAYS,
            "auto_fill_gaps": True,
            "sync_all_indicators": True,
            "station_mode": "any_one",
            "ukey_station_ids": [],
            "path_template": DEFAULT_PUBLIC_PATH_TEMPLATE,
            "path_structure": pub_structure,
            "backfill_days": 1,
            "cover_days": 0,
            "indicator_retry": 3,
            "enabled": True,
            "remark": "系统内置 · 自动填满保留期内全部公有指标数据（缺失/空表换时段重试）",
        },
        {
            "id": BUILTIN_PRIVATE_ID,
            "name": "私有",
            "builtin_role": "private",
            "login": default_login,
            "indicators": private_inds,
            "repeat": "daily",
            "time": DEFAULT_PRIVATE_TIME,
            "retry_times": list(DEFAULT_PRIVATE_RETRY_TIMES),
            "retention_days": DEFAULT_PRIVATE_RETENTION_DAYS,
            "auto_fill_gaps": True,
            "sync_all_indicators": True,
            "station_mode": "all",
            "ukey_station_ids": [],
            "path_template": DEFAULT_PRIVATE_PATH_TEMPLATE,
            "path_structure": pri_structure,
            "backfill_days": 1,
            "cover_days": 0,
            "indicator_retry": 3,
            "enabled": True,
            "remark": "系统内置 · 自动填满保留期内全场站全部私有指标数据（缺失/空表换时段重试）",
        },
    ]

    ensured: list[dict[str, Any]] = []
    for spec in specs:
        existing = state_store.get_task_config(spec["id"])
        if existing is None:
            state_store.save_task_config(spec)
            saved = state_store.get_task_config(spec["id"]) or spec
            ensured.append(saved)
            continue

        # 已存在：仅在开启「自动维护全部指标」且有新增工作流，或缺少内置元数据/默认登录时轻量同步
        updated = dict(existing)
        dirty = False
        if updated.get("builtin_role") != spec["builtin_role"]:
            updated["builtin_role"] = spec["builtin_role"]
            dirty = True
        cur_tpl = str(updated.get("path_template") or "").strip()
        if spec["id"] == BUILTIN_PUBLIC_ID and cur_tpl in _LEGACY_PUBLIC_TEMPLATES:
            updated["path_template"] = DEFAULT_PUBLIC_PATH_TEMPLATE
            dirty = True
        if spec["id"] == BUILTIN_PRIVATE_ID and cur_tpl in _LEGACY_PRIVATE_TEMPLATES:
            updated["path_template"] = DEFAULT_PRIVATE_PATH_TEMPLATE
            dirty = True
        if not updated.get("login") and default_login:
            updated["login"] = default_login
            dirty = True
        prev_inds = [str(x).strip() for x in (updated.get("indicators") or []) if str(x).strip()]
        inds_changed = False
        if bool(updated.get("sync_all_indicators")):
            role_inds = spec["indicators"]
            # 过滤已删除的工作流并补入新增工作流
            valid_role_set = set(role_inds)
            merged_inds = [ind for ind in prev_inds if ind in valid_role_set]
            for ind in role_inds:
                if ind not in merged_inds:
                    merged_inds.append(ind)
            if merged_inds != prev_inds:
                updated["indicators"] = merged_inds
                inds_changed = True
                dirty = True
        cur_struct = str(updated.get("path_structure") or "").strip()
        final_inds = [str(x).strip() for x in (updated.get("indicators") or []) if str(x).strip()]
        if not cur_struct:
            generated = build_builtin_path_structure(
                spec["builtin_role"], final_inds, date_kinds, outputs_by_indicator,
            )
            if generated:
                updated["path_structure"] = generated
                dirty = True
        elif bool(updated.get("sync_all_indicators")):
            # 仅当：
            # 1) 指标集合确实发生增删，且原结构仍是系统自动生成形态；或
            # 2) 原结构是旧版（未拆多输出）自动生成形态需要升级
            # 才同步刷新，避免用户解锁手工自定义 path_structure 后被下次轮询静默覆写。
            generated = build_builtin_path_structure(
                spec["builtin_role"], final_inds, date_kinds, outputs_by_indicator,
            )
            prev_auto_multi = build_builtin_path_structure(
                spec["builtin_role"], prev_inds, date_kinds, outputs_by_indicator,
            )
            prev_auto_legacy = build_builtin_path_structure(
                spec["builtin_role"], prev_inds, date_kinds, None,
            )
            cur_auto_legacy = build_builtin_path_structure(
                spec["builtin_role"], final_inds, date_kinds, None,
            )
            is_auto_managed = cur_struct in {prev_auto_multi, prev_auto_legacy, cur_auto_legacy}
            if generated and generated != cur_struct and (
                is_auto_managed or (inds_changed and cur_struct.startswith(("- 私有" if spec["builtin_role"] == "private" else "- 公有")))
            ):
                updated["path_structure"] = generated
                dirty = True
        if dirty:
            state_store.save_task_config(updated)
            updated = state_store.get_task_config(spec["id"]) or updated
        ensured.append(updated)
    # 一次性为已知广东标准多 Sheet/恒空列指标预置内置体检规则（不覆盖用户修改或重置）
    seed_builtin_completeness_rules(state_store)
    return ensured


def plan_task_gap_fill(
    state_store: Any,
    task_cfg: dict[str, Any],
    *,
    default_download_dir: str = "",
    today: date | None = None,
) -> dict[str, Any]:
    """扫描任务保留期内的本地落盘完整度，产出精确的缺口补采计划。

    只把 ``miss`` / ``empty`` / ``partial`` 的日期或月份列入补采清单；
    已 ``ok`` 或未到水位线（``future``）的格子全部跳过。
    """
    today = today or date.today()
    role = str(task_cfg.get("builtin_role") or "").strip().lower()
    if not role:
        mode = str(task_cfg.get("station_mode") or "").strip().lower()
        role = "public" if mode == "any_one" or "公有" in str(task_cfg.get("name") or "") else "private"

    default_ret = DEFAULT_PUBLIC_RETENTION_DAYS if role == "public" else DEFAULT_PRIVATE_RETENTION_DAYS
    retention_days = int(task_cfg.get("retention_days") or 0)
    if retention_days <= 0:
        retention_days = default_ret
    retention_days = max(1, min(365, retention_days))

    indicators = [str(x).strip() for x in (task_cfg.get("indicators") or []) if str(x).strip()]
    if not indicators:
        return {
            "task_id": str(task_cfg.get("id") or ""),
            "role": role,
            "retention_days": retention_days,
            "start_date": (today - timedelta(days=retention_days - 1)).isoformat(),
            "end_date": today.isoformat(),
            "total_cells": 0,
            "ok_cells": 0,
            "missing_cells": 0,
            "incomplete_cells": 0,
            "total_gaps": 0,
            "fill_rate_pct": 100.0,
            "indicators_with_gaps": [],
            "indicator_dates": {},
            "indicator_months": {},
            "needed_station_ids": [],
            "scopes": [],
            "gap_preview": [],
        }

    # 计算该任务涉及的最大正偏移（如 D+2 日前预测），避免漏扫 D+1/D+2
    wf_map: dict[str, dict[str, Any]] = {}
    if hasattr(state_store, "list_workflow_configs"):
        for row in state_store.list_workflow_configs():
            wid = str(row.get("id") or "").strip()
            wname = str(row.get("name") or "").strip()
            if not wid and not wname:
                continue
            try:
                parsed = yaml.safe_load(row.get("yaml_text") or "") or {}
            except Exception:
                parsed = {}
            prof = read_date_profile(parsed)
            if wid:
                wf_map[wid] = prof
            if wname:
                wf_map[wname] = prof
    windows = normalize_indicator_windows(task_cfg.get("indicator_windows"))
    max_pos_lag = 0
    for ind in indicators:
        prof = wf_map.get(ind) or {"kind": "day", "end": -1}
        if str(prof.get("kind") or "day") == "month":
            continue
        win = windows.get(ind)
        lag = int(win[1]) if win else int(prof.get("end", -1))
        if lag > max_pos_lag:
            max_pos_lag = lag

    start_d = today - timedelta(days=retention_days - 1)
    end_d = today + timedelta(days=max_pos_lag)
    month_start = start_d.strftime("%Y-%m")
    month_end = end_d.strftime("%Y-%m")

    matrix = build_overview_matrix(
        state_store,
        default_download_dir=default_download_dir,
        start_date=start_d,
        end_date=end_d,
        month_start=month_start,
        month_end=month_end,
        today=today,
    )

    configured_ids = set(configured_ukey_ids(task_cfg))
    all_scopes = matrix.get("scopes") or []
    if role == "public":
        target_scopes = [sc for sc in all_scopes if sc.get("kind") == "public"]
    else:
        private_scopes = [sc for sc in all_scopes if sc.get("kind") == "private"]
        if configured_ids:
            target_scopes = [sc for sc in private_scopes if str(sc.get("id") or "") in configured_ids]
        else:
            target_scopes = private_scopes

    ops = load_runtime_ops_config(state_store)
    reverse_order = ops.gap_date_order != "asc"
    hot_days = ops.gap_hot_days
    max_hist_days = ops.gap_max_historical_days

    indicator_set = set(indicators)
    total_cells = 0
    ok_cells = 0
    missing_cells = 0
    incomplete_cells = 0
    no_data_cells = 0
    cooldown_skipped = 0
    t0_gaps = 0
    t1_gaps = 0
    t1_selected_total = 0
    t1_deferred_total = 0

    union_t0_dates: dict[str, set[str]] = {}
    union_t1_dates: dict[str, set[str]] = {}
    union_t0_months: dict[str, set[str]] = {}
    union_t1_months: dict[str, set[str]] = {}
    indicator_waterlines: dict[str, dict[str, Any]] = {}
    needed_station_ids: list[str] = []
    t0_station_ids: list[str] = []
    scope_summaries: list[dict[str, Any]] = []
    gap_preview: list[dict[str, Any]] = []

    for sc in target_scopes:
        sid = str(sc.get("id") or "")
        sname = str(sc.get("name") or sid)
        rows = (matrix.get("data") or {}).get(sid, {}).get("rows") or []
        sc_total = 0
        sc_ok = 0
        sc_miss = 0
        sc_incomplete = 0
        sc_t0_dates: dict[str, list[str]] = {}
        sc_t1_dates: dict[str, list[str]] = {}
        sc_t0_months: dict[str, list[str]] = {}
        sc_t1_months: dict[str, list[str]] = {}
        sc_has_t0 = False

        for row in rows:
            ind_id = str(row.get("id") or "")
            ind_name = str(row.get("name") or ind_id)
            if ind_id not in indicator_set:
                continue
            is_month = str(row.get("date_kind") or "day") == "month"
            lag = int(row.get("lag", -1))
            if is_month:
                c_y, c_m = _shift_month(today, lag)
                cutoff_str = f"{c_y:04d}-{c_m:02d}"
                hot_cutoff_str = cutoff_str
            else:
                cutoff_d = today + timedelta(days=lag)
                cutoff_str = cutoff_d.isoformat()
                # 按每个指标自身水位线（如 D-2 / D-1 / D+1）倒推近 N 天，确保延迟发布指标同样享有完整 T0 优先权
                hot_cutoff_str = (cutoff_d - timedelta(days=max(0, hot_days - 1))).isoformat()

            wl_entry = {
                "cutoff": cutoff_str,
                "hot_start": hot_cutoff_str,
                "lag": lag,
                "date_kind": "month" if is_month else "day",
            }
            indicator_waterlines[ind_id] = wl_entry
            if ind_name and ind_name != ind_id:
                indicator_waterlines.setdefault(ind_name, wl_entry)

            cells = row.get("cells") or {}
            # 仅统计保留窗口内的日期/月份
            periods = (
                [mk for mk in (matrix.get("months") or []) if month_start <= mk <= month_end]
                if is_month
                else list(matrix.get("dates") or [])
            )
            row_t0: list[str] = []
            row_t1: list[str] = []
            for period in periods:
                cell = cells.get(period)
                if not cell:
                    continue
                status = str(cell.get("status") or "")
                if status == "future":
                    continue
                if status == "no_data":
                    no_data_cells += 1
                    cooldown_skipped += 1
                    continue
                total_cells += 1
                sc_total += 1
                if status == "ok":
                    ok_cells += 1
                    sc_ok += 1
                    continue
                cd = cell.get("cooldown") or {}
                if cd.get("active"):
                    cooldown_skipped += 1
                    continue
                if status == "miss":
                    missing_cells += 1
                    sc_miss += 1
                else:
                    incomplete_cells += 1
                    sc_incomplete += 1

                is_hot = period >= hot_cutoff_str
                if is_hot:
                    t0_gaps += 1
                    row_t0.append(period)
                    sc_has_t0 = True
                else:
                    t1_gaps += 1
                    row_t1.append(period)

                if len(gap_preview) < 40:
                    gap_preview.append({
                        "scope_id": sid,
                        "scope_name": sname,
                        "indicator": ind_id,
                        "period": period,
                        "tier": "T0" if is_hot else "T1",
                        "status": status,
                        "summary": str(cell.get("summary") or ""),
                    })

            row_t0.sort(reverse=reverse_order)
            row_t1.sort(reverse=reverse_order)
            if not is_month and max_hist_days > 0 and len(row_t1) > max_hist_days:
                t1_deferred_total += len(row_t1) - max_hist_days
                row_t1_sel = row_t1[:max_hist_days]
            else:
                row_t1_sel = row_t1
            t1_selected_total += len(row_t1_sel)

            if is_month:
                if row_t0:
                    sc_t0_months[ind_id] = row_t0
                    union_t0_months.setdefault(ind_id, set()).update(row_t0)
                if row_t1_sel:
                    sc_t1_months[ind_id] = row_t1_sel
                    union_t1_months.setdefault(ind_id, set()).update(row_t1_sel)
            else:
                if row_t0:
                    sc_t0_dates[ind_id] = row_t0
                    union_t0_dates.setdefault(ind_id, set()).update(row_t0)
                if row_t1_sel:
                    sc_t1_dates[ind_id] = row_t1_sel
                    union_t1_dates.setdefault(ind_id, set()).update(row_t1_sel)

        sc_all_dates: dict[str, list[str]] = {}
        for k in set(sc_t0_dates) | set(sc_t1_dates):
            sc_all_dates[k] = list(sc_t0_dates.get(k, [])) + list(sc_t1_dates.get(k, []))
        sc_all_months: dict[str, list[str]] = {}
        for k in set(sc_t0_months) | set(sc_t1_months):
            sc_all_months[k] = list(sc_t0_months.get(k, [])) + list(sc_t1_months.get(k, []))

        sc_gaps = sc_miss + sc_incomplete
        if sc_gaps > 0 and sc.get("kind") == "private" and sid != "private_default":
            needed_station_ids.append(sid)
            if sc_has_t0:
                t0_station_ids.append(sid)
        scope_summaries.append({
            "scope_id": sid,
            "scope_name": sname,
            "total": sc_total,
            "ok": sc_ok,
            "miss": sc_miss,
            "incomplete": sc_incomplete,
            "gaps": sc_gaps,
            "has_t0": sc_has_t0,
            "indicator_dates": sc_all_dates,
            "indicator_months": sc_all_months,
            "t0_indicator_dates": sc_t0_dates,
            "t1_indicator_dates": sc_t1_dates,
            "t0_indicator_months": sc_t0_months,
            "t1_indicator_months": sc_t1_months,
        })

    # 合并跨站清单：T0 近期保鲜日期严格排在 T1 历史回填日期之前，且按 date_order（默认最新优先）排序
    t0_dates_out = {k: sorted(v, reverse=reverse_order) for k, v in union_t0_dates.items() if v}
    t1_dates_out = {k: sorted(v, reverse=reverse_order) for k, v in union_t1_dates.items() if v}
    t0_months_out = {k: sorted(v, reverse=reverse_order) for k, v in union_t0_months.items() if v}
    t1_months_out = {k: sorted(v, reverse=reverse_order) for k, v in union_t1_months.items() if v}

    final_dates: dict[str, list[str]] = {}
    for k in set(t0_dates_out) | set(t1_dates_out):
        merged = list(t0_dates_out.get(k, [])) + [d for d in t1_dates_out.get(k, []) if d not in t0_dates_out.get(k, [])]
        if merged:
            final_dates[k] = merged
    final_months: dict[str, list[str]] = {}
    for k in set(t0_months_out) | set(t1_months_out):
        merged_m = list(t0_months_out.get(k, [])) + [m for m in t1_months_out.get(k, []) if m not in t0_months_out.get(k, [])]
        if merged_m:
            final_months[k] = merged_m

    # 有 T0 缺口的指标优先排在前面，确保近期数据先到位
    t0_inds = [ind for ind in indicators if ind in t0_dates_out or ind in t0_months_out]
    t1_only_inds = [ind for ind in indicators if ind not in t0_inds and (ind in final_dates or ind in final_months)]
    inds_with_gaps = t0_inds + t1_only_inds

    # 私有任务存在 T0 缺口的场站优先排在前面
    if t0_station_ids:
        needed_station_ids = t0_station_ids + [s for s in needed_station_ids if s not in t0_station_ids]

    total_gaps = missing_cells + incomplete_cells
    fill_rate = 100.0 if total_cells == 0 else round((ok_cells * 100.0) / total_cells, 1)

    return {
        "task_id": str(task_cfg.get("id") or ""),
        "role": role,
        "retention_days": retention_days,
        "start_date": start_d.isoformat(),
        "end_date": end_d.isoformat(),
        "total_cells": total_cells,
        "ok_cells": ok_cells,
        "missing_cells": missing_cells,
        "incomplete_cells": incomplete_cells,
        "no_data_cells": no_data_cells,
        "cooldown_skipped": cooldown_skipped,
        "total_gaps": total_gaps,
        "t0_gaps": t0_gaps,
        "t1_gaps": t1_gaps,
        "t1_selected": t1_selected_total,
        "t1_deferred": t1_deferred_total,
        "hot_days": hot_days,
        "max_historical_days": max_hist_days,
        "max_run_minutes": ops.gap_max_run_minutes,
        "date_order": ops.gap_date_order,
        "fill_rate_pct": fill_rate,
        "indicators_with_gaps": inds_with_gaps,
        "indicator_dates": final_dates,
        "indicator_months": final_months,
        "t0_indicator_dates": t0_dates_out,
        "t1_indicator_dates": t1_dates_out,
        "t0_indicator_months": t0_months_out,
        "t1_indicator_months": t1_months_out,
        "indicator_waterlines": indicator_waterlines,
        "needed_station_ids": needed_station_ids,
        "scopes": scope_summaries,
        "gap_preview": gap_preview,
    }


def prepare_gap_fill_task_config(
    state_store: Any,
    task_cfg: dict[str, Any],
    *,
    default_download_dir: str = "",
    today: date | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """根据保留期缺口扫描结果，把任务配置收窄为本次只需补采的精确清单（T0 优先 + T1 倒序限额）。"""
    plan = plan_task_gap_fill(
        state_store,
        task_cfg,
        default_download_dir=default_download_dir,
        today=today,
    )
    prepared = dict(task_cfg)
    prepared["_gap_fill_plan"] = plan
    prepared["date_order"] = plan.get("date_order", "desc")
    prepared["max_run_minutes"] = plan.get("max_run_minutes", 60)
    prepared["indicator_waterlines"] = dict(plan.get("indicator_waterlines") or {})
    if plan["total_gaps"] <= 0:
        prepared["indicators"] = []
        prepared["indicator_dates"] = {}
        prepared["indicator_months"] = {}
        prepared["t0_indicator_dates"] = {}
        prepared["t1_indicator_dates"] = {}
        prepared["t0_indicator_months"] = {}
        prepared["t1_indicator_months"] = {}
        return prepared, plan

    prepared["indicators"] = list(plan["indicators_with_gaps"])
    prepared["indicator_dates"] = dict(plan["indicator_dates"])
    prepared["indicator_months"] = dict(plan["indicator_months"])
    prepared["t0_indicator_dates"] = dict(plan.get("t0_indicator_dates") or {})
    prepared["t1_indicator_dates"] = dict(plan.get("t1_indicator_dates") or {})
    prepared["t0_indicator_months"] = dict(plan.get("t0_indicator_months") or {})
    prepared["t1_indicator_months"] = dict(plan.get("t1_indicator_months") or {})

    # 私有任务若已配置场站档案，仅连接并爬取存在缺口的场站，且每站仅补自己的缺口日期/月份
    if plan["role"] == "private" and plan["needed_station_ids"]:
        station_dates: dict[str, dict[str, list[str]]] = {}
        station_months: dict[str, dict[str, list[str]]] = {}
        station_t0_dates: dict[str, dict[str, list[str]]] = {}
        station_t1_dates: dict[str, dict[str, list[str]]] = {}
        station_t0_months: dict[str, dict[str, list[str]]] = {}
        station_t1_months: dict[str, dict[str, list[str]]] = {}
        for sc in plan.get("scopes") or []:
            if int(sc.get("gaps") or 0) <= 0:
                continue
            sid = str(sc.get("scope_id") or "").strip()
            sname = str(sc.get("scope_name") or "").strip()
            sc_d = dict(sc.get("indicator_dates") or {})
            sc_m = dict(sc.get("indicator_months") or {})
            sc_t0_d = dict(sc.get("t0_indicator_dates") or {})
            sc_t1_d = dict(sc.get("t1_indicator_dates") or {})
            sc_t0_m = dict(sc.get("t0_indicator_months") or {})
            sc_t1_m = dict(sc.get("t1_indicator_months") or {})
            for key in (sid, sname):
                if not key:
                    continue
                if sc_d:
                    station_dates[key] = sc_d
                if sc_m:
                    station_months[key] = sc_m
                if sc_t0_d:
                    station_t0_dates[key] = sc_t0_d
                if sc_t1_d:
                    station_t1_dates[key] = sc_t1_d
                if sc_t0_m:
                    station_t0_months[key] = sc_t0_m
                if sc_t1_m:
                    station_t1_months[key] = sc_t1_m
        if station_dates:
            prepared["station_indicator_dates"] = station_dates
        if station_months:
            prepared["station_indicator_months"] = station_months
        if station_t0_dates:
            prepared["station_t0_indicator_dates"] = station_t0_dates
        if station_t1_dates:
            prepared["station_t1_indicator_dates"] = station_t1_dates
        if station_t0_months:
            prepared["station_t0_indicator_months"] = station_t0_months
        if station_t1_months:
            prepared["station_t1_indicator_months"] = station_t1_months

        raw_stations = ""
        getter = getattr(state_store, "get_setting", None)
        if callable(getter):
            raw_stations = str(getter("stationProfiles") or "")
        try:
            stations = parse_station_profiles(raw_stations)
        except Exception:
            stations = []
        if stations:
            prepared["ukey_station_ids"] = list(plan["needed_station_ids"])
            prepared["station_mode"] = "all"

    return prepared, plan


def _format_day_label(target_dt: datetime, now_dt: datetime) -> str:
    delta_days = (target_dt.date() - now_dt.date()).days
    if delta_days == 0:
        return "今天"
    if delta_days == 1:
        return "明天"
    if delta_days == 2:
        return "后天"
    return target_dt.strftime("%m-%d")


def _format_countdown(target_dt: datetime, now_dt: datetime) -> str:
    total_mins = int((target_dt - now_dt).total_seconds() // 60)
    if total_mins <= 0:
        return "即将执行"
    if total_mins < 60:
        return f"{total_mins}分钟后"
    hours, mins = divmod(total_mins, 60)
    if hours < 24:
        return f"{hours}小时{mins}分后" if mins else f"{hours}小时后"
    days, rem_hours = divmod(hours, 24)
    return f"{days}天{rem_hours}小时后" if rem_hours else f"{days}天后"


def compute_task_next_run(
    task_cfg: dict[str, Any],
    *,
    now: datetime | None = None,
    maintenance_cfg: RuntimeOpsConfig | None = None,
    total_gaps: int | None = None,
    scheduler_armed: bool = True,
    channel: str = "stable",
) -> dict[str, Any]:
    """计算任务的下一次真实有效自动执行时间、类型与倒计时。

    - 避开夜间维护静默时段（如 ``23:00-09:00``）。
    - 开启 ``auto_fill_gaps`` 且当前缺口为 0（已全满）时，今日剩余的补缺重试时段会自动跳过，
      下一次实际执行为下一次主调度（日常采集）。
    - 开启 ``auto_fill_gaps`` 且仍有缺口时，下一次执行为最近到来的主调度或补缺重试时段。
    """
    cur = (now or datetime.now()).replace(second=0, microsecond=0)
    enabled = bool(task_cfg.get("enabled", True))
    repeat = str(task_cfg.get("repeat") or "daily").strip().lower()
    raw_weekdays = task_cfg.get("weekdays") or []
    weekdays: set[int] = set()
    for wd in raw_weekdays:
        try:
            weekdays.add(int(wd) % 7)
        except Exception:
            continue

    primary_time = _normalize_hhmm(str(task_cfg.get("time") or ""))
    retry_times = normalize_retry_times(task_cfg.get("retry_times"), primary_time)
    auto_fill = bool(task_cfg.get("auto_fill_gaps", False))
    mw_label = (
        f"{maintenance_cfg.maintenance_window_start}-{maintenance_cfg.maintenance_window_end}"
        if maintenance_cfg and maintenance_cfg.maintenance_window_enabled
        else ""
    )

    base_info: dict[str, Any] = {
        "task_id": str(task_cfg.get("id") or ""),
        "task_name": str(task_cfg.get("name") or ""),
        "enabled": enabled,
        "scheduler_armed": bool(scheduler_armed),
        "channel": channel,
        "primary_time": primary_time,
        "retry_times": retry_times,
        "maintenance_window": mw_label,
        "next_run_at": "",
        "next_run_hhmm": "",
        "next_run_day_label": "",
        "next_run_kind": "disabled",
        "next_run_label": "已禁用",
        "countdown_text": "",
        "skipped_retry_slots": [],
    }
    if not scheduler_armed:
        base_info["enabled"] = False
        base_info["next_run_kind"] = "paused"
        base_info["next_run_label"] = "手动模式（自动定时已关）"
        return base_info
    if not enabled:
        return base_info

    # 按当前是否存在缺口决定候选时段：
    # - auto_fill 且已全满（total_gaps == 0）：今日剩余补缺重试时段会自动跳过，只看主调度时间
    # - 否则：主调度 + 全部补缺重试时段均参与竞选
    is_full = auto_fill and total_gaps is not None and total_gaps == 0
    candidate_slots: list[tuple[str, str]] = []
    if primary_time:
        candidate_slots.append((primary_time, "daily"))
    if not is_full:
        for rt in retry_times:
            candidate_slots.append((rt, "gap_retry"))

    if not candidate_slots:
        base_info["next_run_kind"] = "unscheduled"
        base_info["next_run_label"] = "未设置执行时间"
        return base_info

    def _in_maintenance(dt: datetime) -> bool:
        if maintenance_cfg is None or not maintenance_cfg.maintenance_window_enabled:
            return False
        return bool(check_maintenance_window(maintenance_cfg, now=dt, include_lead=False).get("in_window"))

    # 若今日已全满，收集今日后续被自动跳过的补缺重试时段，供前端悬停说明
    if is_full:
        skipped_today: list[str] = []
        for rt in retry_times:
            hh, mm = int(rt[:2]), int(rt[3:])
            cand = cur.replace(hour=hh, minute=mm)
            if cand > cur and not _in_maintenance(cand):
                skipped_today.append(rt)
        base_info["skipped_retry_slots"] = skipped_today

    earliest: tuple[datetime, str] | None = None
    for day_offset in range(0, 15):
        day_dt = cur + timedelta(days=day_offset)
        if repeat == "weekly":
            js_wd = (day_dt.weekday() + 1) % 7
            if not weekdays or js_wd not in weekdays:
                continue
        for hhmm, kind in candidate_slots:
            hh, mm = int(hhmm[:2]), int(hhmm[3:])
            cand = day_dt.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if cand <= cur:
                continue
            if _in_maintenance(cand):
                continue
            if earliest is None or cand < earliest[0]:
                earliest = (cand, kind)

    if earliest is None:
        base_info["next_run_kind"] = "blocked_by_maintenance"
        base_info["next_run_label"] = f"计划时间均落在维护静默窗（{mw_label}）内" if mw_label else "无可用执行时段"
        return base_info

    next_dt, kind = earliest
    day_label = _format_day_label(next_dt, cur)
    hhmm = next_dt.strftime("%H:%M")
    countdown = _format_countdown(next_dt, cur)
    if auto_fill:
        if total_gaps is not None and total_gaps > 0:
            action_text = "自动补缺"
            if kind == "daily":
                kind = "daily_fill"
        else:
            action_text = "日常采集"
    else:
        action_text = "定时采集"

    base_info.update(
        {
            "next_run_at": next_dt.strftime("%Y-%m-%d %H:%M"),
            "next_run_hhmm": hhmm,
            "next_run_day_label": day_label,
            "next_run_kind": kind,
            "next_run_label": f"{day_label} {hhmm} {action_text}",
            "countdown_text": countdown,
        }
    )
    return base_info

