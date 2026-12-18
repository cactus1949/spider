"""硬件与网络能力抽象契约（软硬件解耦边界）。

所有采集任务、调度器、数据总览、API 控制面只依赖本接口，不直接耦合具体硬件驱动
（随身 WiFi、双网卡路由、USB/证书 UKey、WifiRack 移动工作台）：
- 生产环境使用 ``RealHardwareProvider``（真实操作系统网卡、UKey、工作台）；
- 纯软件开发/模拟站测试环境使用 ``VirtualHardwareProvider``（零硬件依赖，可独立跑通
  多场站任务、公有/私有补缺、登录导出、上传、执行日志全流程）；
- 硬件调试/验收则直接调用 ``RealHardwareProvider``，无需启动浏览器或交易站点。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class HardwareModeInfo:
    """当前生效的硬件适配模式。"""

    mode: str  # "real" | "virtual"
    reason: str  # "env" | "setting" | "local_mock_site" | "default"
    site_url: str = ""
    configured_mode: str = "auto"  # "auto" | "real" | "virtual"


@dataclass
class HardwareSelfTestReport:
    """硬件层独立自检结果（不依赖浏览器、不依赖交易站点）。"""

    mode: str
    ok: bool
    checks: list[dict[str, Any]] = field(default_factory=list)


class IHardwareProvider(Protocol):
    """硬件适配层统一接口。"""

    @property
    def mode(self) -> str: ...

    @property
    def is_virtual(self) -> bool: ...

    def current_ssid(self, interface_name: str = "") -> str: ...

    def list_wifi_networks(self, interface_name: str = "") -> list[Any]: ...

    def prepare_wifi(self, ctx: Any) -> tuple[bool, str, list[str]]: ...

    def ensure_dual_nic(self, ctx: Any) -> tuple[bool, str, list[str]]: ...

    def connect_station_wifi(
        self,
        *,
        station_name: str,
        ssid: str,
        password: str = "",
        interface_name: str = "",
        workbench_client: Any = None,
    ) -> tuple[bool, str]: ...

    def probe_ukeys(self) -> dict[str, Any]: ...

    def silent_cert_thumbprints(self) -> set[str] | None: ...

    def build_workbench_client(self, ctx: Any, *, require_enabled: bool = True) -> Any: ...

    def plan_stations(
        self,
        profiles: list[Any],
        *,
        selected_ids: list[str] | None = None,
        mode: str = "scheduled",
        fallback_cert_password: str = "",
        station_mode: str = "all",
    ) -> Any: ...
