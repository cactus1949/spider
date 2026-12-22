"""硬件适配层实现：真实硬件（Real）与零硬件纯软件测试（Virtual）。

解析优先级：
1. 环境变量 ``SPIDER_HARDWARE_MODE``（``virtual`` / ``real`` / ``auto``）
2. SQLite 设置项 ``hardwareMode``（``virtual`` / ``real`` / ``auto``）
3. 自动模式（``auto``）：若 ``siteUrl`` 指向本机模拟站（``127.0.0.1`` / ``localhost`` / ``::1``），
   自动切入 ``VirtualHardwareProvider``，避免测试软件时被随身 WiFi / 双网卡 / UKey 硬件阻塞；
   其他站点默认走 ``RealHardwareProvider``。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from spider_gd.interfaces.hardware import HardwareModeInfo, HardwareSelfTestReport

_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_VIRTUAL_TOKENS = frozenset({"virtual", "mock", "bypass", "software", "software_only", "sim"})
_REAL_TOKENS = frozenset({"real", "hardware", "physical"})


def is_local_mock_url(url: str) -> bool:
    raw = (url or "").strip()
    if not raw:
        return False
    try:
        parsed = urlparse(raw if "://" in raw else f"http://{raw}")
        return (parsed.hostname or "").lower() in _LOCAL_HOSTS
    except Exception:
        return False


def is_mock_portal_url(url: str) -> bool:
    """判断是否为模拟交易站点地址（本机、/mock/...，或非 csg.cn 生产域名的 HTTP 模拟门户）。"""
    raw = (url or "").strip()
    if not raw:
        return False
    if is_local_mock_url(raw):
        return True
    try:
        parsed = urlparse(raw if "://" in raw else f"http://{raw}")
        host = (parsed.hostname or "").lower()
        path = (parsed.path or "").strip().lower()
        if path.startswith("/mock/") or path == "/mock":
            return True
        if parsed.scheme.lower() == "http" and host and not host.endswith(".csg.cn") and host != "csg.cn":
            if path.startswith("/portal") or path in ("", "/"):
                return True
        return False
    except Exception:
        return False


def should_skip_physical_ukey_check(ctx_or_store: Any) -> bool:
    """判定当前站点/登录方式是否无需强制校验本机物理飞天 UKey 智能卡。

    规则（安全默认收紧）：
    - 纯软件虚拟模式（virtual）→ 跳过
    - 账号密码登录（loginMode/authMode == 'password'）→ 跳过（无证书智能卡）
    - 模拟演练站点（/mock/...，允许搭配真实双网卡与随身 WiFi 切换，用模拟 PIN 区分场站）→ 跳过
    - 生产交易平台证书登录（如 pm.gd.csg.cn + cert）→ 严格校验物理 UKey，绝不放行
    """
    if resolve_hardware_mode(ctx_or_store).mode == "virtual":
        return True
    login_mode = (_read_setting(ctx_or_store, "loginMode") or _read_setting(ctx_or_store, "authMode") or "cert").strip().lower()
    if login_mode == "password":
        return True
    site_url = _read_setting(ctx_or_store, "siteUrl").strip()
    return is_mock_portal_url(site_url)


def _read_setting(ctx_or_store: Any, key: str) -> str:
    store = getattr(ctx_or_store, "state_store", ctx_or_store)
    getter = getattr(store, "get_setting", None)
    if not callable(getter):
        return ""
    try:
        val = getter(key)
        return str(val) if val is not None else ""
    except Exception:
        return ""


def resolve_hardware_mode(ctx_or_store: Any = None) -> HardwareModeInfo:
    """判定当前运行应使用真实硬件还是纯软件虚拟硬件层。"""
    site_url = _read_setting(ctx_or_store, "siteUrl").strip() if ctx_or_store is not None else ""
    setting_raw = (_read_setting(ctx_or_store, "hardwareMode").strip().lower() if ctx_or_store is not None else "")
    configured = "virtual" if setting_raw in _VIRTUAL_TOKENS else ("real" if setting_raw in _REAL_TOKENS else "auto")

    env_raw = (os.environ.get("SPIDER_HARDWARE_MODE") or "").strip().lower()
    if env_raw in _VIRTUAL_TOKENS:
        return HardwareModeInfo(mode="virtual", reason="env", site_url=site_url, configured_mode=configured)
    if env_raw in _REAL_TOKENS:
        return HardwareModeInfo(mode="real", reason="env", site_url=site_url, configured_mode=configured)

    if configured == "virtual":
        return HardwareModeInfo(mode="virtual", reason="setting", site_url=site_url, configured_mode=configured)
    if configured == "real":
        return HardwareModeInfo(mode="real", reason="setting", site_url=site_url, configured_mode=configured)

    if is_local_mock_url(site_url):
        return HardwareModeInfo(mode="virtual", reason="local_mock_site", site_url=site_url, configured_mode="auto")
    return HardwareModeInfo(mode="real", reason="default", site_url=site_url, configured_mode="auto")


@dataclass
class _VirtualWakeResult:
    ok: bool = True
    status: str = "online"
    ssid: str = ""
    slot_id: int = 1
    rssi: int = -42
    job_id: str = "virtual"
    message: str = "虚拟工作台已就绪"
    transport: str = "virtual"


class VirtualWorkbenchClient:
    """纯软件测试用虚拟工作台：无需 ESP32，所有唤醒/认槽即时返回在线。"""

    def __init__(self, enabled: bool = True, known_ssids: list[str] | None = None) -> None:
        self.enabled = enabled
        self._ssids = [s for s in (known_ssids or []) if s]

    def get_status(self, *, timeout_sec: float | None = None) -> dict[str, Any]:
        slots = [
            {
                "slot": idx + 1,
                "present": True,
                "wifiOnline": True,
                "ssid": ssid,
                "rssi": -42,
            }
            for idx, ssid in enumerate(self._ssids[:6])
        ]
        return {
            "transport": "virtual",
            "busVolts": 5.0,
            "slots": slots,
            "virtual": True,
        }

    def list_online_ssids(self) -> set[str]:
        return set(self._ssids)

    def wake_by_ssid(self, ssid: str, **_kwargs: Any) -> _VirtualWakeResult:
        if ssid and ssid not in self._ssids:
            self._ssids.append(ssid)
        return _VirtualWakeResult(ssid=ssid, message=f"虚拟唤醒 {ssid or 'default'} 成功")

    def wake_all(self) -> dict[str, Any]:
        return {"ok": True, "virtual": True, "woken": len(self._ssids)}

    def discover_slots(self, wait: bool = False) -> dict[str, Any]:
        return {"ok": True, "virtual": True, "wait": wait, "slots": len(self._ssids)}

    def sync_profiles(self, profiles: list[Any]) -> dict[str, Any]:
        self._ssids = [str(getattr(p, "wifi_ssid", "") or "").strip() for p in profiles if getattr(p, "wifi_ssid", "")]
        return {"ok": True, "virtual": True, "count": len(profiles)}


def _is_loopback_workbench_url(url: str) -> bool:
    raw = (url or "").strip()
    if not raw:
        return False
    return is_local_mock_url(raw)


class VirtualHardwareProvider:
    """无硬件纯软件模式适配层：默认虚拟放行；若配置了本地模拟工作台地址则真实联动其 HTTP 休眠/唤醒状态。"""

    mode = "virtual"
    is_virtual = True

    def __init__(self, ctx_or_store: Any = None) -> None:
        self._ctx_or_store = ctx_or_store
        self._active_ssid = ""

    def _station_profiles(self) -> list[Any]:
        if self._ctx_or_store is None:
            return []
        try:
            from spider_gd.core.station_profile import parse_station_profiles

            return parse_station_profiles(_read_setting(self._ctx_or_store, "stationProfiles"))
        except Exception:
            return []

    def _loopback_workbench_url(self) -> str:
        url = _read_setting(self._ctx_or_store, "workbenchUrl").strip().rstrip("/")
        return url if _is_loopback_workbench_url(url) else ""

    def _query_loopback_workbench_slots(self) -> list[dict[str, Any]] | None:
        base = self._loopback_workbench_url()
        if not base:
            return None
        try:
            import httpx

            with httpx.Client(timeout=2.5, trust_env=False) as cli:
                resp = cli.get(f"{base}/api/status")
                if resp.status_code == 200:
                    data = resp.json()
                    slots = data.get("slots") if isinstance(data, dict) else None
                    if isinstance(slots, list):
                        return [s for s in slots if isinstance(s, dict)]
        except Exception:
            return None
        return None

    def current_ssid(self, interface_name: str = "") -> str:
        if self._active_ssid:
            return self._active_ssid
        slots = self._query_loopback_workbench_slots()
        if slots is not None:
            for s in slots:
                if s.get("wifiOnline") and str(s.get("ssid") or "").strip():
                    return str(s["ssid"]).strip()
            return ""
        default_ssid = _read_setting(self._ctx_or_store, "wifiSsid").strip()
        if default_ssid:
            return default_ssid
        profiles = self._station_profiles()
        for p in profiles:
            if getattr(p, "wifi_ssid", "").strip():
                return p.wifi_ssid.strip()
        return "VIRTUAL-WIFI"

    def list_wifi_networks(self, interface_name: str = "") -> list[Any]:
        from spider_gd.infrastructure.network.wifi_connector import WifiNetwork

        slots = self._query_loopback_workbench_slots()
        if slots is not None:
            out = []
            for s in slots:
                ssid = str(s.get("ssid") or "").strip()
                if not ssid or not s.get("wifiOnline"):
                    continue
                rssi = s.get("rssi", -45)
                out.append(
                    WifiNetwork(
                        ssid=ssid,
                        signal=f"{max(20, min(100, 120 + int(rssi)))}%",
                        security="Virtual-Mock",
                        current=(ssid == self._active_ssid),
                    )
                )
            return out

        ssids: list[str] = []
        default_ssid = _read_setting(self._ctx_or_store, "wifiSsid").strip()
        if default_ssid:
            ssids.append(default_ssid)
        for p in self._station_profiles():
            s = getattr(p, "wifi_ssid", "").strip()
            if s and s not in ssids:
                ssids.append(s)
        if not ssids:
            ssids = ["VIRTUAL-WIFI"]
        cur = self._active_ssid or ssids[0]
        return [
            WifiNetwork(ssid=s, signal="100%", security="Virtual", current=(s == cur))
            for s in ssids
        ]

    def prepare_wifi(self, ctx: Any) -> tuple[bool, str, list[str]]:
        return True, "纯软件模式，跳过真实 WiFi 切换", []

    def ensure_dual_nic(self, ctx: Any) -> tuple[bool, str, list[str]]:
        return True, "纯软件模式，跳过双网卡路由校验", []

    def connect_station_wifi(
        self,
        *,
        station_name: str,
        ssid: str,
        password: str = "",
        interface_name: str = "",
        workbench_client: Any = None,
    ) -> tuple[bool, str]:
        target = (ssid or "").strip()
        slots = self._query_loopback_workbench_slots()
        if slots is not None and target:
            online_ssids = {
                str(s.get("ssid") or "").strip()
                for s in slots
                if s.get("wifiOnline") and str(s.get("ssid") or "").strip()
            }
            if target in online_ssids:
                self._active_ssid = target
                return True, f"虚拟 WiFi 已在线，直接连接 {target}（无需工作台唤醒）"
            # 扫不到：若启用了工作台，走真实 HTTP 唤醒闭环
            if workbench_client is not None and getattr(workbench_client, "enabled", True):
                wake_res = workbench_client.wake_by_ssid(
                    target, name=station_name, wifi_password=password
                )
                if getattr(wake_res, "ok", False):
                    refreshed = self._query_loopback_workbench_slots() or []
                    online_after = {
                        str(s.get("ssid") or "").strip()
                        for s in refreshed
                        if s.get("wifiOnline") and str(s.get("ssid") or "").strip()
                    }
                    if target in online_after:
                        self._active_ssid = target
                        slot_hint = f"槽{wake_res.slot_id}" if getattr(wake_res, "slot_id", 0) else "工作台"
                        return True, f"未搜到 {target} → {slot_hint}唤醒上线 → 已连接 {target}"
                return False, f"工作台未能唤醒 {target}：{getattr(wake_res, 'message', '') or getattr(wake_res, 'status', '')}"
            return False, f"未搜到 {target}（虚拟随身 WiFi 休眠中且未启用工作台）"
        if target:
            self._active_ssid = target
        return True, f"纯软件模式，模拟已连接 {target or station_name}"

    def probe_ukeys(self) -> dict[str, Any]:
        profiles = self._station_profiles()
        ukeys = []
        certs = []
        for idx, p in enumerate(profiles, start=1):
            serial = f"VIRTUAL-UKEY-{idx:02d}"
            ukeys.append({
                "id": getattr(p, "device_id", "") or serial,
                "name": f"虚拟 UKey ({getattr(p, 'name', '') or idx})",
                "serial": serial,
                "ukeyCandidate": True,
            })
            org = getattr(p, "org_name", "") or getattr(p, "name", "")
            certs.append({
                "subject": f"O={org}",
                "issuer": "Virtual CA",
                "notAfter": "2099-12-31",
                "thumbprint": f"virtual{idx:04d}",
                "organization": org,
            })
        return {
            "devices": ukeys,
            "ukeys": ukeys,
            "certificates": certs,
            "distinguishable": len(ukeys) >= 1,
            "summary": f"纯软件模式：已虚拟 {len(ukeys)} 把场站 UKey",
            "error": "",
            "virtual": True,
        }

    def silent_cert_thumbprints(self) -> set[str] | None:
        profiles = self._station_profiles()
        return {f"virtual{idx:04d}" for idx in range(1, len(profiles) + 1)}

    def build_workbench_client(self, ctx: Any, *, require_enabled: bool = True) -> Any:
        enabled_raw = _read_setting(ctx, "workbenchEnabled").strip().lower()
        enabled = enabled_raw in {"1", "true", "yes", "on"}
        if require_enabled and not enabled:
            return None
        if self._loopback_workbench_url():
            from spider_gd.infrastructure.network import WorkbenchClient, workbench_config_from_store

            cfg = workbench_config_from_store(getattr(ctx, "state_store", None))
            return WorkbenchClient(cfg)
        ssids = [getattr(p, "wifi_ssid", "").strip() for p in self._station_profiles() if getattr(p, "wifi_ssid", "").strip()]
        return VirtualWorkbenchClient(enabled=True, known_ssids=ssids)

    def plan_stations(
        self,
        profiles: list[Any],
        *,
        selected_ids: list[str] | None = None,
        mode: str = "scheduled",
        fallback_cert_password: str = "",
        station_mode: str = "all",
    ) -> Any:
        from spider_gd.core.ukey_plan import TaskUKeyPlan

        want = {str(x).strip() for x in (selected_ids or []) if str(x).strip()}
        chosen = [p for p in profiles if not want or getattr(p, "id", "") in want]
        runnable: list[dict[str, str]] = []
        for p in chosen:
            runnable.append({
                "id": str(getattr(p, "id", "") or ""),
                "name": str(getattr(p, "name", "") or ""),
                "org_name": str(getattr(p, "org_name", "") or ""),
                "device_id": str(getattr(p, "device_id", "") or ""),
                "wifi_ssid": str(getattr(p, "wifi_ssid", "") or ""),
                "wifi_password": str(getattr(p, "wifi_password", "") or ""),
                "cert_password": str(getattr(p, "cert_password", "") or fallback_cert_password or ""),
            })
        return TaskUKeyPlan(started=len(runnable) > 0, runnable=runnable, skipped=[])


class RealHardwareProvider:
    """真实物理硬件与系统网络适配层。"""

    mode = "real"
    is_virtual = False

    def current_ssid(self, interface_name: str = "") -> str:
        from spider_gd.infrastructure.network import WifiConnector

        connector = WifiConnector()
        return connector.current_ssid(interface_name) if interface_name else connector.current_ssid()

    def list_wifi_networks(self, interface_name: str = "", *, force_scan: bool = False) -> list[Any]:
        from spider_gd.infrastructure.network import WifiConnector

        connector = WifiConnector()
        if force_scan:
            return (
                connector.list_networks(interface_name, force_scan=True)
                if interface_name
                else connector.list_networks(force_scan=True)
            )
        return connector.list_networks(interface_name) if interface_name else connector.list_networks()

    def prepare_wifi(self, ctx: Any) -> tuple[bool, str, list[str]]:
        from spider_gd.app import _prepare_real_wifi_connection

        return _prepare_real_wifi_connection(ctx)

    def ensure_dual_nic(self, ctx: Any) -> tuple[bool, str, list[str]]:
        from spider_gd.app import _ensure_real_dual_nic_ready

        return _ensure_real_dual_nic_ready(ctx)

    def connect_station_wifi(
        self,
        *,
        station_name: str,
        ssid: str,
        password: str = "",
        interface_name: str = "",
        workbench_client: Any = None,
    ) -> tuple[bool, str]:
        from spider_gd.infrastructure.network.wifi_connector import WifiConnectOptions, WifiConnector

        res = WifiConnector().prepare(
            WifiConnectOptions(ssid=ssid, password=password, interface_name=interface_name)
        )
        return res.ok, res.message or res.error or ""

    def probe_ukeys(self) -> dict[str, Any]:
        from spider_gd.infrastructure.network.usb_devices import probe_ukeys

        return probe_ukeys()

    def silent_cert_thumbprints(self) -> set[str] | None:
        from spider_gd.infrastructure.windows.cert_availability import silent_thumbprints

        return silent_thumbprints()

    def build_workbench_client(self, ctx: Any, *, require_enabled: bool = True) -> Any:
        from spider_gd.infrastructure.network import WorkbenchClient, workbench_config_from_store

        state_store = getattr(ctx, "state_store", None)
        cfg = workbench_config_from_store(state_store)
        if require_enabled and not cfg.enabled:
            return None
        return WorkbenchClient(cfg)

    def plan_stations(
        self,
        profiles: list[Any],
        *,
        selected_ids: list[str] | None = None,
        mode: str = "scheduled",
        fallback_cert_password: str = "",
        station_mode: str = "all",
    ) -> Any:
        from spider_gd.core.ukey_plan import collect_runtime_plan

        return collect_runtime_plan(
            profiles,
            selected_ids=selected_ids,
            mode=mode,
            fallback_cert_password=fallback_cert_password,
            station_mode=station_mode,
        )


def resolve_hardware_provider(ctx_or_store: Any = None) -> RealHardwareProvider | VirtualHardwareProvider:
    """按当前模式返回真实或虚拟硬件 Provider。"""
    override = getattr(ctx_or_store, "hardware_provider", None)
    if override is not None:
        return override
    info = resolve_hardware_mode(ctx_or_store)
    if info.mode == "virtual":
        return VirtualHardwareProvider(ctx_or_store)
    return RealHardwareProvider()


def run_hardware_self_test(ctx: Any) -> HardwareSelfTestReport:
    """独立硬件层自检（不启动浏览器、不请求业务页面），用于硬件单独验收。"""
    provider = resolve_hardware_provider(ctx)
    checks: list[dict[str, Any]] = []

    # 1. WiFi 网卡与当前热点
    iface = _read_setting(ctx, "wifiInterfaceName").strip()
    try:
        ssid = provider.current_ssid(iface)
        wifi_ok = bool(ssid) or provider.is_virtual
        wifi_summary = f"当前 WiFi：{ssid or '未连接'}" + (f"（{iface}）" if iface else "")
        if not ssid and not provider.is_virtual:
            from spider_gd.infrastructure.network.wifi_connector import WifiConnector

            mac_st = WifiConnector().macos_wifi_status(iface)
            if mac_st.get("connected"):
                wifi_ok = True
                dev_label = str(mac_st.get("interface") or iface or "en0")
                ip_label = str(mac_st.get("ip") or "")
                wifi_summary = (
                    f"WiFi 已连接（{dev_label}"
                    + (f" · {ip_label}" if ip_label else "")
                    + "，macOS 隐私隐藏 SSID）"
                )
        checks.append({
            "component": "wifi",
            "ok": wifi_ok,
            "summary": wifi_summary,
        })
    except Exception as exc:
        checks.append({"component": "wifi", "ok": False, "summary": f"WiFi 探测失败：{exc}"})

    # 2. UKey 与静默私钥（兼容已绑定的测试 USB 设备 / U 盘）
    try:
        from spider_gd.core.station_profile import parse_station_profiles

        rep = provider.probe_ukeys()
        ukey_list = list(rep.get("ukeys") or []) if isinstance(rep, dict) else []
        all_usb_devs = list(rep.get("devices") or []) if isinstance(rep, dict) else []
        bound_ids = {
            str(getattr(p, "device_id", "") or "").strip().lower()
            for p in (
                parse_station_profiles(_read_setting(ctx, "stationProfiles"))
                if not provider.is_virtual
                else []
            )
            if str(getattr(p, "device_id", "") or "").strip()
            and not str(getattr(p, "device_id", "") or "").strip().lower().startswith("virtual-")
        }
        bound_matched = [
            d for d in all_usb_devs
            if isinstance(d, dict) and any(
                b == str(d.get("id") or "").lower()
                or b in str(d.get("id") or "").lower()
                or b == f"{str(d.get('vid') or '').lower()}:{str(d.get('pid') or '').lower()}"
                for b in bound_ids
            )
        ]
        ukey_cnt = len(ukey_list) or len(bound_matched)
        thumbs = provider.silent_cert_thumbprints()
        skip_ukey = should_skip_physical_ukey_check(ctx)
        ukey_ok = ukey_cnt > 0 or bool(thumbs) or skip_ukey
        if provider.is_virtual and ukey_cnt == 0:
            ukey_summary = "纯软件模式（免实体 UKey）"
        elif skip_ukey and ukey_cnt == 0 and not thumbs:
            ukey_summary = "当前登录模式/模拟站免实体 UKey（按场站配置 PIN/WiFi 执行）"
        elif not ukey_list and bound_matched:
            names = "、".join(str(d.get("name") or d.get("id") or "USB") for d in bound_matched[:3])
            ukey_summary = f"检测到 {len(bound_matched)} 个已绑定测试 USB/UKey（{names}）"
        else:
            ukey_summary = (
                f"检测到 {ukey_cnt} 把 UKey"
                + (f"，在线私钥 {len(thumbs)} 张" if thumbs is not None else "")
            )
        checks.append({
            "component": "ukey",
            "ok": ukey_ok,
            "summary": ukey_summary,
            "detail": str(rep.get("summary") or "") if isinstance(rep, dict) else "",
        })
    except Exception as exc:
        checks.append({"component": "ukey", "ok": False, "summary": f"UKey 探测失败：{exc}"})

    # 2.5 办公外网（若采用办公 WiFi 模式）
    pub_type = (_read_setting(ctx, "publicNetworkType") or "ethernet").strip().lower()
    if pub_type == "wifi":
        pub_iface = _read_setting(ctx, "publicInterfaceName").strip()
        pub_target = _read_setting(ctx, "publicWifiSsid").strip()
        try:
            pub_cur = provider.current_ssid(pub_iface)
            checks.append({
                "component": "public_wifi",
                "ok": bool(pub_cur) or provider.is_virtual,
                "summary": (
                    f"办公 WiFi：{pub_cur or '未连接'}"
                    + (f"（期望 {pub_target}）" if pub_target and pub_cur != pub_target else "")
                    + (f" [{pub_iface}]" if pub_iface else "")
                ),
            })
        except Exception as exc:
            checks.append({"component": "public_wifi", "ok": False, "summary": f"办公 WiFi 探测失败：{exc}"})

    # 3. 移动工作台（仅启用时检验）
    wb = provider.build_workbench_client(ctx, require_enabled=True)
    if wb is not None:
        try:
            st = wb.get_status(timeout_sec=3.0)
            slots = st.get("slots") or []
            online = sum(1 for s in slots if s.get("present") and s.get("wifiOnline"))
            checks.append({
                "component": "workbench",
                "ok": True,
                "summary": f"工作台在线（{st.get('transport', 'http')}），在线槽位 {online}/{len(slots)}",
            })
        except Exception as exc:
            checks.append({"component": "workbench", "ok": False, "summary": f"工作台不可达：{exc}"})
    else:
        checks.append({"component": "workbench", "ok": True, "summary": "未启用工作台（单机模式）"})

    # 4. 双网卡路由规则配置检查（只读，不修改系统路由）
    rules = ctx.state_store.list_route_rules() if hasattr(ctx.state_store, "list_route_rules") else []
    enabled_rules = [r for r in rules if r.get("enabled", True) and str(r.get("domain_pattern") or "").strip()]
    checks.append({
        "component": "dual_nic",
        "ok": True,
        "summary": f"已配置 {len(enabled_rules)} 条专网分流规则" + ("（纯软件模式跳过应用）" if provider.is_virtual else ""),
    })

    overall = all(bool(item["ok"]) for item in checks)
    return HardwareSelfTestReport(mode=provider.mode, ok=overall, checks=checks)
