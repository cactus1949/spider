"""集中式运维/补缺/维护/上传边界配置（全部热生效，无需重启）。

所有配置以键值形式持久化在 SQLite ``settings`` 表中；任意读取点均实时读取最新值，
修改后立即可在下一次缺口规划、定时调度、维护窗软刹车或自动上传过滤中生效。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

_HHMM_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


def _parse_bool(raw: Any, default: bool) -> bool:
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return default


def _parse_int(raw: Any, default: int, lo: int, hi: int) -> int:
    if raw is None or str(raw).strip() == "":
        return default
    try:
        val = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, val))


def _parse_hhmm(raw: Any, default: str) -> str:
    text = str(raw or "").strip()
    m = _HHMM_RE.match(text)
    if not m:
        return default
    hh, mm = int(m.group(1)), int(m.group(2))
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return default
    return f"{hh:02d}:{mm:02d}"


def _parse_aliases(raw: Any) -> dict[str, list[str]]:
    if not raw:
        return {}
    obj = raw
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return {}
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            return {}
    if not isinstance(obj, dict):
        return {}
    cleaned: dict[str, list[str]] = {}
    for k, v in obj.items():
        key = str(k).strip()
        if not key:
            continue
        if isinstance(v, str):
            vals = [x.strip() for x in re.split(r"[,，;\n]+", v) if x.strip()]
        elif isinstance(v, (list, tuple, set)):
            vals = [str(x).strip() for x in v if str(x).strip()]
        else:
            vals = []
        if vals:
            cleaned[key] = vals
    return cleaned


@dataclass(frozen=True)
class RuntimeOpsConfig:
    """运行期补缺、维护静默、上传边界与底层运维参数。"""

    # 智能补缺与防风控
    gap_hot_days: int = 7
    gap_max_historical_days: int = 15
    gap_max_run_minutes: int = 60
    gap_date_order: str = "desc"

    # 自动上传边界（日常/近期补全自动传，历史补旧与手工存量仅留本地按需手动补传）
    auto_upload_skip_historical: bool = True
    auto_upload_recent_days: int = 7

    # 夜间网站维护静默时段
    maintenance_window_enabled: bool = True
    maintenance_window_start: str = "23:00"
    maintenance_window_end: str = "09:00"
    maintenance_lead_minutes: int = 5

    # 无数据 / 空表分级冷却（防死循环反复刷平台）
    gap_no_data_recent_cooldown_hours: int = 4
    gap_no_data_confirm_age_days: int = 14
    gap_no_data_confirm_attempts: int = 2
    gap_empty_file_confirm_attempts: int = 3

    # 底层运维与存量匹配参数
    hardware_mode: str = "auto"
    browser_auth_policy: str = "reuse_only"
    scheduled_lease_timeout_minutes: int = 30
    auth_401_max_relogin: int = 1
    indicator_file_aliases_json: str = "{}"

    @property
    def indicator_file_aliases(self) -> dict[str, list[str]]:
        return _parse_aliases(self.indicator_file_aliases_json)

    def to_settings_dict(self) -> dict[str, str]:
        """转为 SQLite ``settings`` 表键值格式。"""
        return {
            "gapHotDays": str(self.gap_hot_days),
            "gapMaxHistoricalDays": str(self.gap_max_historical_days),
            "gapMaxRunMinutes": str(self.gap_max_run_minutes),
            "gapDateOrder": self.gap_date_order,
            "autoUploadSkipHistorical": "true" if self.auto_upload_skip_historical else "false",
            "autoUploadRecentDays": str(self.auto_upload_recent_days),
            "maintenanceWindowEnabled": "true" if self.maintenance_window_enabled else "false",
            "maintenanceWindowStart": self.maintenance_window_start,
            "maintenanceWindowEnd": self.maintenance_window_end,
            "maintenanceLeadMinutes": str(self.maintenance_lead_minutes),
            "gapNoDataRecentCooldownHours": str(self.gap_no_data_recent_cooldown_hours),
            "gapNoDataConfirmAgeDays": str(self.gap_no_data_confirm_age_days),
            "gapNoDataConfirmAttempts": str(self.gap_no_data_confirm_attempts),
            "gapEmptyFileConfirmAttempts": str(self.gap_empty_file_confirm_attempts),
            "hardwareMode": self.hardware_mode,
            "browserAuthPolicy": self.browser_auth_policy,
            "scheduledLeaseTimeoutMinutes": str(self.scheduled_lease_timeout_minutes),
            "auth401MaxRelogin": str(self.auth_401_max_relogin),
            "indicatorFileAliases": self.indicator_file_aliases_json,
        }

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "gapHotDays": self.gap_hot_days,
            "gapMaxHistoricalDays": self.gap_max_historical_days,
            "gapMaxRunMinutes": self.gap_max_run_minutes,
            "gapDateOrder": self.gap_date_order,
            "autoUploadSkipHistorical": self.auto_upload_skip_historical,
            "autoUploadRecentDays": self.auto_upload_recent_days,
            "maintenanceWindowEnabled": self.maintenance_window_enabled,
            "maintenanceWindowStart": self.maintenance_window_start,
            "maintenanceWindowEnd": self.maintenance_window_end,
            "maintenanceLeadMinutes": self.maintenance_lead_minutes,
            "gapNoDataRecentCooldownHours": self.gap_no_data_recent_cooldown_hours,
            "gapNoDataConfirmAgeDays": self.gap_no_data_confirm_age_days,
            "gapNoDataConfirmAttempts": self.gap_no_data_confirm_attempts,
            "gapEmptyFileConfirmAttempts": self.gap_empty_file_confirm_attempts,
            "hardwareMode": self.hardware_mode,
            "browserAuthPolicy": self.browser_auth_policy,
            "scheduledLeaseTimeoutMinutes": self.scheduled_lease_timeout_minutes,
            "auth401MaxRelogin": self.auth_401_max_relogin,
            "indicatorFileAliases": self.indicator_file_aliases_json,
        }


DEFAULT_RUNTIME_OPS = RuntimeOpsConfig()

RUNTIME_OPS_SETTING_KEYS = frozenset(DEFAULT_RUNTIME_OPS.to_settings_dict().keys())


def _read_setting(store: Any, key: str) -> Any:
    if store is None:
        return None
    if isinstance(store, dict):
        return store.get(key)
    getter = getattr(store, "get_setting", None)
    if callable(getter):
        try:
            return getter(key)
        except Exception:
            return None
    inner = getattr(store, "state_store", None)
    if inner is not None and inner is not store:
        return _read_setting(inner, key)
    return None


def load_runtime_ops_config(store: Any = None) -> RuntimeOpsConfig:
    """从 SQLite state_store 或 dict 实时加载运维配置（缺失项自动回退默认值）。"""
    d = DEFAULT_RUNTIME_OPS
    order_raw = str(_read_setting(store, "gapDateOrder") or d.gap_date_order).strip().lower()
    date_order = "asc" if order_raw == "asc" else "desc"

    hw_raw = str(_read_setting(store, "hardwareMode") or d.hardware_mode).strip().lower()
    hw_mode = hw_raw if hw_raw in {"auto", "real", "virtual"} else d.hardware_mode

    auth_raw = str(_read_setting(store, "browserAuthPolicy") or d.browser_auth_policy).strip().lower()
    auth_policy = auth_raw if auth_raw in {"reuse_only", "manual", "auto_login"} else d.browser_auth_policy

    aliases_raw = _read_setting(store, "indicatorFileAliases")
    if aliases_raw is None or str(aliases_raw).strip() == "":
        aliases_json = "{}"
    else:
        parsed_aliases = _parse_aliases(aliases_raw)
        aliases_json = json.dumps(parsed_aliases, ensure_ascii=False, indent=2) if parsed_aliases else "{}"

    return RuntimeOpsConfig(
        gap_hot_days=_parse_int(_read_setting(store, "gapHotDays"), d.gap_hot_days, 1, 60),
        gap_max_historical_days=_parse_int(_read_setting(store, "gapMaxHistoricalDays"), d.gap_max_historical_days, 0, 365),
        gap_max_run_minutes=_parse_int(_read_setting(store, "gapMaxRunMinutes"), d.gap_max_run_minutes, 5, 360),
        gap_date_order=date_order,
        auto_upload_skip_historical=_parse_bool(_read_setting(store, "autoUploadSkipHistorical"), d.auto_upload_skip_historical),
        auto_upload_recent_days=_parse_int(_read_setting(store, "autoUploadRecentDays"), d.auto_upload_recent_days, 1, 90),
        maintenance_window_enabled=_parse_bool(_read_setting(store, "maintenanceWindowEnabled"), d.maintenance_window_enabled),
        maintenance_window_start=_parse_hhmm(_read_setting(store, "maintenanceWindowStart"), d.maintenance_window_start),
        maintenance_window_end=_parse_hhmm(_read_setting(store, "maintenanceWindowEnd"), d.maintenance_window_end),
        maintenance_lead_minutes=_parse_int(_read_setting(store, "maintenanceLeadMinutes"), d.maintenance_lead_minutes, 0, 60),
        gap_no_data_recent_cooldown_hours=_parse_int(
            _read_setting(store, "gapNoDataRecentCooldownHours"), d.gap_no_data_recent_cooldown_hours, 1, 72
        ),
        gap_no_data_confirm_age_days=_parse_int(
            _read_setting(store, "gapNoDataConfirmAgeDays"), d.gap_no_data_confirm_age_days, 1, 180
        ),
        gap_no_data_confirm_attempts=_parse_int(
            _read_setting(store, "gapNoDataConfirmAttempts"), d.gap_no_data_confirm_attempts, 1, 10
        ),
        gap_empty_file_confirm_attempts=_parse_int(
            _read_setting(store, "gapEmptyFileConfirmAttempts"), d.gap_empty_file_confirm_attempts, 1, 10
        ),
        hardware_mode=hw_mode,
        browser_auth_policy=auth_policy,
        scheduled_lease_timeout_minutes=_parse_int(
            _read_setting(store, "scheduledLeaseTimeoutMinutes"), d.scheduled_lease_timeout_minutes, 1, 180
        ),
        auth_401_max_relogin=_parse_int(
            _read_setting(store, "auth401MaxRelogin"), d.auth_401_max_relogin, 0, 3
        ),
        indicator_file_aliases_json=aliases_json,
    )


def validate_runtime_ops_patch(patch: dict[str, Any], current: RuntimeOpsConfig) -> tuple[dict[str, str], list[str]]:
    """校验前端提交的运维参数增量，返回可写入 SQLite 的键值和错误信息列表。"""
    errors: list[str] = []
    out: dict[str, str] = {}

    int_specs = {
        "gapHotDays": (1, 60, "近期优先天数"),
        "gapMaxHistoricalDays": (0, 365, "单次历史补数上限"),
        "gapMaxRunMinutes": (5, 360, "单次最长运行时长"),
        "autoUploadRecentDays": (1, 90, "自动上传判定天数"),
        "maintenanceLeadMinutes": (0, 60, "维护窗提前收尾缓冲"),
        "gapNoDataRecentCooldownHours": (1, 72, "近期无数据冷却小时数"),
        "gapNoDataConfirmAgeDays": (1, 180, "老日期确认门槛天数"),
        "gapNoDataConfirmAttempts": (1, 10, "无数据确认次数"),
        "gapEmptyFileConfirmAttempts": (1, 10, "空表确认次数"),
        "scheduledLeaseTimeoutMinutes": (1, 180, "定时排队等待超时"),
        "auth401MaxRelogin": (0, 3, "401 途中自动重登次数"),
    }
    bool_keys = {"autoUploadSkipHistorical", "maintenanceWindowEnabled"}
    hhmm_keys = {"maintenanceWindowStart": "维护开始时间", "maintenanceWindowEnd": "维护结束时间"}

    for key, value in (patch or {}).items():
        if key not in RUNTIME_OPS_SETTING_KEYS:
            continue
        if key in int_specs:
            lo, hi, label = int_specs[key]
            try:
                num = int(float(str(value).strip()))
            except (TypeError, ValueError):
                errors.append(f"{label} 必须为整数")
                continue
            if not (lo <= num <= hi):
                errors.append(f"{label} 须在 {lo} ~ {hi} 之间")
                continue
            out[key] = str(num)
        elif key in bool_keys:
            out[key] = "true" if _parse_bool(value, False) else "false"
        elif key in hhmm_keys:
            parsed = _parse_hhmm(value, "")
            if not parsed:
                errors.append(f"{hhmm_keys[key]} 格式须为 HH:MM（如 23:00）")
                continue
            out[key] = parsed
        elif key == "gapDateOrder":
            val = str(value or "").strip().lower()
            if val not in {"desc", "asc"}:
                errors.append("补缺日期顺序只能为 desc 或 asc")
                continue
            out[key] = val
        elif key == "hardwareMode":
            val = str(value or "").strip().lower()
            if val not in {"auto", "real", "virtual"}:
                errors.append("硬件模式只能为 auto / real / virtual")
                continue
            out[key] = val
        elif key == "browserAuthPolicy":
            val = str(value or "").strip().lower()
            if val not in {"reuse_only", "manual", "auto_login"}:
                errors.append("登录复用策略只能为 reuse_only / manual / auto_login")
                continue
            out[key] = val
        elif key == "indicatorFileAliases":
            text = str(value or "").strip()
            if not text:
                out[key] = "{}"
                continue
            try:
                parsed_obj = json.loads(text)
            except json.JSONDecodeError as exc:
                errors.append(f"存量文件别名 JSON 格式无效：{exc.msg}")
                continue
            if not isinstance(parsed_obj, dict):
                errors.append("存量文件别名须为 JSON 对象（例如 {\"日前节点电价\": [\"日前电价\"]}）")
                continue
            out[key] = json.dumps(_parse_aliases(parsed_obj), ensure_ascii=False, indent=2)

    return out, errors


def _hhmm_to_minutes(hhmm: str) -> int:
    hh, mm = hhmm.split(":", 1)
    return int(hh) * 60 + int(mm)


def check_maintenance_window(
    cfg: RuntimeOpsConfig,
    *,
    now: datetime | None = None,
    include_lead: bool = False,
) -> dict[str, Any]:
    """检查当前时刻是否命中夜间网站维护静默时段（支持跨午夜，如 23:00~09:00）。"""
    cur = now or datetime.now()
    if not cfg.maintenance_window_enabled:
        return {
            "enabled": False,
            "in_window": False,
            "near_window": False,
            "blocked": False,
            "window": f"{cfg.maintenance_window_start}-{cfg.maintenance_window_end}",
            "minutes_until_start": None,
            "reason": "",
        }

    start_min = _hhmm_to_minutes(cfg.maintenance_window_start)
    end_min = _hhmm_to_minutes(cfg.maintenance_window_end)
    cur_min = cur.hour * 60 + cur.minute

    if start_min == end_min:
        in_window = False
    elif start_min < end_min:
        in_window = start_min <= cur_min < end_min
    else:
        # 跨午夜（例如 23:00 ~ 09:00）
        in_window = cur_min >= start_min or cur_min < end_min

    # 计算距离下一次进入维护窗口的分钟数
    if in_window:
        mins_until = 0
    else:
        mins_until = (start_min - cur_min) % (24 * 60)

    lead = max(0, int(cfg.maintenance_lead_minutes))
    near_window = (not in_window) and include_lead and lead > 0 and (0 < mins_until <= lead)
    blocked = in_window or near_window

    reason = ""
    if in_window:
        reason = f"当前处于夜间网站维护静默时段（{cfg.maintenance_window_start}~{cfg.maintenance_window_end}）"
    elif near_window:
        reason = (
            f"距离夜间维护静默时段（{cfg.maintenance_window_start}~{cfg.maintenance_window_end}）"
            f"仅剩 {mins_until} 分钟，已提前安全收尾"
        )

    return {
        "enabled": True,
        "in_window": in_window,
        "near_window": near_window,
        "blocked": blocked,
        "window": f"{cfg.maintenance_window_start}-{cfg.maintenance_window_end}",
        "minutes_until_start": mins_until,
        "reason": reason,
    }


def make_run_budget_guard(
    cfg: RuntimeOpsConfig,
    *,
    started_monotonic: float,
    check_maintenance: bool = True,
    now_fn=None,
    monotonic_fn=None,
):
    """构造单次运行软刹车守卫：返回空串表示可继续，返回非空字符串表示应优雅收尾。"""
    import time as _time

    _mono = monotonic_fn or _time.monotonic
    _now = now_fn or datetime.now
    max_seconds = max(60.0, float(cfg.gap_max_run_minutes) * 60.0)

    def _guard() -> str:
        elapsed = _mono() - started_monotonic
        if elapsed >= max_seconds:
            mins = int(round(elapsed / 60.0))
            return f"已达到单次最大运行时长上限（{mins}/{cfg.gap_max_run_minutes} 分钟），安全点优雅收尾，剩余缺口将在下个时段自动续传"
        if check_maintenance:
            mw = check_maintenance_window(cfg, now=_now(), include_lead=True)
            if mw["blocked"]:
                return f"{mw['reason']}，剩余缺口将在维护结束后自动续传"
        return ""

    return _guard
