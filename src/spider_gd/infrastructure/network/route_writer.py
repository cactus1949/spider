"""路由表配置（Windows PowerShell + macOS BSD route 封装与管理员权限检查）。

实现 :class:`spider_gd.interfaces.network.IRouteManager`。
所有 subprocess 调用集中在本模块，便于 Mock 与命令拼接断言。
"""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys

from loguru import logger

from spider_gd.infrastructure.proc import run_capture

_MACOS_IFACE_RE = re.compile(r"^(?:en|bridge|utun|vlan|bond)\d+$")


def is_admin() -> bool:
    """是否以管理员 / root 身份运行。"""
    if sys.platform == "win32":
        try:
            return ctypes.windll.shell32.IsUserAnAdmin() != 0  # type: ignore[attr-defined, unused-ignore]
        except Exception:
            return False
    try:
        return os.geteuid() == 0
    except Exception:
        return False


def _run(args: list[str], timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return run_capture(args, timeout=timeout)


class RouteWriter:
    """双网卡路由配置（支持 Windows 与 macOS）。"""

    def __init__(
        self,
        wifi_iface: str = "Wi-Fi",
        wan_iface: str = "以太网",
        *,
        platform_name: str | None = None,
    ) -> None:
        self.wifi_iface = wifi_iface
        self.wan_iface = wan_iface
        self.last_gateway = ""
        self._platform_override = (platform_name or "").strip().lower()

    def _use_macos(self) -> bool:
        if self._platform_override in {"darwin", "macos"}:
            return True
        if self._platform_override in {"windows", "win32"}:
            return False
        # 仅当运行在 macOS 且网卡名为 BSD 风格（如 en0 / en3 / bridge0）时启用 macOS 路由命令，
        # 保持默认 Windows 网卡名（如 "Wi-Fi" / "WLAN 2"）的跨平台行为与单元测试一致。
        return sys.platform == "darwin" and bool(_MACOS_IFACE_RE.match(self.wifi_iface.strip()))

    def is_admin(self) -> bool:
        return is_admin()

    def _get_wifi_gateway_macos(self) -> str:
        # 1) 优先从 DHCP option 读取该网卡的 router 网关
        res = _run(["ipconfig", "getoption", self.wifi_iface, "router"])
        gw = self._first_ipv4(res.stdout)
        if gw:
            return gw

        # 2) 回退从 netstat -rn -f inet 按接口名查找默认路由或现有静态路由网关
        ns = _run(["netstat", "-rn", "-f", "inet"])
        for line in (ns.stdout or "").splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[-1] == self.wifi_iface:
                cand = self._first_ipv4(parts[1])
                if cand:
                    logger.info("macOS 网卡 {} 从路由表回读网关 {}", self.wifi_iface, cand)
                    return cand

        raise RuntimeError(f"macOS 网卡 {self.wifi_iface} WiFi 网关获取失败")

    def _get_wifi_gateway(self) -> str:
        if self._use_macos():
            return self._get_wifi_gateway_macos()

        # 1) 优先读默认网关（刚连上热点时 DHCP 会下发 0.0.0.0/0）
        result = _run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f'(Get-NetIPConfiguration -InterfaceAlias "{self.wifi_iface}")'
                ".IPv4DefaultGateway.NextHop",
            ]
        )
        gw = self._first_ipv4(result.stdout)
        if gw:
            return gw

        # 2) 同一随身 WiFi 第二次应用规则时，上次已删除 0.0.0.0/0 默认路由，
        #    改从该网卡上现有的 /32 或非零 NextHop 静态路由回读网关，避免重复应用报错。
        route_res = _run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f'Get-NetRoute -InterfaceAlias "{self.wifi_iface}" -AddressFamily IPv4 '
                "-ErrorAction SilentlyContinue | "
                "Where-Object { $_.NextHop -and $_.NextHop -ne '0.0.0.0' } | "
                "Select-Object -First 1 -ExpandProperty NextHop",
            ]
        )
        gw = self._first_ipv4(route_res.stdout)
        if gw:
            logger.info("网卡 {} 默认路由已剥离，复用现有路由网关 {}", self.wifi_iface, gw)
            return gw

        # 3) 兜底从 DHCP/WMI 网卡配置读取网关
        cim_res = _run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f'$idx = (Get-NetAdapter -Name "{self.wifi_iface}" -ErrorAction SilentlyContinue).InterfaceIndex; '
                "if ($idx) { (Get-CimInstance Win32_NetworkAdapterConfiguration "
                '-Filter "InterfaceIndex=$idx").DefaultIPGateway }',
            ]
        )
        gw = self._first_ipv4(cim_res.stdout)
        if gw:
            logger.info("网卡 {} 从 DHCP 配置回读网关 {}", self.wifi_iface, gw)
            return gw

        raise RuntimeError("WiFi 网关获取失败")

    @staticmethod
    def _first_ipv4(text: str) -> str:
        for line in (text or "").splitlines():
            cand = line.strip()
            parts = cand.split(".")
            if len(parts) == 4 and all(p.isdigit() and 0 <= int(p) <= 255 for p in parts):
                if cand != "0.0.0.0":
                    return cand
        return ""

    def _remove_host_routes(self, ips: list[str]) -> None:
        if self._use_macos():
            for ip in ips:
                _run(["route", "-n", "delete", "-host", ip])
                logger.info("macOS 删除旧专网路由 {}/32（如存在）", ip)
            return
        for ip in ips:
            cmd = [
                "powershell",
                "-NoProfile",
                "-Command",
                f'Get-NetRoute -DestinationPrefix "{ip}/32" '
                "-ErrorAction SilentlyContinue | Remove-NetRoute -Confirm:$false",
            ]
            _run(cmd)
            logger.info("删除旧专网路由 {}/32（如存在）", ip)

    def configure(self, target_ips: list[str], *, stale_ips: list[str] | None = None) -> bool:
        """写入当前专网 IP 的 /32 精确路由（Windows 同步剥离 WiFi 默认路由与钉高跃点）。"""
        if not self.is_admin():
            if self._use_macos():
                raise PermissionError("macOS 写入专网静态路由需要管理员权限（sudo）")
            raise PermissionError("路由配置需要管理员权限")

        gw = self._get_wifi_gateway()
        self.last_gateway = gw
        logger.info("WiFi 网关 = {}", gw)

        if self._use_macos():
            cleanup_ips = sorted({*(stale_ips or []), *target_ips})
            if cleanup_ips:
                self._remove_host_routes(cleanup_ips)
            for ip in target_ips:
                result = _run(["route", "-n", "add", "-host", ip, gw])
                if result.returncode != 0:
                    logger.error("macOS 添加专网路由失败 {}/32: {}", ip, result.stderr or result.stdout)
                    return False
                logger.success("macOS 添加专网路由 {}/32 via {}", ip, gw)
            return True

        # 删除 WiFi 默认路由（防止抢占外网）
        del_cmd = [
            "powershell",
            "-NoProfile",
            "-Command",
            f'Get-NetRoute -InterfaceAlias "{self.wifi_iface}" '
            '-DestinationPrefix "0.0.0.0/0" -ErrorAction SilentlyContinue '
            "| Remove-NetRoute -Confirm:$false",
        ]
        _run(del_cmd)
        logger.info("已删除 WiFi 默认路由（如存在）")

        # 钉高专网卡跃点数（Metric=500），防止 4G 随身 WiFi DHCP 续租后自动恢复默认路由并抢占办公外网流量
        metric_cmd = [
            "powershell",
            "-NoProfile",
            "-Command",
            f'Set-NetIPInterface -InterfaceAlias "{self.wifi_iface}" '
            "-AddressFamily IPv4 -InterfaceMetric 500 -ErrorAction SilentlyContinue",
        ]
        _run(metric_cmd)
        logger.info("已将专网卡 {} 跃点数钉高至 500", self.wifi_iface)

        cleanup_ips = sorted({*(stale_ips or []), *target_ips})
        if cleanup_ips:
            self._remove_host_routes(cleanup_ips)

        for ip in target_ips:
            add_cmd = [
                "powershell",
                "-NoProfile",
                "-Command",
                f'New-NetRoute -DestinationPrefix "{ip}/32" '
                f'-InterfaceAlias "{self.wifi_iface}" -NextHop {gw} '
                "-RouteMetric 1 -PolicyStore ActiveStore",
            ]
            result = _run(add_cmd)
            if result.returncode != 0:
                logger.error("添加专网路由失败 {}/32: {}", ip, result.stderr)
                return False
            logger.success("添加专网路由 {}/32 via {}", ip, gw)
        return True

    def cleanup(self, target_ips: list[str]) -> bool:
        """删除本工具添加的所有专网 /32 路由。"""
        if self._use_macos():
            for ip in target_ips:
                _run(["route", "-n", "delete", "-host", ip])
                logger.info("macOS 清理专网路由 {}/32", ip)
            return True
        for ip in target_ips:
            cmd = [
                "powershell",
                "-NoProfile",
                "-Command",
                f'Get-NetRoute -DestinationPrefix "{ip}/32" '
                "-ErrorAction SilentlyContinue | Remove-NetRoute -Confirm:$false",
            ]
            _run(cmd)
            logger.info("清理专网路由 {}/32", ip)
        return True
