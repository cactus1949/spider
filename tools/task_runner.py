"""任务执行器：登录一次 → 顺序执行多个指标工作流（共享浏览器，避免反复重开）。

任务 YAML 格式:
    name: "日常采集"
    login: 系统登录
    stop_on_error: true
    indicators:
      - spot_price
      - disclosure
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import re as _re
import sys
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path

import yaml
from loguru import logger

_TOOLS_DIR = Path(__file__).resolve().parent
_WORKFLOWS_DIR = _TOOLS_DIR.parent / "workflows"

if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from spider_gd.config.user_home import validate_write_path
from spider_gd.core.dates import (
    apply_date_profile,
    day_loop_output_keys,
    expand_d_window,
    expand_m_window,
    expand_w_window,
    is_month_workflow,
    normalize_indicator_dates,
    normalize_indicator_months,
    normalize_indicator_windows,
    normalize_output_dates,
    normalize_target_dates,
    normalize_target_months,
    read_date_profile,
    read_output_windows,
)
from spider_gd.core.workflow_outputs import workflow_outputs
from workflow_runner import (
    WorkflowExecutionError,
    WorkflowPaused,
    WorkflowRunner,
    plan_download_files,
)


# A proof-local, read-only DOM watch. The nonce is not business state or storage.
# Dirtiness is scoped to the identity element: benign dashboard churn (clocks,
# polling widgets) elsewhere on the page must not block recovery, while any edit
# on the identity subtree — including change-and-revert and node replacement —
# stays fail closed. Navigation invalidation is handled by Python listeners.
_STATION_AUTH_PROOF_JS = r"""({op, token, selector}) => {
  if (op === 'station_auth_stop') {
    const proof = globalThis[token];
    if (proof) proof.observer.disconnect();
    delete globalThis[token];
    return true;
  }
  if (op === 'station_auth_watch') {
    const report = console.debug.bind(console);
    const proof = {dirty: false};
    const mark = () => {
      if (!proof.dirty) { proof.dirty = true; report(token); }
    };
    proof.mark = mark;
    const query = () => {
      try { return selector ? document.querySelector(selector) : null; }
      catch (_err) { return null; }
    };
    const within = (node, root) => !!node && !!root
      && (node === root || root.contains(node));
    // A record dirties only if it edits the identity subtree, or adds/removes
    // the identity node (or an ancestor carrying it). Re-query the selector so
    // a removed-then-restored identity is still caught via the captured node.
    const hits = (record, roots) => {
      for (const root of roots) {
        if (!root) continue;
        if (within(record.target, root)) return true;
        // Scan add/remove lists unconditionally: a detached identity is no
        // longer contained by its old ancestor, but its removal must dirty.
        for (const list of [record.addedNodes, record.removedNodes]) {
          if (!list) continue;
          for (const node of list) {
            if (within(node, root) || (node && node.contains && node.contains(root))) {
              return true;
            }
          }
        }
      }
      return false;
    };
    proof.node = query();
    proof.filter = (records) => {
      if (!selector) return records.length > 0;  // no identity scope: fail closed
      const roots = [proof.node, query()];
      // querySelector is CSS-only and cannot pierce shadow DOM: a Playwright
      // text=/xpath= selector or shadow-root identity leaves both roots null.
      // A blind proof must fail closed, never report clean while check_auth's
      // locator still sees (and could be fooled by) the identity.
      if (!roots[0] && !roots[1]) return true;
      for (const record of records) {
        if (hits(record, roots)) return true;
      }
      return false;
    };
    proof.observer = new MutationObserver((records) => {
      if (proof.filter(records)) mark();
    });
    proof.observer.observe(document, {
      subtree: true, childList: true, characterData: true, attributes: true,
    });
    globalThis[token] = proof;
    return true;
  }
  const proof = globalThis[token];
  if (!proof) return false;
  if (proof.filter(proof.observer.takeRecords())) proof.mark();
  return !proof.dirty;
}"""

# Bounded teardown: a wedged renderer must not hold the hardware lease forever.
_AUTH_PROOF_EVAL_TIMEOUT = 5.0
_AUTH_PROOF_CLEANUP_DEADLINE = 15.0


def _sanitize_name(name: str) -> str:
    return _re.sub(r"[^\w\-.]", "_", name)


def _coerce_int(value, default: int = 0, minimum: int = 0, maximum: int | None = None) -> int:
    try:
        parsed = int(value)
    except Exception:
        parsed = default
    parsed = max(minimum, parsed)
    if maximum is not None:
        parsed = min(maximum, parsed)
    return parsed


def _coerce_date(value: str | date | None) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def output_slot_dirs(
    before: dict, after: dict, key_dirs: dict, indicator: str = "",
) -> dict:
    """存储结构按输出 key 配目录，运行时按步骤位置查；日期改写会挤动步骤，按输出顺序对齐。

    按导出另配的日期也用它从 key 换到步骤位置。
    """
    return {
        current.slot: key_dirs[original.key]
        for original, current in zip(
            workflow_outputs(before, indicator), workflow_outputs(after, indicator),
        )
        if original.key in key_dirs
    }


def plan_task_target_dates(
    *,
    backfill_days: int = 1,
    cover_days: int = 0,
    reference_date: str | date | None = None,
) -> list[date]:
    """Expand task window into business target dates.

    默认值 ``向前 1 天 / 向后 0 天`` 对应“只跑昨天”，与现有工作流中
    大量 ``pick_date: yesterday`` 的业务含义保持一致。
    """
    today = _coerce_date(reference_date) or date.today()
    before = _coerce_int(backfill_days, 1, 0, 365)
    after = _coerce_int(cover_days, 0, 0, 365)

    offsets: list[int] = []
    if before > 0:
        offsets.extend(range(-before, 0))
    if after > 0:
        offsets.extend(range(0, after))
    if not offsets:
        offsets.append(0)
    return [today + timedelta(days=offset) for offset in offsets]


_CATCHUP_MAX_DAYS = 366
_CATCHUP_MAX_MONTHS = 60
_CATCHUP_MAX_INDICATORS = 30


def workflow_is_month_span(cfg: dict | None) -> bool:
    """按月指标整段只查询一次。显式 date_kind 优先。"""
    return is_month_workflow(cfg)


def plan_indicator_runs(
    indicators: list[str],
    target_dates: list[date],
    *,
    month_span_names: set[str],
) -> list[tuple[date, str]]:
    """按天指标逐日执行；上月整月指标只锚定最后一天跑一次。"""
    daily = [name for name in indicators if name not in month_span_names]
    monthly = [name for name in indicators if name in month_span_names]
    runs = [(target, name) for target in target_dates for name in daily]
    if monthly and target_dates:
        anchor = target_dates[-1]
        runs.extend((anchor, name) for name in monthly)
    return runs


def plan_workflow_runs(
    indicators: list[str],
    *,
    configs: dict[str, dict | None] | None = None,
    explicit_dates: list[date] | None = None,
    explicit_months: list[date] | None = None,
    indicator_windows: dict[str, tuple[int, int]] | None = None,
    indicator_dates: dict | None = None,
    indicator_months: dict | None = None,
    output_windows: dict | None = None,
    output_dates: dict | None = None,
    backfill_days: int = 1,
    cover_days: int = 0,
    reference_date: date | None = None,
    date_order: str = "asc",
) -> list[dict]:
    """决定每个指标跑哪些天或哪些月。

    某个指标自己的补数日期优先，全体共用的补数日期其次。
    任务里单独保存的窗口再次。按日窗口从 D 展开，按月窗口从 M 展开。
    旧任务没有逐指标窗口时，按日仍用原来的向前/向后天数，按月仍锚定运行日查上月。
    指标 YAML 里的默认窗口留给「直接执行这个指标、没有入参」的情况。

    按日指标里落在日期循环里的导出可以另配：定时用 ``output_windows``，
    补数据用 ``output_dates``（空列表 = 不补），键都是 ``指标::输出key``。
    定时没另配的导出，跟随指标 YAML 里导出步骤上的 start/end；都没写才用指标范围。
    和指标默认不同的导出记在 ``output_dates`` 里，键是输出 key。
    """
    reference = reference_date or date.today()
    reverse = str(date_order or "asc").strip().lower() == "desc"
    windows = indicator_windows or {}
    explicit = normalize_target_dates(explicit_dates or [], reverse=reverse)
    months = normalize_target_months(explicit_months or [], reverse=reverse)
    named_dates = normalize_indicator_dates(indicator_dates, reverse=reverse)
    named_months = normalize_indicator_months(indicator_months, reverse=reverse)
    own_windows = normalize_indicator_windows(output_windows)
    own_dates = normalize_output_dates(output_dates, reverse=reverse)
    catchup = bool(named_dates or explicit or own_dates)
    configs = configs or {}
    planned: list[dict] = []
    for name in indicators:
        cfg = configs.get(name)
        profile = read_date_profile(cfg)
        if profile["kind"] == "month":
            if name in named_months:
                chosen = named_months[name]
            elif months:
                chosen = months
            elif name in windows:
                chosen = expand_m_window(windows[name][0], windows[name][1], reference)
                if reverse:
                    chosen = list(reversed(chosen))
            else:
                chosen = None
            if chosen:
                for month_start in chosen:
                    planned.append({
                        "indicator": name,
                        "mode": "month",
                        "dates": [month_start],
                        "query_month": month_start.strftime("%Y-%m"),
                    })
            else:
                anchor = explicit[0] if (explicit and reverse) else (explicit[-1] if explicit else reference)
                planned.append({"indicator": name, "mode": "month", "dates": [anchor]})
            continue
        if profile["kind"] == "week":
            if name in named_dates:
                chosen = sorted({day - timedelta(days=day.weekday()) for day in named_dates[name]}, reverse=reverse)
            elif explicit:
                chosen = sorted({day - timedelta(days=day.weekday()) for day in explicit}, reverse=reverse)
            elif name in windows:
                chosen = expand_w_window(windows[name][0], windows[name][1], reference)
                if reverse:
                    chosen = list(reversed(chosen))
            else:
                chosen = expand_w_window(profile["start"], profile["end"], reference)
                if reverse:
                    chosen = list(reversed(chosen))
            for monday in chosen:
                planned.append({"indicator": name, "mode": "week", "dates": [monday]})
            continue
        if name in named_dates:
            dates = named_dates[name]
        elif explicit:
            dates = explicit
        elif own_dates:
            dates = []
        elif name in windows:
            dates = expand_d_window(windows[name][0], windows[name][1], reference)
            if reverse:
                dates = list(reversed(dates))
        else:
            dates = plan_task_target_dates(
                backfill_days=backfill_days,
                cover_days=cover_days,
                reference_date=reference,
            )
            if reverse:
                dates = list(reversed(dates))
        loop_cfg = apply_date_profile(cfg, "day") if isinstance(cfg, dict) else {}
        can_loop = profile["has_repeat"] or any(
            "." in spec.position for spec in workflow_outputs(loop_cfg, name)
        )
        per_output: dict[str, list[date]] = {}
        step_windows = read_output_windows(cfg, name) if can_loop else {}
        for key in day_loop_output_keys(cfg, name) if can_loop else []:
            canonical = f"{name}::{key}"
            if catchup:
                chosen = own_dates.get(canonical, dates)
            elif canonical in own_windows:
                chosen = expand_d_window(own_windows[canonical][0], own_windows[canonical][1], reference)
                if reverse:
                    chosen = list(reversed(chosen))
            elif key in step_windows:
                # 任务里「跟随」= 跟随指标里给这个导出写的范围
                chosen = expand_d_window(step_windows[key][0], step_windows[key][1], reference)
                if reverse:
                    chosen = list(reversed(chosen))
            else:
                chosen = dates
            if chosen != dates:
                per_output[key] = chosen
        if not dates and not any(per_output.values()):
            continue
        if can_loop:
            item = {"indicator": name, "mode": "repeat", "dates": dates}
            if per_output:
                item["output_dates"] = per_output
            planned.append(item)
        else:
            for current in dates:
                planned.append({"indicator": name, "mode": "replay", "dates": [current]})
    return planned


def plan_tiered_workflow_runs(
    indicators: list[str],
    *,
    configs: dict[str, dict | None] | None = None,
    t0_dates: dict | None = None,
    t0_months: dict | None = None,
    t1_dates: dict | None = None,
    t1_months: dict | None = None,
    indicator_windows: dict[str, tuple[int, int]] | None = None,
    output_windows: dict | None = None,
    output_dates: dict | None = None,
    backfill_days: int = 1,
    cover_days: int = 0,
    reference_date: date | None = None,
    date_order: str = "desc",
) -> list[dict]:
    """两级波次排程：先排完所有指标的 T0 近期保鲜缺口，再按倒序排 T1 历史回填缺口。"""
    t0_d = t0_dates or {}
    t0_m = t0_months or {}
    t1_d = t1_dates or {}
    t1_m = t1_months or {}
    planned: list[dict] = []

    t0_inds = [ind for ind in indicators if ind in t0_d or ind in t0_m]
    if t0_inds:
        for item in plan_workflow_runs(
            t0_inds,
            configs=configs,
            indicator_dates=t0_d or None,
            indicator_months=t0_m or None,
            indicator_windows=indicator_windows,
            output_windows=output_windows,
            output_dates=output_dates,
            backfill_days=backfill_days,
            cover_days=cover_days,
            reference_date=reference_date,
            date_order=date_order,
        ):
            item["tier"] = "T0"
            planned.append(item)

    t1_inds = [ind for ind in indicators if ind in t1_d or ind in t1_m]
    if t1_inds:
        for item in plan_workflow_runs(
            t1_inds,
            configs=configs,
            indicator_dates=t1_d or None,
            indicator_months=t1_m or None,
            indicator_windows=indicator_windows,
            output_windows=output_windows,
            output_dates=output_dates,
            backfill_days=backfill_days,
            cover_days=cover_days,
            reference_date=reference_date,
            date_order=date_order,
        ):
            item["tier"] = "T1"
            planned.append(item)

    return planned


def build_catchup_config(
    *,
    login: str,
    indicators: list[str],
    target_dates=None,
    target_months=None,
    indicator_dates=None,
    indicator_months=None,
    output_dates=None,
) -> dict:
    """一次补数的任务配置。不写定时计划。

    传入逐指标日期或月份时，每个指标都要有自己的时间（或至少一个导出另选了日期）。
    没传时仍接受全体共用的一批日期或月份。
    """
    names: list[str] = []
    for item in indicators or []:
        text = str(item).strip()
        if text and text not in names:
            names.append(text)
    if not names:
        raise ValueError("请选择至少一个指标")
    if len(names) > _CATCHUP_MAX_INDICATORS:
        raise ValueError(f"一次最多选择 {_CATCHUP_MAX_INDICATORS} 个指标")
    named_dates = normalize_indicator_dates(indicator_dates)
    named_months = normalize_indicator_months(indicator_months)
    named_outputs = normalize_output_dates(output_dates)
    dates = normalize_target_dates(target_dates or [])
    months = normalize_target_months(target_months or [])
    config = {
        "name": "补数据",
        "login": str(login or "").strip(),
        "indicators": names,
        "stop_on_error": True,
        "_control_name": "catchup",
    }
    if named_dates or named_months or named_outputs:
        for name in names:
            own_dates = named_dates.get(name) or []
            own_months = named_months.get(name) or []
            output_days = [
                value for key, value in named_outputs.items()
                if key.split("::", 1)[0] == name
            ]
            if not own_dates and not own_months and not any(output_days):
                raise ValueError(f"请为「{name}」选择日期或月份")
            if any(len(value) > _CATCHUP_MAX_DAYS for value in [own_dates, *output_days]):
                raise ValueError(f"「{name}」一次最多补 {_CATCHUP_MAX_DAYS} 天")
            if len(own_months) > _CATCHUP_MAX_MONTHS:
                raise ValueError(f"「{name}」一次最多补 {_CATCHUP_MAX_MONTHS} 个月")
        if named_dates or named_outputs:
            config["indicator_dates"] = {
                key: [item.isoformat() for item in value] for key, value in named_dates.items()
            }
        if named_outputs:
            config["output_dates"] = {
                key: [item.isoformat() for item in value] for key, value in named_outputs.items()
            }
        if named_months:
            config["indicator_months"] = {
                key: [item.strftime("%Y-%m") for item in value] for key, value in named_months.items()
            }
        return config
    if not dates and not months:
        raise ValueError("请选择日期或月份")
    if len(dates) > _CATCHUP_MAX_DAYS:
        raise ValueError(f"一次最多补 {_CATCHUP_MAX_DAYS} 天")
    if len(months) > _CATCHUP_MAX_MONTHS:
        raise ValueError(f"一次最多补 {_CATCHUP_MAX_MONTHS} 个月")
    if dates:
        config["target_dates"] = [item.isoformat() for item in dates]
    if months:
        config["target_months"] = [item.strftime("%Y-%m") for item in months]
    return config


def match_task_storage(indicators: list[str], tasks: list[dict] | None) -> dict | None:
    """选出最适合这批补数指标的定时任务，用来沿用它的存储路径。

    只考虑指标有交集的任务。覆盖的指标越多越优先；一样多时已启用的优先；
    仍相同则用最近创建的。不会改任务本身。

    Args:
        indicators (list[str]): 本次补数要跑的指标名。
        tasks (list[dict] | None): 已保存的任务配置。用到 indicators、enabled、created_at。

    Returns:
        dict | None: 命中的任务配置；没有交集时为 None。

    Examples:
        >>> tasks = [
        ...     {"name": "旧", "indicators": ["日前"], "enabled": True, "created_at": 1},
        ...     {"name": "新", "indicators": ["日前", "实时"], "enabled": True, "created_at": 2},
        ... ]
        >>> match_task_storage(["日前"], tasks)["name"]
        '新'
        >>> match_task_storage(["其他"], tasks) is None
        True
    """
    wanted = [str(item).strip() for item in indicators or [] if str(item).strip()]
    if not wanted or not tasks:
        return None
    best: dict | None = None
    best_key: tuple[int, int, float] | None = None
    for task in tasks:
        if not isinstance(task, dict):
            continue
        raw = task.get("indicators") or []
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, list):
            continue
        owned = {str(item).strip() for item in raw if str(item).strip()}
        covered = sum(1 for name in wanted if name in owned)
        if covered <= 0:
            continue
        enabled = 1 if bool(task.get("enabled", True)) else 0
        try:
            created = float(task.get("created_at") or 0)
        except (TypeError, ValueError):
            created = 0.0
        key = (covered, enabled, created)
        if best_key is None or key > best_key:
            best_key = key
            best = task
    return best


def apply_catchup_storage(
    config: dict,
    tasks: list[dict] | None = None,
    *,
    path_template: str | None = None,
    path_folders: list | None = None,
    path_structure: str | None = None,
    download_dir: str | None = None,
    storage_overridden: bool = False,
    custom_filenames: object = None,
    ukey_station_ids: list | None = None,
) -> dict:
    """把这次补数的落盘路径写进配置。

    请求明确带了存储（``storage_overridden``，或任一 path_* 不是 None）时，用请求里的值。
    空的存储结构表示文件直接放在下载根目录，不再回退到任务。
    请求没带存储结构时，沿用 :func:`match_task_storage` 选中的任务：存储结构、旧模板、文件夹，
    以及任务单独指定的下载目录。非空的 ``download_dir`` 始终作为这次的下载根目录，
    覆盖任务目录；没有匹配任务时也同样生效。不修改入参，也不写回定时任务。

    Args:
        config (dict): :func:`build_catchup_config` 的结果，至少含 indicators。
        tasks (list[dict] | None): 已保存任务，用来取默认路径。
        path_template (str | None): 旧版路径模板。None 表示请求没带。
        path_folders (list | None): 旧版文件夹映射。None 表示请求没带。
        path_structure (str | None): 存储结构文本。None 表示请求没带。
        download_dir (str | None): 本次下载根目录。非空时覆盖任务目录；空表示不单独指定。
        storage_overridden (bool): 为 True 时，即使路径字段为空也不回退到任务。
        custom_filenames: 这次补数的自定义文件名。None 表示沿用匹配任务；传了对象就用这次的。
        ukey_station_ids: 这次补数要跑的场站。None 表示沿用匹配任务里保存的场站。

    Returns:
        dict: 带上 path_structure / path_template / path_folders，以及可能的下载目录。

    Examples:
        >>> cfg = {"indicators": ["日前"]}
        >>> tasks = [{
        ...     "indicators": ["日前"], "enabled": True, "created_at": 1,
        ...     "path_structure": "- [日前]", "path_template": "", "path_folders": [],
        ...     "download_dir": "/data/task", "download_dir_custom": True,
        ... }]
        >>> apply_catchup_storage(cfg, tasks)["path_structure"]
        '- [日前]'
        >>> apply_catchup_storage(cfg, tasks)["download_dir"]
        '/data/task'
        >>> apply_catchup_storage(cfg, tasks, download_dir="/data/once")["download_dir"]
        '/data/once'
        >>> apply_catchup_storage(
        ...     cfg, tasks, path_structure="", storage_overridden=True,
        ... )["path_structure"]
        ''
    """
    chosen = dict(config)
    explicit_dir = str(download_dir or "").strip()
    from spider_gd.core.ukey_plan import configured_ukey_ids

    def _keep_ukeys(matched_task: dict | None) -> None:
        if ukey_station_ids is not None:
            chosen["ukey_station_ids"] = configured_ukey_ids({"ukey_station_ids": ukey_station_ids})
            return
        inherited = configured_ukey_ids(matched_task)
        if inherited:
            chosen["ukey_station_ids"] = inherited
            return
        own = configured_ukey_ids(chosen)
        if own:
            chosen["ukey_station_ids"] = own
    provided = (
        bool(storage_overridden)
        or path_structure is not None
        or path_template is not None
        or path_folders is not None
    )
    matched = match_task_storage(list(chosen.get("indicators") or []), tasks)
    if provided:
        chosen["path_structure"] = "" if path_structure is None else str(path_structure)
        chosen["path_template"] = "" if path_template is None else str(path_template)
        chosen["path_folders"] = list(path_folders or [])
        chosen["download_dir"] = explicit_dir
        chosen["download_dir_custom"] = bool(explicit_dir)
        _apply_catchup_custom_filenames(chosen, custom_filenames, matched)
        _remember_structure_indicators(chosen, matched)
        _keep_ukeys(matched)
        return chosen

    if matched is not None:
        chosen["path_structure"] = str(matched.get("path_structure") or "")
        chosen["path_template"] = str(matched.get("path_template") or "")
        folders = matched.get("path_folders") or []
        chosen["path_folders"] = list(folders) if isinstance(folders, list) else []
        task_dir = str(matched.get("download_dir") or "").strip()
        if matched.get("download_dir_custom") and task_dir:
            chosen["download_dir"] = task_dir
            chosen["download_dir_custom"] = True
    # 只传 download_dir 的旧调用也要落到这次指定的目录，不能被任务目录盖掉。
    if explicit_dir:
        chosen["download_dir"] = explicit_dir
        chosen["download_dir_custom"] = True
    _apply_catchup_custom_filenames(chosen, custom_filenames, matched)
    _remember_structure_indicators(chosen, matched)
    _keep_ukeys(matched)
    return chosen


def _catchup_custom_filenames(raw: object, matched: dict | None) -> dict:
    """补数没单独传自定义命名时，沿用匹配任务里的。

    Args:
        raw: 请求里的自定义命名。None 表示没传。
        matched: 用来默认存储的任务。没有时为 None。

    Returns:
        dict: 规范化后的自定义命名。

    Examples:
        >>> _catchup_custom_filenames(None, {"custom_filenames": {}})
        {}
    """
    from spider_gd.core.custom_filename import normalize_custom_filenames

    if raw is None and isinstance(matched, dict):
        raw = matched.get("custom_filenames")
    return normalize_custom_filenames(raw)


def _apply_catchup_custom_filenames(chosen: dict, raw: object, matched: dict | None) -> None:
    """没有自定义命名时不往配置里塞空字段，避免旧调用对不上。"""
    names = _catchup_custom_filenames(raw, matched)
    if raw is not None or names:
        chosen["custom_filenames"] = names


def _remember_structure_indicators(chosen: dict, matched: dict | None) -> None:
    """记下结构所属任务的全部指标，供解析标签时不要误报失效。

    Args:
        chosen: 即将返回的补数配置。没有匹配任务时不写入。
        matched: :func:`match_task_storage` 选中的任务。没有时为 None。

    Returns:
        None: 结果直接写进 ``chosen``。

    Examples:
        >>> task = {"indicators": ["日前", "实时"]}
        >>> cfg = {}
        >>> _remember_structure_indicators(cfg, task)
        >>> cfg["_structure_indicators"]
        ['日前', '实时']
        >>> empty = {}
        >>> _remember_structure_indicators(empty, None)
        >>> empty
        {}
    """
    if not isinstance(matched, dict):
        return
    raw = matched.get("indicators") or []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return
    names = []
    for item in raw:
        text = str(item).strip()
        if text and text not in names:
            names.append(text)
    if names:
        chosen["_structure_indicators"] = names


def catchup_download_dir(config: dict) -> str:
    """取出补数这次要传给执行入口的下载根目录。

    配置里单独指定了目录时返回该目录。否则返回空字符串，执行入口再去用全局设置。

    Args:
        config (dict): :func:`apply_catchup_storage` 返回的配置。

    Returns:
        str: 下载根目录。空字符串表示沿用全局设置或数据目录。

    Examples:
        >>> catchup_download_dir({"download_dir": "/data", "download_dir_custom": True})
        '/data'
        >>> catchup_download_dir({"download_dir": "/data"})
        ''
    """
    if config.get("download_dir_custom"):
        return str(config.get("download_dir") or "").strip()
    return ""


def _is_relative_date_value(value: object) -> bool:
    if value is None:
        return True
    text = str(value)
    return text in {"today", "yesterday", "{date}", "{target}"} or bool(_re.fullmatch(r"-\d+d", text))


def _resolve_relative_date_value(value: object, target: date) -> str:
    text = str(value or "today")
    if text in {"today", "{date}", "{target}"}:
        return target.isoformat()
    if text == "yesterday":
        return (target - timedelta(days=1)).isoformat()
    if _re.fullmatch(r"-\d+d", text):
        return (target - timedelta(days=int(text[1:-1]))).isoformat()
    return text


def _report_fill(cfg: dict, value: object, target: date) -> str:
    """运行日报的查询词。其他工作流返回空字符串，沿用原来的月.日。

    名称里没有「运行日报」时不导入日期模块。登录流程的填表也会走到这里。
    """
    name = str(cfg.get("name") or cfg.get("_control_name") or "")
    if "运行日报" not in name:
        return ""
    from spider_gd.core.report_dates import report_fill_value

    return report_fill_value(str(value or ""), target) or ""


def apply_target_date_to_workflow(cfg: dict, target: date | None) -> dict:
    """Return a copied workflow config pinned to one target date."""
    copied = deepcopy(cfg)
    if target is None:
        return copied

    copied["target_date"] = target.isoformat()
    for step in copied.get("steps", []) or []:
        if not isinstance(step, dict):
            continue
        action = step.get("action")
        if action == "pick_date" and _is_relative_date_value(step.get("value")):
            step["value"] = target.isoformat()
        elif action == "fill" and isinstance(step.get("value"), str) and "{date}" in step.get("value"):
            step["value"] = step["value"].replace("{date}", target.isoformat())
        elif action == "fill" and _report_fill(copied, step.get("value"), target):
            step["value"] = _report_fill(copied, step.get("value"), target)
        elif action == "fill" and step.get("value") == "{target}":
            step["value"] = f"{target.month}.{target.day:02d}"
        elif action == "fill" and isinstance(step.get("value"), str) and "{target_ym}" in step.get("value"):
            step["value"] = step["value"].replace("{target_ym}", f"{target.year}年{target.month}月")
        elif action == "fill" and _is_relative_date_value(step.get("value")):
            fill_target = date.fromisoformat(_resolve_relative_date_value(step.get("value"), target))
            step["value"] = f"{fill_target.month}.{fill_target.day:02d}"
        elif action == "pick_date_range":
            for key in ("start_value", "end_value"):
                if _is_relative_date_value(step.get(key)):
                    step[key] = _resolve_relative_date_value(step.get(key), target)
    return copied


class TaskRunner:
    def __init__(self, task_config: dict, download_dir: str = "./downloads",
                 headless: bool = False, workflow_loader=None,
                 cert_password: str = "", account: str = "", account_password: str = "",
                 minimized: bool = False, indicator_dirs: dict[str, str] | None = None,
                 output_dirs: dict[str, dict[str, str]] | None = None,
                 station_queue: list[dict] | None = None,
                 exec_id: str = "", slot_store=None,
                 workbench_client=None,
                 wifi_interface_name: str = "",
                 hardware_provider=None,
                 route_refresher=None,
                 on_ruishu_triggered=None,
                 budget_guard=None,
                 on_no_data=None):
        self.config = task_config
        self.name = task_config.get("name", "unnamed")
        self.login_name = task_config.get("login", "")
        self.stop_on_error = task_config.get("stop_on_error", True)
        from task_retry import DEFAULT_INDICATOR_RETRY

        self.indicator_retry = _coerce_int(
            task_config.get("indicator_retry", DEFAULT_INDICATOR_RETRY),
            DEFAULT_INDICATOR_RETRY, 0, 10,
        )
        self._exec_id = exec_id or str(task_config.get("_exec_id") or "")
        self._slot_store = slot_store
        self._skip_slots = {str(item) for item in (task_config.get("_skip_slots") or [])}
        only = task_config.get("_only_slots")
        self._only_slots = {str(item) for item in only} if only else None
        self._resume_from = str(task_config.get("_resume_from") or "")
        self._gateway_reset_used = False
        self.indicators = task_config.get("indicators", [])
        self.download_dir = download_dir
        self._download_root = download_dir
        self._unattended = bool(task_config.get("_unattended"))
        self._skipped_stations = list(task_config.get("_skipped_stations") or [])
        self._station_results: list[dict[str, object]] = []
        self._station_report_sent = False
        self._active_station_name = ""
        self.headless = headless
        self.minimized = minimized
        self._workflow_loader = workflow_loader  # (id: str) -> dict | None
        self._cert_password = cert_password
        self._account = account
        self._account_password = account_password
        self._station_queue = [dict(item) for item in (station_queue or [])]
        from spider_gd.core.ukey_plan import configured_station_mode

        self._station_mode = configured_station_mode(task_config)
        self._workbench_client = workbench_client
        self._wifi_interface_name = (
            wifi_interface_name or str(task_config.get("_wifi_interface_name") or "")
        ).strip()
        self._hardware_provider = hardware_provider
        self._route_refresher = route_refresher
        self._on_ruishu_triggered = on_ruishu_triggered
        self._budget_guard = budget_guard
        self._budget_stopped_reason = ""
        self._on_no_data = on_no_data
        self._auth401_max_relogin = _coerce_int(task_config.get("auth_401_max_relogin", 1), 1, 0, 3)
        order_raw = str(task_config.get("date_order") or "asc").strip().lower()
        self.date_order = "desc" if order_raw == "desc" else "asc"
        _rev = self.date_order == "desc"
        self._active_station_ssid = ""
        self._prewoken_ssids: set[str] = set()
        self._prewake_tasks: list[asyncio.Task] = []
        self.backfill_days = _coerce_int(task_config.get("backfill_days", 1), 1, 0, 365)
        self.cover_days = _coerce_int(task_config.get("cover_days", 0), 0, 0, 365)
        self.reference_date = _coerce_date(task_config.get("reference_date"))
        self.target_dates = normalize_target_dates(task_config.get("target_dates") or [], reverse=_rev)
        self.target_months = normalize_target_months(task_config.get("target_months") or [], reverse=_rev)
        self.indicator_dates = normalize_indicator_dates(task_config.get("indicator_dates"), reverse=_rev)
        self.indicator_months = normalize_indicator_months(task_config.get("indicator_months"), reverse=_rev)
        self.t0_indicator_dates = normalize_indicator_dates(task_config.get("t0_indicator_dates"), reverse=_rev)
        self.t1_indicator_dates = normalize_indicator_dates(task_config.get("t1_indicator_dates"), reverse=_rev)
        self.t0_indicator_months = normalize_indicator_months(task_config.get("t0_indicator_months"), reverse=_rev)
        self.t1_indicator_months = normalize_indicator_months(task_config.get("t1_indicator_months"), reverse=_rev)
        raw_st_dates = task_config.get("station_indicator_dates")
        self.station_indicator_dates = (
            {
                str(k): normalize_indicator_dates(v, reverse=_rev)
                for k, v in raw_st_dates.items()
                if isinstance(v, dict)
            }
            if isinstance(raw_st_dates, dict)
            else {}
        )
        raw_st_months = task_config.get("station_indicator_months")
        self.station_indicator_months = (
            {
                str(k): normalize_indicator_months(v, reverse=_rev)
                for k, v in raw_st_months.items()
                if isinstance(v, dict)
            }
            if isinstance(raw_st_months, dict)
            else {}
        )
        def _norm_st_map(raw_map, fn):
            if not isinstance(raw_map, dict):
                return {}
            return {str(k): fn(v, reverse=_rev) for k, v in raw_map.items() if isinstance(v, dict)}
        self.station_t0_indicator_dates = _norm_st_map(task_config.get("station_t0_indicator_dates"), normalize_indicator_dates)
        self.station_t1_indicator_dates = _norm_st_map(task_config.get("station_t1_indicator_dates"), normalize_indicator_dates)
        self.station_t0_indicator_months = _norm_st_map(task_config.get("station_t0_indicator_months"), normalize_indicator_months)
        self.station_t1_indicator_months = _norm_st_map(task_config.get("station_t1_indicator_months"), normalize_indicator_months)
        self.indicator_windows = normalize_indicator_windows(task_config.get("indicator_windows"))
        self.output_windows = normalize_indicator_windows(task_config.get("output_windows"))
        self.output_dates = normalize_output_dates(task_config.get("output_dates"), reverse=_rev)
        self.indicator_folders = self._normalize_indicator_folders(task_config.get("path_folders"))
        self.indicator_dirs = {
            str(name): str(path)
            for name, path in (indicator_dirs or {}).items()
            if str(name).strip() and str(path).strip()
        }
        self.output_dirs = {
            str(indicator): {
                str(key): str(path)
                for key, path in (mapping or {}).items()
                if str(path).strip()
            }
            for indicator, mapping in (output_dirs or {}).items()
        }
        from spider_gd.core.custom_filename import normalize_custom_filenames

        self.custom_filenames = normalize_custom_filenames(
            task_config.get("custom_filenames"),
        )

        self._on_event: callable = lambda e: None
        self._wait_continue: callable = None
        self._stopped = False
        self._failed = False
        self._had_error = False
        self._failure_reason = ""
        self._defer_terminal = False
        self._force_station_login = False
        self._terminal_sent = False
        self._task_error_emitted = False
        self._storage_state_path = self._resolve_storage_state_path(Path(download_dir))
        self._login_done = False
        self._shared_session = None
        self._protected_pages: set = set()
        self._kept_pages: set = set()
        self._auth_proof_cleanup: set[asyncio.Task] = set()
        self._workbench_page = None
        self._summary = {"success": 0, "failed": 0, "skipped": 0}

        # 共享浏览器状态
        self._browser = None
        self._context = None
        self._chrome_proc = None
        self._playwright = None

    @staticmethod
    def _normalize_indicator_folders(raw) -> dict[str, str]:
        """path_folders 树 → {指标: "披露文件/交易到时"}。

        兼容旧的一层结构 ``[{"name": "阳江", "indicators": [...]}]``；
        新结构带 ``children``，可嵌套任意层。
        """
        from spider_gd.core.output_paths import sanitize_segment

        mapping: dict[str, str] = {}

        def walk(items, prefix: list[str]) -> None:
            if not isinstance(items, list):
                return
            for item in items:
                if not isinstance(item, dict):
                    continue
                raw_name = str(item.get("name", "")).strip()
                parts = [
                    sanitize_segment(part)
                    for part in raw_name.split("/")
                    if part.strip()
                ]
                parts = [part for part in parts if part]
                if not parts:
                    continue
                path = [*prefix, *parts]
                for indicator in item.get("indicators", []) or []:
                    if isinstance(indicator, str):
                        mapping[indicator] = "/".join(path)
                walk(item.get("children", []) or [], path)

        walk(raw, [])
        return mapping

    def _indicator_output_dir(
        self,
        indicator_name: str,
        *,
        target_date: date | None = None,
    ) -> str:
        """指标级目录；优先支持含 ``{场站}/{指标}`` 的动态路径模板，其次显式 indicator_dirs。"""
        dyn_tpl = str(self.config.get("_dynamic_path_template") or "").strip()
        if dyn_tpl:
            from spider_gd.core.output_paths import resolve_task_output_dir

            dyn_root = str(self.config.get("_dynamic_path_root") or self._download_root or self.download_dir)
            dyn_ssid = str(self.config.get("_dynamic_path_ssid") or "")
            station_name = str(getattr(self, "_current_station_name", "") or "")
            when = target_date if isinstance(target_date, date) else date.today()
            resolved = resolve_task_output_dir(
                dyn_root,
                dyn_tpl,
                when,
                ssid=dyn_ssid,
                station=station_name,
                indicator=indicator_name,
            )
            target = validate_write_path(resolved, "指标输出目录")
            target.mkdir(parents=True, exist_ok=True)
            return str(target)

        if self.indicator_dirs:
            target = validate_write_path(
                self.indicator_dirs.get(indicator_name, self.download_dir), "指标输出目录",
            )
            target.mkdir(parents=True, exist_ok=True)
            return str(target)

        folder_path = self.indicator_folders.get(indicator_name, "").strip()
        if not folder_path:
            validate_write_path(self.download_dir, "指标输出目录")
            return self.download_dir
        from spider_gd.core.output_paths import sanitize_segment

        parts = [sanitize_segment(part) for part in folder_path.split("/")]
        parts = [part for part in parts if part]
        if not parts:
            validate_write_path(self.download_dir, "指标输出目录")
            return self.download_dir
        target = validate_write_path(Path(self.download_dir).joinpath(*parts), "指标输出目录")
        target.mkdir(parents=True, exist_ok=True)
        return str(target)

    @staticmethod
    def _resolve_storage_state_path(download_dir: Path) -> Path:
        """把会话状态放在下载根目录，避免按日目录切换后找不到。"""
        if (
            _re.fullmatch(r"\d{4}-\d{2}-\d{2}", download_dir.name)
            and _re.fullmatch(r"\d{4}-\d{2}", download_dir.parent.name)
        ):
            return validate_write_path(
                download_dir.parent.parent / "storage_state.json", "任务登录状态文件",
            )
        return validate_write_path(download_dir / "storage_state.json", "任务登录状态文件")

    def _load_wf_cfg(self, wf_id: str) -> dict | None:
        if self._workflow_loader:
            cfg = self._workflow_loader(wf_id)
            if cfg:
                return cfg
        path = _WORKFLOWS_DIR / f"{_sanitize_name(wf_id)}.yml"
        if not path.exists():
            path = _WORKFLOWS_DIR / f"{wf_id}.yml"
        if path.exists():
            return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return None

    async def run(self, on_event=None, wait_continue=None, *, session=None, hardware_lease=None):
        from spider_gd.core.crawler.shared_browser import (
            get_shared_browser,
            is_browser_error_page,
            station_auth_scope,
        )
        session = session or get_shared_browser()
        exec_kwargs = {"hardware_lease": hardware_lease}
        with contextlib.suppress(TypeError, ValueError):
            if "allow_error_page" in inspect.signature(session.execution).parameters:
                exec_kwargs["allow_error_page"] = bool(self._station_queue)
        async with session.execution(
            self.config.get("_control_name", self.name), on_event,
            **exec_kwargs,
        ) as emit, station_auth_scope(session):
            self._shared_session = session
            base_emit = emit

            def emit(payload):
                if isinstance(payload, dict) and self._defer_terminal and payload.get("event") == "task_error":
                    self._had_error = True
                    if not self._failure_reason:
                        self._failure_reason = str(payload.get("error") or "")
                    return
                if isinstance(payload, dict) and payload.get("event") in {"task_error", "task_done"}:
                    self._terminal_sent = True
                    if payload.get("event") == "task_error":
                        self._task_error_emitted = True
                if isinstance(payload, dict) and self._active_station_name and self._station_mode != "any_one":
                    if payload.get("event") in {"file_expected", "file_result", "repeat_no_data"}:
                        folders = list(payload.get("folders") or [])
                        if self._active_station_name not in folders:
                            payload = {
                                **payload,
                                "folders": [self._active_station_name, *folders],
                                "station": self._active_station_name,
                            }
                base_emit(payload)

            self._on_event = emit
            self._wait_continue = session.wait_continue
            try:
                bound_page = session.page
            except RuntimeError:
                raw_pages = getattr(session, "_pages", None) or []
                if not raw_pages:
                    raise
                bound_page = raw_pages[getattr(session, "_current_page_idx", 0)]
            self._browser, self._context = session._browser, bound_page.context
            self._shared_pages = [bound_page]
            self._current_page_idx = 0
            session._active_runner = self
            await self._prepare_browser()
            from task_retry import copy_resume_slots, slot_keys_for_item

            if self._slot_store is not None and self._exec_id and self._resume_from:
                copy_resume_slots(self._slot_store, self._resume_from, self._exec_id)
                self._skip_slots.update(self._slot_store.succeeded_slots(self._exec_id))
            configs = {name: self._load_wf_cfg(name) for name in self.indicators}
            if self.t0_indicator_dates or self.t1_indicator_dates or self.t0_indicator_months or self.t1_indicator_months:
                runs = plan_tiered_workflow_runs(
                    list(self.indicators),
                    configs=configs,
                    t0_dates=self.t0_indicator_dates or None,
                    t0_months=self.t0_indicator_months or None,
                    t1_dates=self.t1_indicator_dates or None,
                    t1_months=self.t1_indicator_months or None,
                    indicator_windows=self.indicator_windows,
                    output_windows=self.output_windows,
                    output_dates=self.output_dates or None,
                    backfill_days=self.backfill_days,
                    cover_days=self.cover_days,
                    reference_date=self.reference_date,
                    date_order=self.date_order,
                )
            else:
                runs = plan_workflow_runs(
                    list(self.indicators),
                    configs=configs,
                    explicit_dates=self.target_dates or None,
                    explicit_months=self.target_months or None,
                    indicator_dates=self.indicator_dates or None,
                    indicator_months=self.indicator_months or None,
                    indicator_windows=self.indicator_windows,
                    output_windows=self.output_windows,
                    output_dates=self.output_dates or None,
                    backfill_days=self.backfill_days,
                    cover_days=self.cover_days,
                    reference_date=self.reference_date,
                    date_order=self.date_order,
                )
            total_steps = (1 if self.login_name else 0) + len(runs)
            step_idx = 0

            def _emit(event, **kwargs):
                if event == "repeat_no_data" and callable(self._on_no_data):
                    cur_st = getattr(self, "_current_station", None)
                    scope_id = (
                        str(cur_st.get("id") or cur_st.get("name") or "public")
                        if isinstance(cur_st, dict) and str(self.config.get("builtin_role") or "") != "public"
                        else "public"
                    )
                    with contextlib.suppress(Exception):
                        self._on_no_data(
                            scope_id,
                            str(kwargs.get("indicator") or ""),
                            str(kwargs.get("date") or ""),
                            str(kwargs.get("message") or ""),
                        )
                emit({"event": event, **kwargs})

            # 瑞数全局熔断检查：在操作员确认修复并手动解除前，严禁任何新任务继续触发风控！
            if self._slot_store is not None:
                from spider_gd.core.ruishu_guard import format_ruishu_block_message, get_ruishu_fuse

                active_fuse = get_ruishu_fuse(self._slot_store)
                if active_fuse:
                    block_msg = format_ruishu_block_message(active_fuse)
                    _emit(
                        "ruishu_fuse_tripped",
                        reason=active_fuse.get("reason") or "",
                        message=block_msg,
                        diag_path=active_fuse.get("diag_zip_path") or "",
                        diag_filename=active_fuse.get("diag_filename") or "",
                        station=active_fuse.get("station") or "",
                        indicator=active_fuse.get("indicator") or "",
                    )
                    _emit("task_error", error=block_msg)
                    self._task_error_emitted = True
                    return

            if self._exec_id:
                _emit("run_context", exec_id=self._exec_id)
            plan_rows = []
            for item in runs:
                keys = slot_keys_for_item(item)
                plan_rows.append({
                    "indicator": item.get("indicator"),
                    "slot": keys[0] if keys else item.get("indicator"),
                    "slots": keys,
                    "target": self._item_target_text(item),
                    "status": "pending",
                })
            _emit("indicator_plan", items=plan_rows)

            stations = list(self._station_queue) if self._station_queue else [None]
            multi = len(stations) > 1
            if multi and self._station_mode != "any_one":
                from spider_gd.core.ukey_plan import prioritize_active_station

                status_fn = getattr(session, "status", None)
                active_sess = status_fn().get("active_session") if callable(status_fn) else None
                if active_sess:
                    stations = prioritize_active_station(stations, active_sess)
            self._defer_terminal = multi
            self._rolled = {"success": 0, "failed": 0, "skipped": 0}
            base_skip_slots = set(self._skip_slots)
            pending_runs = runs
            station, station_index = None, 0
            try:
                from spider_gd.core.ukey_plan import configured_ukey_ids

                if (not self._station_queue
                        and (self._skipped_stations or configured_ukey_ids(self.config))
                        and (self.login_name or any(
                            cfg and cfg.get("needs_login", True) for cfg in configs.values()
                        ))):
                    if self._stopped or session._cancel_requested:
                        raise WorkflowExecutionError("用户取消")
                    self._emit_skipped_download_plans(runs, _emit)
                    self._mark_plan_skipped(runs, _emit, "没有可执行的场站")
                    raise WorkflowExecutionError("没有可执行的场站，不能复用其他单位的业务登录态")
                for station_index, station in enumerate(stations):
                    if multi and self._station_mode != "any_one":
                        # 多场站轮询时每个场站都要独立下载同一批指标，不能被前一站的成功集合误跳过
                        self._skip_slots = set(base_skip_slots)
                    user_cancelled = bool(self._stopped or session._cancel_requested)
                    if user_cancelled:
                        self._station_results.extend(
                            {"name": item.get("name", ""), "status": "skipped",
                             "reason": "任务已停止（用户取消）"}
                            for item in stations[station_index:] if isinstance(item, dict)
                        )
                        self._failure_reason = "用户取消"
                        break
                    self._failed = False
                    self._failure_reason = ""
                    self._summary = {"success": 0, "failed": 0, "skipped": 0}
                    pending_runs = runs
                    self._had_error = False
                    if callable(self._budget_guard):
                        _guard_msg = str(self._budget_guard() or "").strip()
                        if _guard_msg:
                            self._budget_stopped_reason = _guard_msg
                            _emit("budget_stop", reason=_guard_msg, station=str(station.get("name") or "") if isinstance(station, dict) else "")
                            if isinstance(station, dict):
                                for rest_st in stations[station_index:]:
                                    if isinstance(rest_st, dict):
                                        self._station_results.append({
                                            "name": str(rest_st.get("name") or ""),
                                            "status": "skipped",
                                            "reason": "安全点软刹车（留待下轮续传）",
                                        })
                            break
                    if not self._terminal_sent:
                        self._task_error_emitted = False
                    self._gateway_reset_used = False
                    step_idx = 0
                    if isinstance(station, dict):
                        prepared = await self._use_station(station, station_index, len(stations))
                        if prepared == "stop":
                            self._close_station(
                                station, station_index, len(stations), _emit,
                                failed=False,
                            )
                            break
                        if prepared == "skip":
                            continue
                        if self._failed:
                            if self._close_station(
                                station, station_index, len(stations), _emit,
                                failed=True, count_failure=True,
                            ) == "stop":
                                break
                            continue
                        # 流水线预唤醒：连上第 N 台后，后台异步通知工作台预唤醒第 N+1 台，避免久等休眠
                        if self._station_mode != "any_one" and station_index + 1 < len(stations):
                            self._schedule_prewake_station(stations[station_index + 1], _emit)
                        # WiFi 连上后，若当前页仍停留在断网产生的 chrome-error 页，先重新打开业务入口页
                        cur_bound = self._shared_pages[self._current_page_idx] if self._shared_pages else None
                        if cur_bound is not None and is_browser_error_page(self._url(cur_bound)):
                            entry_url = self._rewrite_mock_origin(
                                str(self.config.get("start_page") or "https://pm.gd.csg.cn/portal/#/home")
                            )
                            with contextlib.suppress(Exception):
                                await cur_bound.goto(entry_url, wait_until="domcontentloaded", timeout=15000)

                    station_matched: bool | None = None
                    if isinstance(station, dict):
                        status_fn = getattr(session, "status", None)
                        cur_active = status_fn().get("active_session") if callable(status_fn) else None
                        matcher = getattr(session, "active_session_matches", None)
                        if cur_active and callable(matcher):
                            station_matched = bool(matcher(
                                station_name=str(station.get("name") or ""),
                                ukey_serial=str(station.get("device_id") or station.get("ukey_serial") or ""),
                                wifi_ssid=str(station.get("wifi_ssid") or ""),
                            ))

                    need_drop = (station_matched is False) or (multi and station_matched is not True)
                    if need_drop:
                        await self._drop_station_session()
                        self._login_done = False
                        self._force_station_login = True
                    else:
                        self._force_station_login = False

                    if self.login_name:
                        step_idx += 1
                        await self._dismiss_workbench_popups()
                        if self._failed:
                            if self._close_station(
                                station, station_index, len(stations), _emit,
                                failed=True, count_failure=True,
                            ) == "stop":
                                break
                            continue
                        if need_drop:
                            self._login_done = False
                        else:
                            from spider_gd.core.ukey_plan import should_reuse_login

                            auth = await session.check_auth()
                            if should_reuse_login(
                                station_count=len(stations),
                                auth_state=auth["state"],
                                station_matched=station_matched,
                            ):
                                self._login_done = True
                            elif auth["state"] == "unauthenticated":
                                self._login_done = False
                            else:
                                self._login_done = await session.require_auth(allow_auto=False)
                        if not self._login_done:
                            pin_station_key = (
                                str(station.get("id") or station.get("name") or "")
                                if isinstance(station, dict)
                                else "default"
                            )
                            if self._slot_store is not None and self._cert_password:
                                from spider_gd.core.pin_guard import check_pin_tripped

                                tripped_msg = check_pin_tripped(
                                    self._slot_store, pin_station_key, self._cert_password
                                )
                                if tripped_msg:
                                    self._failed = True
                                    self._failure_reason = tripped_msg
                                    _emit("task_step", step=step_idx, total=total_steps, phase="login",
                                          name=self.login_name, status="error", message=tripped_msg)
                            if not self._failed:
                                await self._run_login_shared(step_idx, total_steps, _emit)
                                if self._failed and self._slot_store is not None and self._cert_password:
                                    from spider_gd.core.pin_guard import is_pin_error_message, trip_pin_guard

                                    if is_pin_error_message(self._failure_reason):
                                        trip_pin_guard(
                                            self._slot_store,
                                            pin_station_key,
                                            self._cert_password,
                                            self._failure_reason,
                                        )
                                if self._failed:
                                    from spider_gd.core.ruishu_guard import is_ruishu_400_message

                                    if is_ruishu_400_message(self._failure_reason):
                                        fuse_msg = await self._handle_ruishu_fuse(
                                            _emit,
                                            indicator=self.login_name or "登录",
                                            reason=self._failure_reason,
                                        )
                                        self._record_failure(fuse_msg, stop=True)
                            if not self._failed:
                                self._login_done = await session.require_auth(allow_auto=False)
                                if self._login_done and isinstance(station, dict) and callable(
                                    getattr(session, "record_active_session", None)
                                ):
                                    session.record_active_session(
                                        station_name=str(station.get("name") or ""),
                                        ukey_serial=str(station.get("device_id") or station.get("ukey_serial") or ""),
                                        wifi_ssid=str(station.get("wifi_ssid") or ""),
                                    )
                        else:
                            if isinstance(station, dict) and callable(getattr(session, "record_active_session", None)):
                                session.record_active_session(
                                    station_name=str(station.get("name") or ""),
                                    ukey_serial=str(station.get("device_id") or station.get("ukey_serial") or ""),
                                    wifi_ssid=str(station.get("wifi_ssid") or ""),
                                )
                            _emit("task_step", step=step_idx, total=total_steps, phase="login",
                                  name=self.login_name, status="done", message="复用当前业务登录态")
                        await self._dismiss_workbench_popups()
                        if self._failed or self._stopped or session._cancel_requested:
                            if self._stopped or session._cancel_requested:
                                self._emit_skipped_download_plans(pending_runs, _emit)
                                self._mark_plan_skipped(
                            pending_runs, _emit, "任务已停止（用户取消）",
                        )
                                for key in self._summary:
                                    self._rolled[key] += self._summary[key]
                            if self._close_station(
                                station, station_index, len(stations), _emit,
                                failed=bool(self._failed), count_failure=bool(self._failed),
                            ) == "stop":
                                break
                            continue
                    else:
                        await self._dismiss_workbench_popups()
                        if self._failed or self._stopped or session._cancel_requested:
                            if self._close_station(
                                station, station_index, len(stations), _emit,
                                failed=bool(self._failed), count_failure=bool(self._failed),
                            ) == "stop":
                                break
                            continue
                    self._summary = {"success": 0, "failed": 0, "skipped": 0}
                    station_runs = runs
                    if isinstance(station, dict) and (
                        self.station_indicator_dates
                        or self.station_indicator_months
                        or self.station_t0_indicator_dates
                        or self.station_t1_indicator_dates
                        or self.station_t0_indicator_months
                        or self.station_t1_indicator_months
                    ):
                        st_id = str(station.get("id") or "").strip()
                        st_name = str(station.get("name") or "").strip()
                        st_t0_d = self.station_t0_indicator_dates.get(st_id) or self.station_t0_indicator_dates.get(st_name) or {}
                        st_t1_d = self.station_t1_indicator_dates.get(st_id) or self.station_t1_indicator_dates.get(st_name) or {}
                        st_t0_m = self.station_t0_indicator_months.get(st_id) or self.station_t0_indicator_months.get(st_name) or {}
                        st_t1_m = self.station_t1_indicator_months.get(st_id) or self.station_t1_indicator_months.get(st_name) or {}
                        if st_t0_d or st_t1_d or st_t0_m or st_t1_m:
                            st_inds = [
                                ind for ind in self.indicators
                                if ind in st_t0_d or ind in st_t1_d or ind in st_t0_m or ind in st_t1_m
                            ]
                            station_runs = plan_tiered_workflow_runs(
                                st_inds,
                                configs=configs,
                                t0_dates=st_t0_d or None,
                                t0_months=st_t0_m or None,
                                t1_dates=st_t1_d or None,
                                t1_months=st_t1_m or None,
                                indicator_windows=self.indicator_windows,
                                output_windows=self.output_windows,
                                output_dates=self.output_dates or None,
                                backfill_days=self.backfill_days,
                                cover_days=self.cover_days,
                                reference_date=self.reference_date,
                                date_order=self.date_order,
                            )
                        else:
                            st_dates = (
                                self.station_indicator_dates.get(st_id)
                                or self.station_indicator_dates.get(st_name)
                                or {}
                            )
                            st_months = (
                                self.station_indicator_months.get(st_id)
                                or self.station_indicator_months.get(st_name)
                                or {}
                            )
                            if st_dates or st_months:
                                st_inds = [
                                    ind for ind in self.indicators
                                    if ind in st_dates or ind in st_months
                                ]
                                station_runs = plan_workflow_runs(
                                    st_inds,
                                    configs=configs,
                                    indicator_dates=st_dates or None,
                                    indicator_months=st_months or None,
                                    indicator_windows=self.indicator_windows,
                                    output_windows=self.output_windows,
                                    output_dates=self.output_dates or None,
                                    backfill_days=self.backfill_days,
                                    cover_days=self.cover_days,
                                    reference_date=self.reference_date,
                                    date_order=self.date_order,
                                )
                    for index, item in enumerate(station_runs):
                        pending_runs = station_runs[index:]
                        if callable(self._budget_guard):
                            _ind_guard_msg = str(self._budget_guard() or "").strip()
                            if _ind_guard_msg:
                                self._budget_stopped_reason = _ind_guard_msg
                                _emit("budget_stop", reason=_ind_guard_msg, indicator=item.get("indicator", ""))
                                self._emit_skipped_download_plans(station_runs[index:], _emit)
                                self._mark_plan_skipped(station_runs[index:], _emit, "安全点软刹车（留待下轮续传）")
                                break
                        if hasattr(session, "wait_if_pause_requested"):
                            if not await session.wait_if_pause_requested():
                                self._stopped = True
                        if self._stopped or session._cancel_requested or self._failed:
                            self._emit_skipped_download_plans(runs[index:], _emit)
                            self._mark_plan_skipped(runs[index:], _emit, "任务已停止")
                            break
                        keys = slot_keys_for_item(item)
                        skip_reason = self._skip_reason(keys)
                        if skip_reason:
                            self._summary["skipped"] += 1
                            if skip_reason == "已成功":
                                self._mark_slots(keys, "success")
                            _emit(
                                "indicator_status",
                                indicator=item.get("indicator"),
                                slot=keys[0] if keys else "",
                                slots=keys,
                                status="skipped",
                                retry=0,
                                message=skip_reason,
                            )
                            _emit(
                                "task_step", step=index + 1, total=len(runs), phase="indicator",
                                name=item.get("indicator"), status="skip", message=skip_reason,
                                target_date=self._item_target_text(item),
                            )
                            continue
                        mode = item["mode"]
                        dates = item["dates"]
                        if mode == "replay" and dates:
                            _emit(
                                "task_window",
                                date=dates[0].isoformat(),
                                index=runs.index(item) + 1,
                                total=len(runs),
                            )
                        step_idx += 1
                        # 真实硬件多站/单站采集中途校验：若 Windows 悄悄切网或断网，立刻中止本站，防止串站数据污染
                        if (
                            self._active_station_ssid
                            and not (self._hardware_provider is not None and getattr(self._hardware_provider, "is_virtual", False))
                        ):
                            try:
                                from spider_gd.infrastructure.hardware_lease import run_hardware_blocking
                                from spider_gd.infrastructure.network.wifi_connector import WifiConnector

                                _wc = WifiConnector()
                                _iface = self._wifi_interface_name
                                _cur_ssid = await run_hardware_blocking(
                                    lambda: _wc.current_ssid(_iface) if _iface else _wc.current_ssid()
                                )
                                if _cur_ssid != self._active_station_ssid:
                                    await asyncio.sleep(1.0)
                                    _cur_ssid = await run_hardware_blocking(
                                        lambda: _wc.current_ssid(_iface) if _iface else _wc.current_ssid()
                                    )
                                if _cur_ssid != self._active_station_ssid:
                                    _drift_msg = (
                                        f"采集中途 Wi-Fi 偏离目标场站（期望 {self._active_station_ssid}，"
                                        f"当前 {_cur_ssid or '未连接'}），已中止本站防止串站污染"
                                    )
                                    _emit("station_wifi", name=self._active_station_name, ok=False, message=_drift_msg)
                                    self._record_failure(_drift_msg, stop=False)
                                    self._emit_skipped_download_plans(station_runs[index:], _emit)
                                    self._mark_plan_skipped(station_runs[index:], _emit, _drift_msg)
                                    break
                            except Exception as _ssid_exc:
                                logger.debug("中途 SSID 核验跳过（读取异常）: {}", _ssid_exc)
                        outcome = await self._run_with_retries(item, step_idx, total_steps, _emit, keys)
                        if self._budget_stopped_reason:
                            self._emit_skipped_download_plans(station_runs[index + 1:], _emit)
                            self._mark_plan_skipped(station_runs[index + 1:], _emit, "安全点软刹车（留待下轮续传）")
                            break
                        if outcome == "fatal":
                            if self._stopped or session._cancel_requested:
                                self._emit_skipped_download_plans(runs[index + 1:], _emit)
                                self._mark_plan_skipped(runs[index + 1:], _emit, "用户取消")
                            break
                    for key in self._rolled:
                        self._rolled[key] += self._summary[key]
                    if self._budget_stopped_reason:
                        if isinstance(station, dict):
                            self._station_results.append({
                                "name": str(station.get("name") or ""),
                                "status": "ran",
                                "reason": self._budget_stopped_reason,
                            })
                            for rest_st in stations[station_index + 1:]:
                                if isinstance(rest_st, dict):
                                    self._station_results.append({
                                        "name": str(rest_st.get("name") or ""),
                                        "status": "skipped",
                                        "reason": "安全点软刹车（留待下轮续传）",
                                    })
                        break
                    # 公有数据模式（any_one）：任一可用场站全部成功即收工，剩余场站无需再跑
                    any_one_done = (
                        self._station_mode == "any_one"
                        and isinstance(station, dict)
                        and not self._failed
                        and not self._stopped
                        and not session._cancel_requested
                        and self._summary["failed"] == 0
                    )
                    if any_one_done:
                        winner = str(station.get("name") or "")
                        self._station_results.append({"name": winner, "status": "ran", "reason": ""})
                        for rest in stations[station_index + 1:]:
                            if isinstance(rest, dict):
                                self._station_results.append({
                                    "name": str(rest.get("name") or ""),
                                    "status": "skipped",
                                    "reason": f"公有数据已由 {winner or '前序场站'} 完成",
                                })
                        self._emit_terminal(_emit, station_failed=False)
                        break
                    if self._close_station(
                        station, station_index, len(stations), _emit,
                        failed=bool(self._failed),
                    ) == "stop":
                        break
                if not self._terminal_sent:
                    self._defer_terminal = False
                    if self._stopped or session._cancel_requested:
                        _emit("task_error", error=self._failure_reason or "用户中止")
                        self._task_error_emitted = True
                        self._terminal_sent = True
                    else:
                        self._emit_terminal(_emit)
            except Exception as exc:
                if self._stopped or session._cancel_requested:
                    self._stopped = True
                    self._emit_skipped_download_plans(pending_runs, _emit)
                    self._mark_plan_skipped(pending_runs, _emit, "用户取消")
                    for key in self._rolled:
                        self._rolled[key] += self._summary[key]
                    self._close_station(
                        station, station_index, len(stations), _emit, failed=False,
                    )
                else:
                    self._defer_terminal = False
                    self._record_failure(str(exc))
                    if not self._terminal_sent:
                        _emit("task_error", error=str(exc))
                        self._task_error_emitted = True
                        self._terminal_sent = True
            finally:
                with contextlib.suppress(Exception):
                    self._emit_station_report(_emit)
                cleanup_interrupted = False
                if self._auth_proof_cleanup:
                    cleanup = asyncio.gather(*self._auth_proof_cleanup, return_exceptions=True)
                    loop = asyncio.get_running_loop()
                    deadline = loop.time() + _AUTH_PROOF_CLEANUP_DEADLINE
                    while True:
                        remaining = deadline - loop.time()
                        try:
                            if remaining <= 0:
                                raise TimeoutError
                            # Repeated disconnects must not cancel remote disposal or
                            # release the hardware lease while it is still in flight.
                            await asyncio.wait_for(asyncio.shield(cleanup), timeout=remaining)
                            break
                        except TimeoutError:
                            # Hard deadline: abandon wedged cleanup, still release the
                            # lease / finish indicator pages below.
                            cleanup.cancel()
                            logger.warning(
                                "场站认证监视清理超过 {}s，放弃剩余清理以释放硬件租约",
                                _AUTH_PROOF_CLEANUP_DEADLINE,
                            )
                            break
                        except asyncio.CancelledError:
                            cleanup_interrupted = True
                    self._auth_proof_cleanup.clear()
                with contextlib.suppress(Exception):
                    await self._finish_indicator_pages()
                session._active_runner = None
                if cleanup_interrupted:
                    raise asyncio.CancelledError

    def _close_station(self, station, index: int, total: int, _emit, *, failed: bool, count_failure: bool = False) -> str:
        """记下这一站的结果，并决定后面的站还跑不跑。

        Args:
            station: 当前场站。没有场站队列时为 None。
            index: 从 0 开始。
            total: 场站数。
            _emit: 任务事件回调。
            failed: 这一站没有跑完。
            count_failure: 登录还没进入指标时失败，要单独记一次失败。

        Returns:
            str: ``station_followup`` 的结果。``stop`` 时调用方要结束循环。
        """
        from spider_gd.core.ukey_plan import station_followup

        session = self._shared_session
        user_cancelled = bool(self._stopped or (session and getattr(session, "_cancel_requested", False)))
        name = station.get("name", "") if isinstance(station, dict) else ""
        action = station_followup(
            user_cancelled=user_cancelled,
            station_failed=bool(failed) and not user_cancelled,
            more_stations=index < total - 1,
        )
        if not user_cancelled and not failed:
            message = (
                f"成功 {self._summary['success']} 项，失败 {self._summary['failed']} 项，"
                f"跳过 {self._summary['skipped']} 项"
            )
            _emit("task_summary", **self._summary, message=message)
        if isinstance(station, dict):
            if user_cancelled:
                self._station_results.append({
                    "name": name, "status": "cancelled",
                    "reason": "用户取消，已完成项保留",
                    "counts": dict(self._summary),
                })
                self._station_results.extend(
                    {"name": item.get("name", ""), "status": "skipped",
                     "reason": "任务已停止（用户取消）"}
                    for item in self._station_queue[index + 1:]
                )
            elif failed:
                self._station_results.append({
                    "name": name,
                    "status": "failed",
                    "reason": self._failure_reason or "场站执行失败",
                })
                if count_failure:
                    self._rolled["failed"] += 1
            else:
                self._station_results.append({"name": name, "status": "ran", "reason": ""})
        if action == "stop":
            self._failure_reason = "用户取消"
            self._defer_terminal = False
            if not self._terminal_sent:
                _emit("task_error", error=self._failure_reason or "用户中止")
                self._task_error_emitted = True
            self._terminal_sent = True
            return action
        if action == "next":
            _emit(
                "station_done",
                name=name,
                index=index + 1,
                total=total,
                message=f"场站 {name} 的指标已完成，准备切换下一个场站",
            )
            self._login_done = False
            self._failed = False
            return action
        if action == "continue":
            self._login_done = False
            self._failed = False
            return action
        self._emit_terminal(_emit, station_failed=bool(failed) and not user_cancelled)
        return action

    def _emit_terminal(self, _emit, *, station_failed: bool = False) -> None:
        """所有场站都有了结果之后，再发一次任务结束。"""
        if self._terminal_sent:
            return
        self._defer_terminal = False
        self._emit_station_report(_emit)
        ran = any(row.get("status") == "ran" for row in self._station_results)
        cancelled = any(row.get("status") == "cancelled" for row in self._station_results)
        unfinished = station_failed or any(
            row.get("status") in {"failed", "skipped", "cancelled"}
            for row in self._station_results
        )
        if cancelled or (not ran and unfinished):
            _emit("task_error", error="用户取消" if cancelled else self._failure_reason or "没有场站执行成功")
            self._terminal_sent = True
            self._task_error_emitted = True
            return
        failed = self._rolled["failed"]
        message = (
            f"成功 {self._rolled['success']} 项，失败 {failed} 项，"
            f"跳过 {self._rolled['skipped']} 项"
        )
        _emit(
            "task_done",
            name=self.name,
            success=self._rolled["success"],
            failed=failed,
            skipped=self._rolled["skipped"],
            message=message,
        )
        self._terminal_sent = True

    def _emit_station_report(self, _emit) -> None:
        """把已跳过和已执行的场站一起写进结果。"""
        rows = [
            *self._skipped_stations,
            *self._station_results,
        ]
        if rows and not self._station_report_sent:
            self._station_report_sent = True
            _emit("station_report", stations=rows)

    async def _drop_station_session(self) -> None:
        """清掉上一场站的登录 Cookie 与源存储，并复位活跃场站记录，防止不同 U-Key 串台。"""
        session = self._shared_session
        clear_origin = getattr(session, "clear_origin_session", None) if session is not None else None
        if callable(clear_origin):
            with contextlib.suppress(Exception):
                await clear_origin()
        else:
            context = getattr(getattr(session, "page", None), "context", None)
            if context is not None:
                with contextlib.suppress(Exception):
                    await context.clear_cookies()
            clear_active = getattr(session, "clear_active_session", None) if session is not None else None
            if callable(clear_active):
                clear_active()
        self._login_done = False

    async def _use_station(self, station: dict, index: int, total: int) -> str:
        """切换到指定场站的证书密码，并连接它的 WiFi。

        Args:
            station: 含 ``name``、``cert_password``、``wifi_ssid``、``wifi_password``。
            index: 从 0 开始的序号。
            total: 本次要执行的场站数。

        Returns:
            str: ``ok`` 继续采集，``skip`` 跳过这一站，``stop`` 停止整个任务。

        Examples:
            >>> import asyncio
            >>> runner = TaskRunner({"name": "t", "_unattended": True}, station_queue=[{"name": "阳江", "cert_password": "pin"}])
            >>> asyncio.run(runner._use_station(runner._station_queue[0], 0, 1))
            'ok'
            >>> runner._cert_password
            'pin'
        """
        name = str(station.get("name") or "").strip()
        self._active_station_name = name
        cert_password = str(station.get("cert_password") or "").strip()
        if cert_password:
            self._cert_password = cert_password
        self._current_station = dict(station)
        if self._shared_session is not None:
            self._shared_session._station_org_name = str(station.get("org_name") or "").strip()
        should_scope_dir = (
            bool(name)
            and self._station_mode != "any_one"
            and (
                total > 1
                or bool(self.config.get("_scope_station_dir"))
                or bool(self.config.get("ukey_station_ids"))
                or str(self.config.get("builtin_role") or "").strip().lower() == "private"
            )
        )
        self._current_station_name = name
        dyn_tpl = str(self.config.get("_dynamic_path_template") or "").strip()
        struct_txt = str(self.config.get("path_structure") or "").strip()
        dyn_uses_station = False
        struct_uses_station = "{场站}" in struct_txt or "{STATION}" in struct_txt
        if dyn_tpl:
            from spider_gd.core.output_paths import template_uses_dynamic_scope

            dyn_uses_station, _ = template_uses_dynamic_scope(dyn_tpl)
        if should_scope_dir and struct_uses_station:
            # path_structure 里已显式写了 {场站} 占位符（预览阶段渲染为「默认场站」），
            # 运行时直接把路径中的「默认场站」替换为当前真实场站名，不额外前置目录。
            from spider_gd.core.output_paths import sanitize_segment

            seg = sanitize_segment(name)
            if seg:
                def _swap_station(raw_path: str) -> str:
                    parts = [seg if p == "默认场站" else p for p in Path(raw_path).parts]
                    return str(Path(*parts)) if parts else raw_path

                if not hasattr(self, "_output_dirs_base"):
                    self._output_dirs_base = self.output_dirs
                    self._indicator_dirs_base = dict(self.indicator_dirs)
                target = validate_write_path(_swap_station(self._download_root), "场站下载目录")
                target.mkdir(parents=True, exist_ok=True)
                self.download_dir = str(target)
                self.output_dirs = {
                    indicator: {
                        key: _swap_station(path)
                        for key, path in mapping.items()
                    }
                    for indicator, mapping in self._output_dirs_base.items()
                }
                self.indicator_dirs = {
                    key: _swap_station(path)
                    for key, path in self._indicator_dirs_base.items()
                }
        elif should_scope_dir and not dyn_uses_station:
            from spider_gd.core.output_paths import sanitize_segment, station_scoped_path

            seg = sanitize_segment(name)
            root_path = Path(self._download_root)
            target_path = root_path if root_path.name == seg else root_path / seg
            target = validate_write_path(target_path, "场站下载目录")
            target.mkdir(parents=True, exist_ok=True)
            self.download_dir = str(target)
            if not hasattr(self, "_output_dirs_base"):
                self._output_dirs_base = self.output_dirs
                self._indicator_dirs_base = dict(self.indicator_dirs)
            self.output_dirs = {
                indicator: {
                    key: station_scoped_path(self._download_root, name, path)
                    for key, path in mapping.items()
                }
                for indicator, mapping in self._output_dirs_base.items()
            }
            self.indicator_dirs = {
                key: station_scoped_path(self._download_root, name, path)
                for key, path in self._indicator_dirs_base.items()
            }
        self._on_event({
            "event": "station_start",
            "name": name,
            "index": index + 1,
            "total": total,
            "message": name,
        })
        ssid = str(station.get("wifi_ssid") or "").strip()
        if not ssid:
            return "ok"
        outcome = await self._connect_station_wifi(name, ssid, str(station.get("wifi_password") or ""))
        return outcome

    def _schedule_prewake_station(self, next_station: dict | None, _emit) -> None:
        """WiFi 优先：仅在本地扫不到下一站 SSID 时，才静默请求可选工作台预唤醒。"""
        if self._hardware_provider is not None and getattr(self._hardware_provider, "is_virtual", False):
            return
        client = self._workbench_client
        if client is None or not getattr(client, "enabled", True):
            return
        if not isinstance(next_station, dict):
            return
        next_ssid = str(next_station.get("wifi_ssid") or "").strip()
        next_name = str(next_station.get("name") or "").strip()
        next_pass = str(next_station.get("wifi_password") or "")
        if not next_ssid or next_ssid in self._prewoken_ssids:
            return
        self._prewoken_ssids.add(next_ssid)

        async def _run_prewake() -> None:
            try:
                # 若随身 WiFi 本身已经开机在线并能搜到，完全无需惊动工作台
                from spider_gd.infrastructure.network.wifi_connector import WifiConnector

                def _already_visible() -> bool:
                    try:
                        conn = WifiConnector()
                        iface = self._wifi_interface_name
                        cur = conn.current_ssid(iface) if iface else conn.current_ssid()
                        if cur and cur.strip() == next_ssid:
                            return True
                        nets = conn.list_networks(iface) if iface else conn.list_networks()
                        return next_ssid in {item.ssid.strip() for item in nets if item.ssid}
                    except Exception:
                        return False

                if await asyncio.to_thread(_already_visible):
                    logger.debug("下一站随身 WiFi {} 已在线可见，跳过工作台预唤醒", next_ssid)
                    return

                res = await asyncio.to_thread(
                    client.prewake_by_ssid,
                    next_ssid,
                    name=next_name,
                    wifi_password=next_pass,
                )
                if res.ok:
                    _emit(
                        "station_wifi",
                        name=next_name or next_ssid,
                        ok=True,
                        message=f"工作台预唤醒下一站 {next_name or next_ssid}：{res.message or res.status}",
                    )
            except Exception as exc:
                # 工作台仅为可选兜底外设，预唤醒不可达时静默降级，不打断当前站
                logger.debug("下一站工作台预唤醒跳过 ({}): {}", next_ssid, exc)

        try:
            task = asyncio.create_task(_run_prewake())
            self._prewake_tasks.append(task)
        except RuntimeError:
            return

    async def _connect_station_wifi(self, name: str, ssid: str, password: str) -> str:
        """连已保存的热点。纯软件模式走虚拟 Provider（支持联动本地模拟工作台唤醒）；真实模式按需唤醒再连。"""
        if self._hardware_provider is not None and getattr(self._hardware_provider, "is_virtual", False):
            ok, msg = await asyncio.to_thread(
                self._hardware_provider.connect_station_wifi,
                station_name=name,
                ssid=ssid,
                password=password,
                interface_name=self._wifi_interface_name,
                workbench_client=self._workbench_client,
            )
            self._on_event({
                "event": "station_wifi",
                "name": name,
                "ok": bool(ok),
                "message": msg,
            })
            if ok:
                logger.info("纯软件切网闭环成功：{} ({}) -> {}", name, ssid, msg)
                return "ok"
            self._station_results.append({
                "name": name, "status": "skipped", "reason": msg,
            })
            return "skip"

        import time

        from spider_gd.infrastructure.hardware_lease import run_hardware_blocking
        from spider_gd.infrastructure.network.wifi_connector import WifiConnectOptions, WifiConnector
        from spider_gd.infrastructure.network.wifi_wait import wait_for_saved_ssid, wifi_wait_budget

        connector = WifiConnector()
        iface = self._wifi_interface_name
        workbench = self._workbench_client
        pauses = 0

        def cancelled() -> bool:
            session = self._shared_session
            return bool(self._stopped or (session and getattr(session, "_cancel_requested", False)))

        def scan_visible() -> list[str]:
            try:
                try:
                    networks = (
                        connector.list_networks(iface, active_scan=True)
                        if iface
                        else connector.list_networks(active_scan=True)
                    )
                except TypeError:
                    networks = connector.list_networks(iface) if iface else connector.list_networks()
                return [item.ssid for item in networks]
            except Exception:
                return []

        def read_current_ssid() -> str:
            return connector.current_ssid(iface) if iface else connector.current_ssid()

        async def _refresh_routes_for_ssid() -> tuple[bool, str]:
            if self._route_refresher is None:
                return True, ""
            try:
                r_ok, r_msg, _ = await run_hardware_blocking(self._route_refresher, ssid)
                if r_msg and "未配置" not in r_msg:
                    self._on_event({
                        "event": "station_wifi",
                        "name": name,
                        "ok": bool(r_ok),
                        "message": f"专网路由同步：{r_msg}",
                    })
                if not r_ok:
                    return False, f"专网路由刷新失败：{r_msg or '路由未就绪'}"
                return True, r_msg or ""
            except Exception as exc:
                logger.warning("切换场站 {} ({}) 后刷新双网卡路由失败: {}", name, ssid, exc)
                return False, f"专网路由刷新异常：{exc}"

        while pauses < 3:
            try:
                current = await run_hardware_blocking(read_current_ssid)
            except Exception:
                current = ""
            if current and current == ssid:
                r_ok, r_err = await _refresh_routes_for_ssid()
                if not r_ok:
                    self._station_results.append({
                        "name": name, "status": "failed", "reason": r_err,
                    })
                    self._record_failure(r_err, stop=False)
                    return "skip"
                self._active_station_ssid = ssid
                self._on_event({
                    "event": "station_wifi",
                    "name": name,
                    "ok": True,
                    "message": f"已连接目标 WiFi: {ssid}",
                })
                return "ok"

            self._on_event({
                "event": "station_wifi",
                "name": name,
                "ok": False,
                "message": "扫描",
            })

            wait_budget = wifi_wait_budget(self._unattended)
            workbench_note = ""
            if workbench is not None and getattr(workbench, "enabled", True):
                initial_visible = await run_hardware_blocking(scan_visible)
                if ssid not in {item.strip() for item in initial_visible if item}:
                    self._on_event({
                        "event": "station_wifi",
                        "name": name,
                        "ok": False,
                        "message": f"未搜到 {ssid}，正在调用工作台动态唤醒...",
                    })
                    wake_res = await run_hardware_blocking(
                        workbench.wake_by_ssid,
                        ssid,
                        name=name,
                        wifi_password=password,
                        cancelled=cancelled,
                    )
                    if wake_res.status == "cancelled":
                        self._stopped = True
                        return "stop"
                    slot_hint = f" (槽{wake_res.slot_id})" if wake_res.slot_id else ""
                    self._on_event({
                        "event": "station_wifi",
                        "name": name,
                        "ok": False,
                        "message": f"工作台返回{slot_hint}：{wake_res.message or wake_res.status}",
                    })
                    if wake_res.status in {"empty", "not_found"}:
                        workbench_note = wake_res.message or f"工作台未找到热点 {ssid}"
                        if self._unattended:
                            wait_budget = min(wait_budget, 8.0)

            result = await run_hardware_blocking(
                wait_for_saved_ssid,
                ssid,
                visible=scan_visible,
                connect=lambda: connector.prepare(
                    WifiConnectOptions(ssid=ssid, password=password, interface_name=iface)
                ).ok,
                timeout_sec=wait_budget,
                clock=time.monotonic,
                sleeper=time.sleep,
                cancelled=cancelled,
            )
            reason = result.reason or result.status
            if not result.ok and workbench_note:
                reason = f"{workbench_note}；{reason}"
            self._on_event({
                "event": "station_wifi",
                "name": name,
                "ok": result.ok,
                "message": reason,
            })
            if result.status == "cancelled":
                self._stopped = True
                return "stop"
            if result.ok:
                r_ok, r_err = await _refresh_routes_for_ssid()
                if not r_ok:
                    self._station_results.append({
                        "name": name, "status": "failed", "reason": r_err,
                    })
                    self._record_failure(r_err, stop=False)
                    return "skip"
                self._active_station_ssid = ssid
                return "ok"
            if self._unattended or self._wait_continue is None:
                self._station_results.append({
                    "name": name, "status": "skipped", "reason": reason,
                })
                return "skip"
            self._on_event({
                "event": "error_pause",
                "message": reason,
                "kind": "wifi",
            })
            continued = await self._wait_continue()
            session = self._shared_session
            skipped = bool(session and getattr(session, "consume_station_skip", lambda: False)())
            if skipped:
                self._station_results.append({
                    "name": name, "status": "skipped", "reason": reason,
                })
                return "skip"
            if not continued:
                self._stopped = True
                return "stop"
            pauses += 1
        self._station_results.append({
            "name": name, "status": "skipped", "reason": "未搜到已保存的热点，请检查设备电源",
        })
        return "skip"

    def _effective_target_origin(self) -> str:
        session = getattr(self, "_shared_session", None)
        if session is not None:
            cfg = getattr(session, "_config", None)
            if isinstance(cfg, dict):
                origin = str(cfg.get("target_origin") or "").strip().rstrip("/")
                if origin:
                    return origin
        return str(self.config.get("_target_origin") or "").strip().rstrip("/")

    def _rewrite_mock_origin(self, url: str) -> str:
        raw = str(url or "").strip()
        if not raw:
            return raw
        target_origin = self._effective_target_origin()
        if not target_origin or not target_origin.startswith(("http://", "https://")):
            return raw
        from urllib.parse import urlsplit

        target_host = (urlsplit(target_origin).hostname or "").lower()
        if not target_host or target_host == "pm.gd.csg.cn":
            return raw
        for prod_prefix in ("https://pm.gd.csg.cn", "http://pm.gd.csg.cn"):
            if raw.startswith(prod_prefix):
                return target_origin + raw[len(prod_prefix):]
        return raw

    async def _return_to_login_page(self) -> None:
        """打开任务入口页，让下一场站重新走登录。

        Returns:
            None: 页面跳转失败时只记一条说明，不中断任务。

        Examples:
            >>> TaskRunner({"name": "t"})._shared_session is None
            True
        """
        session = self._shared_session
        if session is None or getattr(session, "page", None) is None:
            return
        url = self._rewrite_mock_origin(
            str(self.config.get("start_page") or "https://pm.gd.csg.cn/portal/#/home")
        )
        try:
            await session.page.goto(url, wait_until="domcontentloaded")
            self._on_event({
                "event": "station_switch",
                "message": "已回到登录页，准备登录下一个场站",
            })
        except Exception as exc:
            self._on_event({
                "event": "station_switch",
                "message": f"打开登录页失败：{exc}",
            })

    async def _cleanup_between_indicators(self):
        """一次指标结束后回到门户工作台，并关掉这次打开的业务页。"""
        await self._finish_indicator_pages()

    async def _prepare_browser(self) -> None:
        """任务开始前只留一个可用的门户工作台。

        重复的 ``portal/#/powerEnterprise`` 和上次留下的业务页关掉。
        用户自己打开的其它页面留着。一个有菜单的工作台都没有时，不把业务页导航成门户。

        Returns:
            None: 绑定页改到工作台，或留给登录流程的空白/首页。

        Examples:
            >>> TaskRunner({"name": "t"})._workbench_page is None
            True
        """
        from workbench_tabs import choose_workbench, page_role

        context = self._context
        if context is None:
            self._kept_pages = set(self._shared_pages)
            self._protected_pages = set(self._kept_pages)
            return
        origin_opt = self._effective_target_origin()
        pages = [
            page for page in list(getattr(context, "pages", []) or [])
            if self._page_open(page)
        ]
        workbenches = [page for page in pages if page_role(self._url(page), allowed_origin=origin_opt) == "workbench"]
        scored = [(page, await self._workbench_score(page)) for page in workbenches]
        chosen = choose_workbench(scored)
        for page in pages:
            role = page_role(self._url(page), allowed_origin=origin_opt)
            if page is chosen:
                continue
            if role == "business" or role == "workbench":
                await self._close_page(page)
        if chosen is None:
            remaining = [
                page for page in list(getattr(context, "pages", []) or [])
                if self._page_open(page)
            ]
            portals = [page for page in remaining if "/portal" in self._url(page)]
            bound_non_blank = [
                page for page in self._shared_pages
                if page in remaining
                and self._url(page) not in ("", "about:blank")
                and page_role(self._url(page), allowed_origin=origin_opt) != "business"
            ]
            blanks = [page for page in remaining if self._url(page) in ("", "about:blank")]
            others = [page for page in remaining if page_role(self._url(page), allowed_origin=origin_opt) != "business"]
            if portals:
                chosen = portals[0]
            elif bound_non_blank:
                chosen = bound_non_blank[0]
            elif blanks:
                chosen = blanks[0]
            elif others:
                chosen = others[0]
            else:
                chosen = await self._open_fresh_page()
        self._workbench_page = (
            chosen if chosen is not None and page_role(self._url(chosen), allowed_origin=origin_opt) == "workbench" else None
        )
        live = [
            page for page in list(getattr(context, "pages", []) or [])
            if self._page_open(page)
        ]
        if chosen is not None and all(page is not chosen for page in live):
            live.append(chosen)
        self._kept_pages = set(live)
        self._protected_pages = set(live)
        if chosen is None:
            return
        self._bind_session_page(chosen)
        await self._activate(chosen)
        logger.info("任务开始前使用页面: {}", self._url(chosen))

    async def _finish_indicator_pages(self) -> None:
        """关掉这次执行打开的页面，回到任务开始前留下的工作台。

        暂停期间不会走到这里。等人继续跑完、失败或取消后才关业务页。

        Returns:
            None: 绑定页回到工作台。没有可留的页面时保持原样。

        Examples:
            >>> TaskRunner({"name": "t"})._kept_pages == set()
            True
        """
        from workbench_tabs import page_role

        if not self._kept_pages or self._context is None:
            return
        candidates: list = []
        pool = list(getattr(self._context, "pages", []) or []) + list(self._shared_pages)
        for page in pool:
            if any(page is item for item in candidates):
                continue
            candidates.append(page)
        for page in candidates:
            if page in self._kept_pages or not self._page_open(page):
                continue
            await self._close_page(page)
        workbench = self._workbench_page
        if workbench is not None and not self._page_open(workbench):
            workbench = None
            self._workbench_page = None
        origin_opt = self._effective_target_origin()
        if workbench is None:
            for page in self._kept_pages:
                if self._page_open(page) and page_role(self._url(page), allowed_origin=origin_opt) == "workbench":
                    workbench = page
                    self._workbench_page = page
                    break
        target = workbench
        if target is None:
            for page in self._kept_pages:
                if self._page_open(page):
                    target = page
                    break
        if target is None:
            return
        self._bind_session_page(target)
        await self._activate(target)
        await self._dismiss_workbench_popups()

    async def _dismiss_workbench_popups(self) -> None:
        """进入或重新绑定工作台后，关掉不改业务状态的弹窗。

        不在工作台时直接返回。关不掉时暂停整个任务。

        Returns:
            None: 弹窗已处理，或当前不是工作台。

        Examples:
            >>> TaskRunner._dismiss_workbench_popups.__name__
            '_dismiss_workbench_popups'
        """
        from workbench_tabs import is_workbench_url

        page = self._workbench_page if self._page_open(self._workbench_page) else None
        if page is None and self._shared_pages:
            index = min(self._current_page_idx, len(self._shared_pages) - 1)
            page = self._shared_pages[index]
        if page is None or not self._page_open(page) or not is_workbench_url(self._url(page), allowed_origin=self._effective_target_origin()):
            return
        runner = WorkflowRunner(
            {"name": "工作台", "steps": []}, download_dir=self.download_dir,
        )
        runner.pages = [page]
        runner._wait_continue = self._wait_continue
        runner._on_event = self._on_event or (lambda _event: None)
        try:
            await runner.dismiss_workbench_popups()
        except WorkflowPaused as exc:
            self._record_failure(str(exc), stop=True)

    async def _workbench_score(self, page) -> int:
        """给工作台打分：有结算菜单且已登录的优先。

        Args:
            page: 候选门户页。

        Returns:
            int: 3 表示菜单和登录标记都在，0 表示空壳。

        Examples:
            >>> TaskRunner._workbench_score.__name__
            '_workbench_score'
        """
        menu = await self._probe_visible(page, "text=结算管理")
        logged_in = await self._probe_visible(page, "text=退出登录")
        if menu and logged_in:
            return 3
        if menu:
            return 2
        if logged_in:
            return 1
        return 0

    async def _probe_visible(self, page, selector: str) -> bool:
        """用现有的页面脚本看元素在不在，不创建元素句柄。

        Args:
            page: 要查看的标签。
            selector: 与点击步骤相同的选择器。

        Returns:
            bool: 可见时为 True。读不到时为 False。

        Examples:
            >>> "text=结算管理".startswith("text=")
            True
        """
        from dom_probe import DOM_PROBE_JS

        evaluate = getattr(page, "evaluate", None)
        if not callable(evaluate):
            return False
        try:
            result = evaluate(DOM_PROBE_JS, {"op": "visible", "selector": selector})
            if inspect.isawaitable(result):
                result = await result
            return bool(result)
        except Exception:
            return False

    async def _open_fresh_page(self):
        """新开一个空白页，避免在业务文档上直接打开门户。

        Returns:
            object | None: 新页面。上下文不能开页时为 None。

        Examples:
            >>> callable(TaskRunner._open_fresh_page)
            True
        """
        context = self._context
        new_page = getattr(context, "new_page", None) if context is not None else None
        if not callable(new_page):
            return None
        created = new_page()
        if inspect.isawaitable(created):
            created = await created
        return created

    def _bind_session_page(self, page) -> None:
        """让任务和共享浏览器都绑定到这一页。

        Args:
            page: 要绑定的标签。

        Returns:
            None: 结果写在任务和会话上。

        Examples:
            >>> runner = TaskRunner({"name": "t"})
            >>> page = object()
            >>> runner._bind_session_page(page)
            >>> runner._shared_pages == [page]
            True
        """
        self._shared_pages = [page]
        self._current_page_idx = 0
        context = getattr(page, "context", None)
        if context is not None:
            self._context = context
        session = self._shared_session
        if session is None:
            return
        bind = getattr(session, "_bind_page", None)
        tracked = getattr(session, "_pages", None)
        if callable(bind) and tracked is not None:
            bind(page)
            return
        if tracked is not None:
            session._pages = [page]
            session._current_page_idx = 0

    @contextlib.contextmanager
    def _protect_auth_pause_pages(self, session):
        """仅在本任务的认证暂停/重查期间保留新增人工标签，不收编已有自动化页。"""
        active = session._active_runner
        if session is not self._shared_session or (
            active is not self
            and getattr(active, "_protect_auth_pause_pages", None) != self._protect_auth_pause_pages
        ):
            yield
            return
        context = self._context
        if context is None:
            yield
            return
        before = set(context.pages)

        def protect(page):
            if (page not in before and getattr(page, "context", None) is context
                    and self._page_open(page)):
                self._kept_pages.add(page)
                self._protected_pages.add(page)

        context.on("page", protect)
        try:
            yield
        finally:
            try:
                for page in list(context.pages):
                    protect(page)
            finally:
                context.remove_listener("page", protect)

    async def _recover_station_auth_page(self) -> bool | None:
        """只接管同 Context、同源且唯一认证的页；False 要求继续暂停，None 保留原流程。"""
        from urllib.parse import urlsplit

        from workbench_tabs import page_role

        session = self._shared_session
        if session is None or not getattr(session, "_station_org_name", ""):
            return
        try:
            bound = session.page
        except RuntimeError:
            bound = None
        if bound is None:
            # 绑定页被用户关掉时仍扫描其余候选页；未绑定/加载失败等保留原流程。
            tracked = list(getattr(session, "_pages", []) or [])
            context = getattr(session, "_context", None)
            if not tracked or all(self._page_open(p) for p in tracked) or context is None:
                return
        else:
            context = bound.context
        target = urlsplit(session._config["target_origin"])

        def candidate(page):
            if not self._page_open(page) or getattr(page, "context", None) is not context:
                return False
            url = self._url(page)
            try:
                parts = urlsplit(url)
            except ValueError:
                return False
            return ((parts.scheme, parts.netloc) == (target.scheme, target.netloc)
                    and page_role(url, allowed_origin=session._config["target_origin"]) in {"workbench", "business"})

        # 未绑定或公开登录页仍走原有登录流程，不以其它标签绕过。
        if bound is not None and not candidate(bound):
            return

        def snapshot():
            return {
                page: (getattr(page, "context", None), self._url(page))
                for page in list(context.pages) if self._page_open(page)
            }

        import uuid

        examined = snapshot()
        token = "__spider_station_auth_" + uuid.uuid4().hex
        selector = session._config.get("identity_selector", "")
        changed = False
        watched = []

        def invalidate(*_args):
            nonlocal changed
            changed = True

        def console_changed(message):
            if message.text == token:
                invalidate()

        def stable():
            return (not changed and snapshot() == examined
                    and not session._cancel_requested and not self._stopped)

        async def evidence():
            return {page: await session.check_auth(page) for page in examined if candidate(page)}

        async def stop_watch(page):
            with contextlib.suppress(Exception):
                await asyncio.wait_for(
                    page.evaluate(_STATION_AUTH_PROOF_JS, {
                        "op": "station_auth_stop", "token": token,
                    }),
                    timeout=_AUTH_PROOF_EVAL_TIMEOUT,
                )

        context.on("page", invalidate)
        for page in examined:
            page.on("framenavigated", invalidate)
            page.on("close", invalidate)
            page.on("console", console_changed)
        try:
            # Arm every candidate before reading any auth. A URL snapshot or two
            # scans alone misses an earlier page's identity changing at a later await.
            for page in examined:
                if candidate(page):
                    watched.append(page)  # Also dispose an interrupted/failed installation.
                    if await asyncio.wait_for(
                        page.evaluate(_STATION_AUTH_PROOF_JS, {
                            "op": "station_auth_watch", "token": token, "selector": selector,
                        }),
                        timeout=_AUTH_PROOF_EVAL_TIMEOUT,
                    ) is not True:
                        return False
            initial = await evidence()
            verified = [page for page, auth in initial.items()
                        if auth["state"] == "authenticated"]
            if not stable() or len(verified) != 1:
                return False
            page = verified[0]
            await self._activate(page)
            # Activation is not admission. Re-read all identities/uniqueness, not
            # just the selected page; never bind until the complete proof settles.
            if await evidence() != initial or not stable():
                return False
            for observed in watched:
                if await asyncio.wait_for(
                    observed.evaluate(_STATION_AUTH_PROOF_JS, {
                        "op": "station_auth_flush", "token": token,
                    }),
                    timeout=_AUTH_PROOF_EVAL_TIMEOUT,
                ) is not True:
                    return False
            # All watches/listeners remain live through the LAST awaited flush.
            # No await between this fence and binding/require_auth's successful return.
            # DOM/console evidence is not atomic server auth, nor a shadow-DOM or
            # CSS-animation monitor; any observed identity mutation fails closed.
            if not stable() or not candidate(page):
                return False
            self._kept_pages.add(page)
            self._protected_pages.add(page)
            self._workbench_page = page
            self._bind_session_page(page)
            return True
        except Exception as exc:
            logger.warning("场站认证恢复证据无法确认: {}", exc)
            return False
        finally:
            context.remove_listener("page", invalidate)
            for page in examined:
                page.remove_listener("framenavigated", invalidate)
                page.remove_listener("close", invalidate)
                page.remove_listener("console", console_changed)
            # Awaiting observer teardown here would create another unguarded
            # admission window. Dispose after the decision; run() settles cleanup
            # before releasing the execution/hardware lease, including Cancel.
            for page in watched:
                self._auth_proof_cleanup.add(asyncio.create_task(stop_watch(page)))

    async def _activate(self, page) -> None:
        """把留下的标签设成窗口里选中的那一个。

        Args:
            page: 要激活的页面。

        Returns:
            None: 没有这个方法时直接返回。

        Examples:
            >>> inspect.iscoroutinefunction(TaskRunner._activate)
            True
        """
        bring = getattr(page, "bring_to_front", None)
        if not callable(bring):
            return
        try:
            result = bring()
            if inspect.isawaitable(result):
                await result
        except Exception as exc:
            logger.warning("未能把工作台带到前台: {}", exc)

    @staticmethod
    def _page_open(page) -> bool:
        """页面是否还开着。

        Args:
            page: 标签页。

        Returns:
            bool: 没有关闭时为 True。

        Examples:
            >>> TaskRunner._page_open(None)
            False
        """
        if page is None:
            return False
        try:
            return not page.is_closed()
        except Exception:
            return False

    @staticmethod
    def _url(page) -> str:
        """读取页面地址。

        Args:
            page: 标签页。

        Returns:
            str: 地址。读不到时为空字符串。

        Examples:
            >>> TaskRunner._url(type("P", (), {"url": "https://pm.gd.csg.cn"})())
            'https://pm.gd.csg.cn'
        """
        try:
            return str(getattr(page, "url", "") or "")
        except Exception:
            return ""

    async def _close_page(self, page) -> None:
        """关掉一个标签。失败只记日志。

        Args:
            page: 要关闭的标签。

        Returns:
            None: 关闭结束后返回。

        Examples:
            >>> inspect.iscoroutinefunction(TaskRunner._close_page)
            True
        """
        close = getattr(page, "close", None)
        if not callable(close):
            return
        try:
            result = close()
            if inspect.isawaitable(result):
                await result
        except Exception as exc:
            logger.warning("关闭标签失败: {}", exc)

    async def _execute_bound_workflow(self, runner):
        runner._shared_session = self._shared_session
        runner._protected_pages = self._protected_pages
        runner._workbench_page = self._workbench_page
        if self._shared_session is not None:
            # 登录工作流的最终认证也属于本任务；仅在实际执行作用域暴露暂停保护。
            runner._protect_auth_pause_pages = self._protect_auth_pause_pages
            self._shared_session._active_runner = runner
            self._context.on("page", runner._on_new_page)
        try:
            await runner._execute_steps(self._on_event, self._wait_continue, shared=True)
        finally:
            runner._protect_auth_pause_pages = None
            if (getattr(runner, "_stopped", False)
                    or (self._shared_session and self._shared_session._cancel_requested)):
                self._stopped = True
            if self._shared_session is not None:
                self._context.remove_listener("page", runner._on_new_page)
                self._shared_session._active_runner = self

    async def _run_login_shared(self, step_idx: int, total: int, _emit):
        """共享浏览器模式下的登录：复用已有浏览器/context。"""
        login_cfg = self._load_wf_cfg(self.login_name)
        if not login_cfg:
            self._record_failure(f"登录工作流不存在: {self.login_name}")
            _emit("task_step", step=step_idx, total=total,
                  phase="login", name=self.login_name, status="error",
                  message=f"登录工作流不存在: {self.login_name}")
            _emit("task_error", error=f"登录工作流不存在: {self.login_name}")
            self._task_error_emitted = True
            return

        # 替换占位符（${CERT_PASSWORD} 等）
        import json as _json
        _raw = _json.dumps(login_cfg, ensure_ascii=False)
        for placeholder, val in [("${CERT_PASSWORD}", self._cert_password),
                                  ("${ACCOUNT}", self._account),
                                  ("${ACCOUNT_PASSWORD}", self._account_password)]:
            if val:
                _raw = _raw.replace(placeholder, val)
        login_cfg = _json.loads(_raw)
        login_cfg["_station"] = dict(getattr(self, "_current_station", {}) or {})
        if self._force_station_login:
            login_cfg["_force_login"] = True

        # 执行登录工作流（共享浏览器）—— 每次都重新登录，不依赖 storage_state
        _emit("task_step", step=step_idx, total=total,
              phase="login", name=self.login_name, status="running",
              message="正在登录...")

        runner = WorkflowRunner(
            login_cfg,
            download_dir=self.download_dir,
            headless=self.headless,
            minimized=self.minimized,
        )
        runner.browser = self._browser
        runner.context = self._context
        runner.chrome_proc = None
        runner.pages = self._shared_pages
        runner._current_page_idx = self._current_page_idx

        try:
            await self._execute_bound_workflow(runner)
            # 同步 WorkflowRunner 修改过的 pages
            self._shared_pages = runner.pages
            self._current_page_idx = runner._current_page_idx
            landed = getattr(runner, "_workbench_page", None)
            if landed is not None and self._page_open(landed):
                self._workbench_page = landed
                self._kept_pages.add(landed)
                self._protected_pages.add(landed)
                self._bind_session_page(landed)
            if runner.failed:
                reason = runner.failure_reason or "登录工作流失败"
                self._record_failure(reason)
                _emit("task_step", step=step_idx, total=total,
                      phase="login", name=self.login_name, status="error",
                      message=reason)
                _emit("task_error", error=reason)
                self._task_error_emitted = True
                return
            self._login_done = True
            if self._shared_session is None:
                await self._save_storage_state()
            _emit("task_step", step=step_idx, total=total,
                  phase="login", name=self.login_name, status="done")
        except Exception as exc:
            self._record_failure(str(exc))
            _emit("task_step", step=step_idx, total=total,
                  phase="login", name=self.login_name, status="error",
                  message=str(exc))
            _emit("task_error", error=str(exc))
            self._task_error_emitted = True

    async def _save_storage_state(self) -> None:
        try:
            validate_write_path(self._storage_state_path, "任务登录状态文件")
            self._storage_state_path.parent.mkdir(parents=True, exist_ok=True)
            await self._context.storage_state(path=str(self._storage_state_path))
            logger.info("  已保存登录状态: {}", self._storage_state_path)
        except Exception as exc:
            logger.debug("  保存登录状态失败: {}", exc)

    def _prepare_indicator(
        self, indicator_name: str,
        target_date: date | None,
        repeat_dates: list[date] | None,
        query_month: str | None,
        output_dates: dict[str, list[date]] | None,
    ) -> dict | None:
        """整理指标这次的配置、目录和预期下载文件。

        Args:
            indicator_name: 指标 id。
            target_date: 非循环执行锚定的日期。
            repeat_dates: 按天循环的日期。
            query_month: 按月指标的月份。
            output_dates: 单个导出另配的日期。

        Returns:
            dict | None: 跑指标和列预期文件要用的参数。指标不存在时为 None。
        """
        cfg = self._load_wf_cfg(indicator_name)
        if not cfg:
            return None
        own_dates = {key: list(value) for key, value in (output_dates or {}).items()}
        every_day = sorted({*(repeat_dates or []), *(day for value in own_dates.values() for day in value)})
        looping = every_day or None
        source_cfg = cfg
        profile = read_date_profile(cfg)
        if profile["kind"] == "week" and not any(
            isinstance(step, dict) and step.get("action") == "select_calendar_week"
            for step in cfg.get("steps", [])
        ):
            cfg = apply_date_profile(cfg, "week", profile["start"], profile["end"])
        if looping and not read_date_profile(cfg)["has_repeat"]:
            cfg = apply_date_profile(cfg, "day")
        output_dir_map = output_slot_dirs(
            source_cfg, cfg, self.output_dirs.get(indicator_name, {}), indicator_name,
        )
        from spider_gd.core.custom_filename import templates_for_indicator

        custom_names = output_slot_dirs(
            source_cfg, cfg, templates_for_indicator(self.custom_filenames, indicator_name),
            indicator_name,
        )
        output_repeat_dates = output_slot_dirs(source_cfg, cfg, own_dates, indicator_name)
        if query_month:
            target_text = query_month
            running_message = f"{query_month} 整月"
        elif looping:
            target_text = f"{looping[0].isoformat()} 至 {looping[-1].isoformat()}"
            running_message = f"按日期循环，共 {len(looping)} 天"
        else:
            target_text = target_date.isoformat() if target_date else ""
            running_message = "执行中..."
        if not looping:
            cfg = apply_target_date_to_workflow(cfg, target_date)
        runner_target = looping[0] if looping else target_date
        dir_date: date | None = runner_target if isinstance(runner_target, date) else None
        if query_month and len(query_month) >= 7:
            with contextlib.suppress(Exception):
                dir_date = date(int(query_month[:4]), int(query_month[5:7]), 1)

        output_dir_resolver = None
        struct_txt = str(self.config.get("path_structure") or "").strip()
        struct_root = str(self.config.get("_structure_root") or "").strip()
        if struct_txt and struct_root:
            from spider_gd.core.path_structure import (
                build_structure_dirs,
                resolve_structure,
                structure_uses_date_tokens,
            )
            from spider_gd.core.workflow_outputs import output_specs_or_fallback

            if structure_uses_date_tokens(struct_txt):
                known_inds = list(self.config.get("_structure_known_indicators") or [indicator_name])
                if indicator_name not in known_inds:
                    known_inds.insert(0, indicator_name)
                struct_ssid = str(self.config.get("_structure_ssid") or "")
                station_name = str(getattr(self, "_current_station_name", "") or "")
                outputs_for_struct: dict[str, list] = {}
                for ind_k in known_inds:
                    ind_cfg = source_cfg if ind_k == indicator_name else (self._load_wf_cfg(ind_k) or {})
                    outputs_for_struct[ind_k] = output_specs_or_fallback(ind_cfg, ind_k)
                _date_slot_cache: dict[tuple[str, date], dict[str, str]] = {}

                def _resolve_slot_dir(slot_key: str, when: date) -> str:
                    cur_st = str(getattr(self, "_current_station_name", "") or station_name)
                    ck = (cur_st, when)
                    slot_map = _date_slot_cache.get(ck)
                    if slot_map is None:
                        res = resolve_structure(
                            struct_txt,
                            known_inds,
                            outputs=outputs_for_struct,
                            ssid=struct_ssid,
                            when=when,
                            station=cur_st,
                        )
                        _, flat = build_structure_dirs(struct_root, res)
                        per_ind: dict[str, str] = {}
                        prefix_key = f"{indicator_name}::"
                        for canonical, d_path in flat.items():
                            if canonical.startswith(prefix_key):
                                per_ind[canonical[len(prefix_key):]] = d_path
                        slot_map = output_slot_dirs(source_cfg, cfg, per_ind, indicator_name)
                        _date_slot_cache[ck] = slot_map
                    return slot_map.get(slot_key, "")

                output_dir_resolver = _resolve_slot_dir
                if isinstance(dir_date, date):
                    with contextlib.suppress(Exception):
                        res0 = resolve_structure(
                            struct_txt,
                            known_inds,
                            outputs=outputs_for_struct,
                            ssid=struct_ssid,
                            when=dir_date,
                            station=station_name,
                        )
                        _, flat0 = build_structure_dirs(struct_root, res0)
                        per_ind0 = {
                            canonical[len(f"{indicator_name}::"):]: d_path
                            for canonical, d_path in flat0.items()
                            if canonical.startswith(f"{indicator_name}::")
                        }
                        if per_ind0:
                            output_dir_map = output_slot_dirs(source_cfg, cfg, per_ind0, indicator_name)

        completeness_rule = None
        if self._slot_store is not None:
            with contextlib.suppress(Exception):
                from spider_gd.core.excel_completeness import load_completeness_rules, resolve_indicator_rule

                rules_map = load_completeness_rules(self._slot_store)
                wf_display = str(source_cfg.get("name") or "").strip()
                completeness_rule = resolve_indicator_rule(rules_map, indicator_name, wf_display)

        download_dir = self._indicator_output_dir(indicator_name, target_date=dir_date)
        runner_repeat = list(repeat_dates or []) if output_repeat_dates else looping
        cfg = {**cfg, "_control_name": indicator_name, "steps": list(cfg.get("steps", []))}
        files = plan_download_files(
            cfg,
            indicator=indicator_name,
            download_dir=Path(download_dir),
            output_dirs=output_dir_map,
            repeat_dates=runner_repeat,
            output_repeat_dates=output_repeat_dates,
            target_date=runner_target if isinstance(runner_target, date) else None,
            query_month=query_month,
            custom_filenames=custom_names,
        )
        return {
            "cfg": cfg,
            "download_dir": download_dir,
            "target_date": runner_target,
            "repeat_dates": runner_repeat,
            "query_month": query_month,
            "output_dirs": output_dir_map,
            "output_dir_resolver": output_dir_resolver,
            "completeness_rule": completeness_rule,
            "output_repeat_dates": output_repeat_dates,
            "custom_filenames": custom_names,
            "target_text": target_text,
            "running_message": running_message,
            "needs_login": cfg.get("needs_login", True),
            "files": files,
        }

    def _emit_skipped_download_plans(self, items: list[dict], _emit) -> None:
        """把还没开始跑的指标预期文件发出来。

        Args:
            items: ``plan_workflow_runs`` 剩下的条目。
            _emit: 任务事件回调。
        """
        for item in items:
            dates = list(item.get("dates") or [])
            mode = item.get("mode")
            repeat_dates = dates if mode == "repeat" else None
            anchor = dates[-1] if mode == "month" and dates else (dates[0] if dates else None)
            prepared = self._prepare_indicator(
                str(item.get("indicator") or ""),
                anchor,
                repeat_dates,
                item.get("query_month"),
                item.get("output_dates"),
            )
            if not prepared:
                continue
            for planned in prepared["files"]:
                _emit("file_expected", **planned)

    @staticmethod
    def _item_target_text(item: dict) -> str:
        """给进度列表用的日期说明。

        Args:
            item (dict): 计划条目。

        Returns:
            str: 单日、日期范围或月份。没有日期时为空。

        Examples:
            >>> TaskRunner._item_target_text({"mode": "month", "query_month": "2026-10", "dates": []})
            '2026-10'
        """
        dates = list(item.get("dates") or [])
        if item.get("query_month"):
            return str(item["query_month"])
        if not dates:
            return ""
        if len(dates) == 1:
            return dates[0].isoformat()
        return f"{dates[0].isoformat()} 至 {dates[-1].isoformat()}"

    def _skip_reason(self, keys: list[str]) -> str:
        """判断这条指标要不要跳过。

        Args:
            keys (list[str]): 这条计划覆盖的「指标 × 日期」键。

        Returns:
            str: 跳过原因。不跳过时为空字符串。

        Examples:
            >>> runner = TaskRunner({"name": "t", "_skip_slots": ["a\\t2026-11-01"]})
            >>> runner._skip_reason(["a\\t2026-11-01"])
            '已成功'
        """
        if not keys:
            return ""
        if self._only_slots is not None and not any(key in self._only_slots for key in keys):
            return "不在本次续跑范围"
        if all(key in self._skip_slots for key in keys):
            return "已成功"
        return ""

    def _mark_slots(self, keys: list[str], status: str) -> None:
        """把一组日期键写成同一种结果。

        Args:
            keys (list[str]): ``指标\\t日期``。
            status (str): ``success`` / ``failed`` / ``skipped``。

        Returns:
            None: 没有执行 id 或状态库时只更新内存里的成功集合。

        Examples:
            >>> runner = TaskRunner({"name": "t"})
            >>> runner._mark_slots(["a\\t2026-11-01"], "success")
            >>> "a\\t2026-11-01" in runner._skip_slots
            True
        """
        if status == "success":
            self._skip_slots.update(keys)
        if not self._exec_id or self._slot_store is None:
            return
        for key in keys:
            indicator = key.split("\t", 1)[0]
            try:
                self._slot_store.mark_indicator_slot(self._exec_id, indicator, key, status)
            except Exception as exc:
                logger.warning("记录指标结果失败: {}", exc)

    def _mark_plan_skipped(self, items: list[dict], _emit, message: str) -> None:
        """把还没跑的计划条目标成跳过。

        Args:
            items (list[dict]): 剩下的计划条目。
            _emit: 任务事件回调。
            message (str): 跳过原因。

        Returns:
            None: 只发事件，不改数据库里的成功记录。

        Examples:
            >>> TaskRunner({"name": "t"})._summary["skipped"]
            0
        """
        from task_retry import slot_keys_for_item

        for item in items:
            keys = slot_keys_for_item(item)
            self._summary["skipped"] += 1
            _emit(
                "indicator_status",
                indicator=item.get("indicator"),
                slot=keys[0] if keys else "",
                slots=keys,
                status="skipped",
                retry=0,
                message=message,
            )

    async def _run_with_retries(self, item: dict, step_idx: int, total: int, _emit, keys: list[str]) -> str:
        """按失败类型重试单个指标。

        可重试错误会先关掉多余标签、确认登录，再强制打开工作台。
        HTTP 400 整次任务只允许这样复位一次。第二次 400 停止整个任务。

        Args:
            item (dict): 计划条目。
            step_idx (int): 展示用步骤号。
            total (int): 步骤总数。
            _emit: 任务事件回调。
            keys (list[str]): 这条计划的日期键。

        Returns:
            str: ``ok``、``failed`` 或 ``fatal``。

        Examples:
            >>> TaskRunner({"name": "t", "indicator_retry": 3}).indicator_retry
            3
        """
        from task_retry import FailureKind, classify_failure

        indicator = str(item.get("indicator") or "")
        attempt = 0
        force_reset = False
        relogin_count = 0
        target_text = self._item_target_text(item)
        while True:
            if force_reset:
                try:
                    await self._reset_workbench(_emit)
                except Exception as exc:
                    reason = f"回到工作台失败：{exc}"
                    self._summary["failed"] += 1
                    self._mark_slots(keys, "failed")
                    self._record_failure(reason, stop=True)
                    _emit(
                        "indicator_status", indicator=indicator, slot=keys[0] if keys else "",
                        slots=keys, status="failed", retry=attempt, message=reason,
                    )
                    _emit("task_error", error=reason)
                    self._task_error_emitted = True
                    return "fatal"
                if self._failed:
                    self._summary["failed"] += 1
                    return "fatal"
                force_reset = False
            _emit(
                "indicator_status", indicator=indicator, slot=keys[0] if keys else "",
                slots=keys, status="running", retry=attempt,
                message="执行中..." if attempt == 0 else f"第 {attempt} 次重试",
                target=target_text,
            )
            dates = list(item.get("dates") or [])
            mode = item.get("mode")
            repeat_dates = dates if mode == "repeat" else None
            anchor = dates[-1] if mode == "month" and dates else (dates[0] if dates else None)
            failed, reason = await self._run_indicator_shared(
                indicator, step_idx, total, _emit, anchor, repeat_dates,
                query_month=item.get("query_month"),
                output_dates=item.get("output_dates"),
            )
            if self._stopped or (self._shared_session and self._shared_session._cancel_requested):
                self._mark_plan_skipped([item], _emit, "用户取消")
                return "fatal"
            if not failed:
                self._summary["success"] += 1
                self._mark_slots(keys, "success")
                _emit(
                    "indicator_status", indicator=indicator, slot=keys[0] if keys else "",
                    slots=keys, status="success", retry=attempt, message="成功", target=target_text,
                )
                return "ok"
            kind = classify_failure(reason)
            if kind is FailureKind.GATEWAY_400:
                # 瑞数反爬 HTTP 400 严格单次熔断：首次触发立即停机并自动打包诊断包，
                # 绝不静默清 Cookie 或盲目重试，待排查修复后由操作员手动解除熔断！
                message = await self._handle_ruishu_fuse(
                    _emit, indicator=indicator, reason=reason,
                )
                self._summary["failed"] += 1
                self._mark_slots(keys, "failed")
                self._record_failure(message, stop=True)
                _emit(
                    "indicator_status", indicator=indicator, slot=keys[0] if keys else "",
                    slots=keys, status="failed", retry=attempt, message=message,
                )
                _emit("task_step", step=step_idx, total=total, phase="indicator",
                      name=indicator, status="error", message=message, target_date=target_text)
                _emit("task_error", error=message)
                self._task_error_emitted = True
                return "fatal"
            if kind is FailureKind.AUTH_EXPIRED and self.login_name and relogin_count < self._auth401_max_relogin:
                relogin_count += 1
                _emit(
                    "indicator_status", indicator=indicator, slot=keys[0] if keys else "",
                    slots=keys, status="running", retry=attempt,
                    message=f"登录态失效（{reason}），自动重新登录后重试…",
                )
                await self._drop_station_session()
                clear_inv = getattr(self._shared_session, "clear_session_invalidation", None)
                if callable(clear_inv):
                    clear_inv()
                prev_force = self._force_station_login
                self._force_station_login = True
                try:
                    await self._run_login_shared(step_idx, total, _emit)
                finally:
                    self._force_station_login = prev_force
                if self._failed:
                    from spider_gd.core.ruishu_guard import is_ruishu_400_message

                    if is_ruishu_400_message(self._failure_reason):
                        fuse_msg = await self._handle_ruishu_fuse(
                            _emit, indicator=indicator, reason=self._failure_reason,
                        )
                        self._record_failure(fuse_msg, stop=True)
                    self._summary["failed"] += 1
                    self._mark_slots(keys, "failed")
                    return "fatal"
                cur_station = getattr(self, "_current_station", None)
                if isinstance(cur_station, dict) and callable(
                    getattr(self._shared_session, "record_active_session", None)
                ):
                    self._shared_session.record_active_session(
                        station_name=str(cur_station.get("name") or ""),
                        ukey_serial=str(cur_station.get("device_id") or cur_station.get("ukey_serial") or ""),
                        wifi_ssid=str(cur_station.get("wifi_ssid") or ""),
                    )
                attempt += 1
                continue
            if kind is FailureKind.FATAL:
                self._summary["failed"] += 1
                self._mark_slots(keys, "failed")
                self._record_failure(reason, stop=True)
                _emit(
                    "indicator_status", indicator=indicator, slot=keys[0] if keys else "",
                    slots=keys, status="failed", retry=attempt, message=reason,
                )
                _emit("task_error", error=f"{indicator} 失败: {reason}")
                self._task_error_emitted = True
                return "fatal"
            if kind is FailureKind.RETRYABLE and attempt < self.indicator_retry:
                attempt += 1
                force_reset = True
                _emit(
                    "indicator_status", indicator=indicator, slot=keys[0] if keys else "",
                    slots=keys, status="running", retry=attempt,
                    message=f"第 {attempt} 次重试：{reason}",
                )
                continue
            self._summary["failed"] += 1
            self._mark_slots(keys, "failed")
            self._record_failure(reason, stop=False)
            _emit(
                "indicator_status", indicator=indicator, slot=keys[0] if keys else "",
                slots=keys, status="failed", retry=attempt, message=reason,
            )
            return "failed"

    async def _handle_ruishu_fuse(self, _emit, *, indicator: str = "", reason: str = "") -> str:
        """首次触发瑞数反爬 HTTP 400 时立即全局熔断并自动打包脱敏诊断包。"""
        from spider_gd.core.ruishu_guard import format_ruishu_block_message, trip_ruishu_guard

        page_url = ""
        if self._shared_pages:
            page_url = self._url(self._shared_pages[0])
        elif self._shared_session is not None:
            with contextlib.suppress(Exception):
                page_url = str(getattr(self._shared_session.page, "url", "") or "")

        diag_path, diag_filename = "", ""
        info = {
            "task_name": self.name,
            "station": self._active_station_name,
            "indicator": indicator,
            "url": page_url,
            "reason": reason or "接口返回 HTTP 400（瑞数反爬拦截）",
        }
        if callable(self._on_ruishu_triggered):
            try:
                res = await asyncio.to_thread(self._on_ruishu_triggered, info)
                if isinstance(res, tuple) and len(res) == 2:
                    diag_path, diag_filename = str(res[0] or ""), str(res[1] or "")
            except Exception as exc:
                logger.warning("瑞数熔断自动诊断回调异常: {}", exc)

        entry = trip_ruishu_guard(
            self._slot_store,
            task_name=self.name,
            station=self._active_station_name,
            indicator=indicator,
            url=page_url,
            reason=info["reason"],
            diag_zip_path=diag_path,
            diag_filename=diag_filename,
        )
        msg = format_ruishu_block_message(entry)
        self._stopped = True
        _emit(
            "ruishu_fuse_tripped",
            reason=info["reason"],
            message=msg,
            diag_path=diag_path,
            diag_zip_path=diag_path,
            diag_filename=diag_filename,
            station=self._active_station_name,
            indicator=indicator,
            url=page_url,
        )
        return msg

    async def _reset_workbench(self, _emit) -> None:
        """关掉多余标签，必要时重新登录，再强制打开工作台。

        重试时忽略指标 YAML 里的 ``skip_if_loaded``：必须真的 ``goto`` 一次，
        让被瑞数打过标的文档换成仍保持登录的工作台。

        Args:
            _emit: 任务事件回调。

        Returns:
            None: 回到工作台后返回。登录失败时由登录流程把任务标成失败。

        Raises:
            WorkflowExecutionError: 打开工作台或等待标记超时。

        Examples:
            >>> TaskRunner({"name": "t"})._shared_session is None
            True
        """
        import asyncio
        import time as _time

        from task_retry import DEFAULT_WORKBENCH_URL

        await self._cleanup_between_indicators()
        session = self._shared_session
        if session is not None:
            auth = await session.check_auth()
            if auth.get("state") != "authenticated":
                if self.login_name:
                    self._login_done = False
                    await self._run_login_shared(0, 0, _emit)
                    if self._failed:
                        return
                else:
                    raise WorkflowExecutionError("登录已失效，且任务没有配置登录流程")
        page = self._shared_pages[0] if self._shared_pages else None
        from workbench_tabs import page_role

        origin_opt = self._effective_target_origin()
        if page is None or not self._page_open(page) or page_role(self._url(page), allowed_origin=origin_opt) == "business":
            page = await self._open_fresh_page()
        if page is None:
            raise WorkflowExecutionError("没有可复位的页面")
        url = self._rewrite_mock_origin(str(self.config.get("workbench_url") or DEFAULT_WORKBENCH_URL))
        _emit("page_recovery", message=f"正在回到工作台：{url}")
        await page.goto(url, wait_until="domcontentloaded", timeout=20000)
        self._workbench_page = page
        self._kept_pages.add(page)
        self._protected_pages.add(page)
        self._bind_session_page(page)
        await self._activate(page)
        deadline = _time.monotonic() + 8
        while _time.monotonic() < deadline:
            current = ""
            try:
                current = page.url or ""
            except Exception:
                current = ""
            if "powerEnterprise" in current:
                await self._dismiss_workbench_popups()
                return
            try:
                found = await page.evaluate(
                    "() => !!(document.body && document.body.innerText && document.body.innerText.includes('工作台'))"
                )
            except Exception:
                found = False
            if found:
                return
            await asyncio.sleep(0.25)
        raise WorkflowExecutionError("复位后未看到工作台")

    async def _run_indicator_shared(
        self, indicator_name: str, step_idx: int, total: int, _emit,
        target_date: date | None = None, repeat_dates: list[date] | None = None,
        query_month: str | None = None, output_dates: dict[str, list[date]] | None = None,
    ) -> tuple[bool, str]:
        """共享浏览器模式下执行单个指标。有循环日期时整份流程只走一遍，日期在循环里换。

        这里不决定要不要停掉整个任务，只返回这次成没成。调用方按失败原因重试或继续。

        Args:
            indicator_name (str): 指标 id。
            step_idx (int): 展示用步骤号。
            total (int): 步骤总数。
            _emit: 任务事件回调。
            target_date (date | None): 锚定日期。
            repeat_dates (list[date] | None): 按天循环的日期。
            query_month (str | None): 按月指标的月份。
            output_dates (dict[str, list[date]] | None): 单个导出另配的日期。

        Returns:
            tuple[bool, str]: ``(是否失败, 原因)``。成功时原因为空。

        Examples:
            >>> TaskRunner({"name": "t"}).indicator_retry
            3
        """
        prepared = self._prepare_indicator(
            indicator_name, target_date, repeat_dates, query_month, output_dates,
        )
        if not prepared:
            reason = f"指标不存在: {indicator_name}"
            _emit("task_step", step=step_idx, total=total,
                  phase="indicator", name=indicator_name, status="error",
                  message=reason)
            return True, reason

        _emit("task_step", step=step_idx, total=total,
              phase="indicator", name=indicator_name, status="running",
              message=prepared["running_message"], target_date=prepared["target_text"])

        if self._shared_session is not None and (
            prepared["needs_login"] or (
                self.login_name and getattr(self._shared_session, "_station_org_name", "")
            )
        ):
            # 上个公开门户类指标（如市场运行报告）可能把共享页切到 /portal/#/home，
            # 离开工作台但登录态仍在；已登录时先切回最近一次工作台页再做鉴权检查。
            if self._login_done:
                from spider_gd.core.crawler.shared_browser import is_public_portal_url
                from task_retry import DEFAULT_WORKBENCH_URL

                target_wb_url = getattr(self, "_last_workbench_url", "") or self._rewrite_mock_origin(
                    str(self.config.get("workbench_url") or DEFAULT_WORKBENCH_URL)
                )
                with contextlib.suppress(Exception):
                    cur_page = self._shared_session.page
                    cur_url = str(getattr(cur_page, "url", "") or "")
                    if target_wb_url and is_public_portal_url(cur_url):
                        logger.info(
                            "上个指标停留在门户公开页({})，先切回工作台({})再校验登录态",
                            cur_url,
                            target_wb_url,
                        )
                        await cur_page.goto(
                            target_wb_url,
                            wait_until="domcontentloaded",
                            timeout=15000,
                        )
                        await asyncio.sleep(0.8)
            # 指标未配置登录流程时，未登录只暂停，不转去自动登录。
            self._login_done = await self._shared_session.require_auth(allow_auto=False)
            if self._login_done:
                from workbench_tabs import is_workbench_url

                with contextlib.suppress(Exception):
                    wb_url = str(getattr(self._shared_session.page, "url", "") or "")
                    if wb_url.startswith("http") and is_workbench_url(
                        wb_url, allowed_origin=self._effective_target_origin()
                    ):
                        self._last_workbench_url = wb_url

        runner = WorkflowRunner(
            prepared["cfg"],
            download_dir=prepared["download_dir"],
            headless=self.headless,
            minimized=self.minimized,
            target_date=prepared["target_date"],
            repeat_dates=prepared["repeat_dates"],
            query_month=prepared["query_month"],
            output_dirs=prepared["output_dirs"],
            output_repeat_dates=prepared["output_repeat_dates"],
            custom_filenames=prepared["custom_filenames"],
            date_order=self.date_order,
            budget_guard=self._budget_guard,
            output_dir_resolver=prepared.get("output_dir_resolver"),
            completeness_rule=prepared.get("completeness_rule"),
        )
        # 注入共享浏览器状态
        runner.browser = self._browser
        runner.context = self._context
        runner.chrome_proc = None
        runner.pages = self._shared_pages
        runner._current_page_idx = self._current_page_idx
        runner._auto_relogin_on_expiry = bool(self.login_name)

        try:
            await self._execute_bound_workflow(runner)
            # 同步修改过的 pages
            self._shared_pages = runner.pages
            self._current_page_idx = runner._current_page_idx
            if getattr(runner, "_budget_stopped_reason", ""):
                self._budget_stopped_reason = runner._budget_stopped_reason
            if runner.failed:
                reason = runner.failure_reason or f"{indicator_name} 工作流失败"
                _emit("task_step", step=step_idx, total=total,
                      phase="indicator", name=indicator_name, status="error",
                      message=reason, target_date=prepared["target_text"])
                return True, reason
            _emit("task_step", step=step_idx, total=total,
                  phase="indicator", name=indicator_name, status="done", target_date=prepared["target_text"])
            return False, ""
        except Exception as exc:
            _emit("task_step", step=step_idx, total=total,
                  phase="indicator", name=indicator_name, status="error",
                  message=str(exc), target_date=prepared["target_text"])
            return True, str(exc)
        finally:
            # 暂停还停在步骤里，这里还不会跑。继续、失败或取消之后才收回业务页。
            with contextlib.suppress(Exception):
                await self._finish_indicator_pages()

    def _on_new_page(self, new_page) -> None:
        logger.info("  检测到新标签页 #{}", len(self._shared_pages))
        self._shared_pages.append(new_page)
        self._current_page_idx = len(self._shared_pages) - 1

    def _record_failure(self, reason: str, *, stop: bool = True) -> None:
        self._had_error = True
        if not self._failure_reason:
            self._failure_reason = reason
        if stop:
            self._failed = True
