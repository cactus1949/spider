"""全局运行模式（公共值守 / 个人单机）与能力开关。

两种清晰模式，无繁杂中间态：
- ``workstation``（公共值守）：固定值班电脑长期 7×24 无人值守形态，完整启用定时维护、
  双网卡分流、六槽工作站与数据上传/告警。
- ``personal``（个人单机）：单 EXE 轻装手动形态，仅需本机 U-Key 与当前网络（随身 WiFi/网线），
  彻底关闭后台定时调度、双网卡分流、六槽工作站与数据自动上传，执行前提供环境快检。

旧版数据库未显式写入 ``runModePreset`` 时默认按 ``workstation`` 兼容，不破坏已有值班机。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

KEY_RUN_MODE_PRESET = "runModePreset"
KEY_AUTO_SCHEDULE = "autoScheduleEnabled"
KEY_DUAL_NIC = "dualNicEnabled"
KEY_WORKBENCH = "workbenchEnabled"
KEY_DATA_UPLOAD = "dataUploadEnabled"

MODE_WORKSTATION = "workstation"
MODE_PERSONAL = "personal"


def _read_raw_setting(store_or_ctx: Any, key: str) -> Any:
    if store_or_ctx is None:
        return None
    if isinstance(store_or_ctx, dict):
        return store_or_ctx.get(key)
    getter = getattr(store_or_ctx, "get_setting", None)
    if callable(getter):
        try:
            return getter(key)
        except Exception:
            return None
    inner = getattr(store_or_ctx, "state_store", None)
    if inner is not None and inner is not store_or_ctx:
        return _read_raw_setting(inner, key)
    return None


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


@dataclass(frozen=True)
class CapabilitiesConfig:
    """运行模式与各重型模块生效状态。"""

    run_mode: str = MODE_WORKSTATION
    auto_schedule_enabled: bool = True
    dual_nic_enabled: bool = True
    workbench_enabled: bool = False
    data_upload_enabled: bool = True

    @property
    def is_personal(self) -> bool:
        return self.run_mode == MODE_PERSONAL

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "runModePreset": self.run_mode,
            "autoScheduleEnabled": self.auto_schedule_enabled,
            "dualNicEnabled": self.dual_nic_enabled,
            "workbenchEnabled": self.workbench_enabled,
            "dataUploadEnabled": self.data_upload_enabled,
        }


def load_capabilities(store_or_ctx: Any = None) -> CapabilitiesConfig:
    """实时读取当前运行模式与扩展能力状态。

    当 ``runModePreset == "personal"`` 时强制关闭定时、双网卡、工作站与数据上传；
    否则按 ``workstation`` 模式读取（历史库缺失键保持向后兼容默认值）。
    """
    raw_preset = str(_read_raw_setting(store_or_ctx, KEY_RUN_MODE_PRESET) or "").strip().lower()
    if raw_preset == MODE_PERSONAL:
        return CapabilitiesConfig(
            run_mode=MODE_PERSONAL,
            auto_schedule_enabled=False,
            dual_nic_enabled=False,
            workbench_enabled=False,
            data_upload_enabled=False,
        )
    auto_schedule = _parse_bool(_read_raw_setting(store_or_ctx, KEY_AUTO_SCHEDULE), True)
    dual_nic = _parse_bool(_read_raw_setting(store_or_ctx, KEY_DUAL_NIC), True)
    workbench = _parse_bool(_read_raw_setting(store_or_ctx, KEY_WORKBENCH), False)
    data_upload = _parse_bool(_read_raw_setting(store_or_ctx, KEY_DATA_UPLOAD), True)
    return CapabilitiesConfig(
        run_mode=MODE_WORKSTATION,
        auto_schedule_enabled=auto_schedule,
        dual_nic_enabled=dual_nic,
        workbench_enabled=workbench,
        data_upload_enabled=data_upload,
    )


def is_personal_mode(store_or_ctx: Any = None) -> bool:
    """当前是否处于个人单机模式。"""
    return load_capabilities(store_or_ctx).is_personal


def is_auto_schedule_enabled(store_or_ctx: Any = None) -> bool:
    """是否允许后台定时自动调度。"""
    return load_capabilities(store_or_ctx).auto_schedule_enabled


def is_dual_nic_enabled(store_or_ctx: Any = None) -> bool:
    """是否启用双网卡分流与 /32 专网路由闭环。"""
    return load_capabilities(store_or_ctx).dual_nic_enabled


def is_data_upload_enabled(store_or_ctx: Any = None) -> bool:
    """是否启用数据自动上传。"""
    return load_capabilities(store_or_ctx).data_upload_enabled
