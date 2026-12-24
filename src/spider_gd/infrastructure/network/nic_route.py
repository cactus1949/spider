"""指定网卡上传链路准备（网线 / 内网专用网卡）。

核心原则：
1. 绝不修改或删除所选网卡的 ``0.0.0.0/0`` 默认路由（区别于随身 WiFi 专网的
   ``RouteWriter.configure``），避免误断办公网线或内网出口。
2. 同网段或系统路由表已命中该网卡时，无需管理员权限，直接通过
   ``httpx.AsyncHTTPTransport(local_address=iface_ip)`` 绑定源 IP 发送。
3. 跨网段内网目标且默认路由落在其他网卡时：
   - 若目标为域名，先尝试通过所选网卡的 DNS 解析；
   - 若当前进程具备管理员权限，仅补充一条目标 IP 的 ``/32`` 精准主机路由指向该网卡网关；
   - 若无管理员权限，返回清晰的排查诊断文案，不静默超时。
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import sys
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from loguru import logger

from spider_gd.infrastructure.network.route_writer import is_admin
from spider_gd.infrastructure.proc import run_capture

_IPV4_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")


@dataclass
class InterfaceRoutePlan:
    """指定网卡上传前准备结果。"""

    ok: bool
    interface_name: str
    local_ip: str = ""
    target_host: str = ""
    resolved_ip: str = ""
    route_added: bool = False
    message: str = ""
    details: list[str] = field(default_factory=list)


def _is_ipv4(text: str) -> bool:
    try:
        ipaddress.IPv4Address((text or "").strip())
        return True
    except ValueError:
        return False


def _first_valid_ipv4(text: str) -> str:
    for m in _IPV4_RE.finditer(text or ""):
        cand = m.group(1)
        try:
            addr = ipaddress.IPv4Address(cand)
        except ValueError:
            continue
        if not addr.is_unspecified and not addr.is_loopback and not addr.is_link_local:
            return str(addr)
    return ""


def get_interface_ipv4_and_gateway(
    interface_name: str, *, platform_name: str | None = None
) -> tuple[str, str, str]:
    """查询指定网卡的 (ipv4, gateway, status)。未找到或无 IP 时对应项为空串。"""
    iface = (interface_name or "").strip()
    if not iface:
        return "", "", ""
    plat = (platform_name or sys.platform).lower()
    if plat in {"win32", "windows"}:
        ps = (
            f'$ad = Get-NetAdapter -Name "{iface}" -ErrorAction SilentlyContinue; '
            f'$cfg = Get-NetIPConfiguration -InterfaceAlias "{iface}" -ErrorAction SilentlyContinue; '
            '$ip = ($cfg.IPv4Address | Select-Object -First 1 -ExpandProperty IPAddress); '
            '$gw = ($cfg.IPv4DefaultGateway | Select-Object -First 1 -ExpandProperty NextHop); '
            'if (-not $gw) { '
            f'  $gw = Get-NetRoute -InterfaceAlias "{iface}" -AddressFamily IPv4 -ErrorAction SilentlyContinue '
            '  | Where-Object { $_.NextHop -and $_.NextHop -ne "0.0.0.0" } '
            '  | Select-Object -First 1 -ExpandProperty NextHop '
            '}; '
            '@{ status = if ($ad) { [string]$ad.Status } else { "" }; '
            '   ip = if ($ip) { [string]$ip } else { "" }; '
            '   gw = if ($gw) { [string]$gw } else { "" } } | ConvertTo-Json -Compress'
        )
        res = run_capture(["powershell", "-NoProfile", "-Command", ps], timeout=12)
        if res.returncode == 0 and res.stdout.strip():
            try:
                data = json.loads(res.stdout.strip())
                return (
                    _first_valid_ipv4(str(data.get("ip") or "")),
                    _first_valid_ipv4(str(data.get("gw") or "")),
                    str(data.get("status") or "").strip(),
                )
            except Exception:
                pass
        return "", "", ""

    # macOS / Linux: ifconfig + ipconfig/route
    res = run_capture(["ifconfig", iface], timeout=6)
    if res.returncode != 0 or not res.stdout:
        return "", "", "missing"
    ip = ""
    status = "Up" if "UP" in res.stdout else "Down"
    for line in res.stdout.splitlines():
        s = line.strip()
        if s.startswith("status:"):
            st = s.split(":", 1)[1].strip().lower()
            status = "Up" if st == "active" else "Disconnected"
        elif s.startswith("inet ") and not ip:
            parts = s.split()
            if len(parts) >= 2 and _is_ipv4(parts[1]):
                ip = parts[1]
    gw = ""
    if plat == "darwin":
        gw_res = run_capture(["ipconfig", "getoption", iface, "router"], timeout=4)
        gw = _first_valid_ipv4(gw_res.stdout)
    return ip, gw, status


def _resolve_host_for_interface(host: str, interface_name: str, plat: str) -> str:
    if _is_ipv4(host):
        return host
    if plat in {"win32", "windows"}:
        # 优先使用指定网卡配置的 DNS 服务器解析内网域名
        ps = (
            f'$dns = (Get-DnsClientServerAddress -InterfaceAlias "{interface_name}" '
            '-AddressFamily IPv4 -ErrorAction SilentlyContinue).ServerAddresses; '
            'foreach ($s in $dns) { '
            f'  $r = Resolve-DnsName -Name "{host}" -Server $s -Type A -ErrorAction SilentlyContinue '
            '  | Where-Object { $_.IPAddress } | Select-Object -First 1 -ExpandProperty IPAddress; '
            '  if ($r) { Write-Output $r; break } '
            '}'
        )
        res = run_capture(["powershell", "-NoProfile", "-Command", ps], timeout=8)
        ip = _first_valid_ipv4(res.stdout)
        if ip:
            return ip
    try:
        infos = socket.getaddrinfo(host, None, socket.AF_INET)
        for info in infos:
            cand = str(info[4][0])
            if _is_ipv4(cand):
                return cand
    except OSError:
        pass
    return ""


def _windows_find_route_interface(remote_ip: str) -> str:
    ps = (
        f'(Find-NetRoute -RemoteIPAddress "{remote_ip}" -ErrorAction SilentlyContinue '
        '| Select-Object -Last 1).InterfaceAlias'
    )
    res = run_capture(["powershell", "-NoProfile", "-Command", ps], timeout=8)
    if res.returncode == 0:
        for line in (res.stdout or "").splitlines():
            text = line.strip()
            if text:
                return text
    return ""


def _windows_ensure_host_route(remote_ip: str, interface_name: str, gateway: str) -> tuple[bool, str]:
    """仅补充一条目标 IP 的 /32 精准路由，绝不触碰任何 0.0.0.0/0 默认路由。"""
    ps = (
        f'Get-NetRoute -DestinationPrefix "{remote_ip}/32" -ErrorAction SilentlyContinue '
        '| Remove-NetRoute -Confirm:$false; '
        f'New-NetRoute -DestinationPrefix "{remote_ip}/32" '
        f'-InterfaceAlias "{interface_name}" -NextHop {gateway} '
        '-RouteMetric 1 -PolicyStore ActiveStore -ErrorAction Stop | Out-Null'
    )
    res = run_capture(["powershell", "-NoProfile", "-Command", ps], timeout=12)
    if res.returncode == 0:
        return True, f"已为 {remote_ip}/32 写入经由「{interface_name}」({gateway}) 的精准路由"
    err = (res.stderr or res.stdout or "写入路由失败").strip()
    return False, f"写入 {remote_ip}/32 精准路由失败：{err[:200]}"


def prepare_interface_route(
    interface_name: str,
    target_url: str,
    *,
    platform_name: str | None = None,
) -> InterfaceRoutePlan:
    """为指定网卡上传校验网卡状态、解析目标并确保路由可达（绝不修改默认路由）。"""
    iface = (interface_name or "").strip()
    if not iface:
        return InterfaceRoutePlan(ok=False, interface_name="", message="未选择上传网卡")

    plat = (platform_name or sys.platform).lower()
    local_ip, gateway, status = get_interface_ipv4_and_gateway(iface, platform_name=plat)
    if status.lower() in {"disconnected", "down", "disabled", "not present", "missing"} and not local_ip:
        return InterfaceRoutePlan(
            ok=False,
            interface_name=iface,
            message=f"所选网卡「{iface}」未连接（状态：{status}），请检查网线或网卡状态",
        )
    if not local_ip:
        return InterfaceRoutePlan(
            ok=False,
            interface_name=iface,
            message=f"所选网卡「{iface}」未获取到有效 IPv4 地址，请检查网线或 DHCP 配置",
        )

    parsed = urlsplit((target_url or "").strip())
    host = (parsed.hostname or "").strip()
    details = [f"选定网卡「{iface}」源地址 {local_ip}"]
    if not host:
        return InterfaceRoutePlan(
            ok=True,
            interface_name=iface,
            local_ip=local_ip,
            message=f"已绑定网卡「{iface}」({local_ip})",
            details=details,
        )

    resolved_ip = _resolve_host_for_interface(host, iface, plat)
    if not resolved_ip:
        return InterfaceRoutePlan(
            ok=False,
            interface_name=iface,
            local_ip=local_ip,
            target_host=host,
            message=f"无法通过网卡「{iface}」解析上传目标域名「{host}」，请确认内网 DNS 或改填 IP",
            details=details,
        )
    if resolved_ip != host:
        details.append(f"域名解析 {host} → {resolved_ip}")

    if plat in {"win32", "windows"}:
        routed_iface = _windows_find_route_interface(resolved_ip)
        if routed_iface and routed_iface.lower() == iface.lower():
            details.append(f"系统路由已指向「{iface}」，直连绑定发送")
            return InterfaceRoutePlan(
                ok=True,
                interface_name=iface,
                local_ip=local_ip,
                target_host=host,
                resolved_ip=resolved_ip,
                message=f"已就绪：走网卡「{iface}」({local_ip})",
                details=details,
            )
        if routed_iface and routed_iface.lower() != iface.lower():
            if not gateway:
                return InterfaceRoutePlan(
                    ok=False,
                    interface_name=iface,
                    local_ip=local_ip,
                    target_host=host,
                    resolved_ip=resolved_ip,
                    message=(
                        f"目标 {resolved_ip} 当前系统路由指向「{routed_iface}」而非「{iface}」，"
                        f"且「{iface}」未配置网关，无法自动跨网段路由"
                    ),
                    details=details,
                )
            if not is_admin():
                return InterfaceRoutePlan(
                    ok=False,
                    interface_name=iface,
                    local_ip=local_ip,
                    target_host=host,
                    resolved_ip=resolved_ip,
                    message=(
                        f"目标 {resolved_ip} 当前默认路由指向「{routed_iface}」而非所选网卡「{iface}」；"
                        "请以管理员身份运行软件以自动补充 /32 精准路由，或在系统中为该内网段配置静态路由"
                    ),
                    details=details,
                )
            ok, route_msg = _windows_ensure_host_route(resolved_ip, iface, gateway)
            details.append(route_msg)
            if not ok:
                logger.warning("上传指定网卡补路由失败: {}", route_msg)
                return InterfaceRoutePlan(
                    ok=False,
                    interface_name=iface,
                    local_ip=local_ip,
                    target_host=host,
                    resolved_ip=resolved_ip,
                    message=route_msg,
                    details=details,
                )
            return InterfaceRoutePlan(
                ok=True,
                interface_name=iface,
                local_ip=local_ip,
                target_host=host,
                resolved_ip=resolved_ip,
                route_added=True,
                message=f"已补精准路由并绑定网卡「{iface}」({local_ip})",
                details=details,
            )

    return InterfaceRoutePlan(
        ok=True,
        interface_name=iface,
        local_ip=local_ip,
        target_host=host,
        resolved_ip=resolved_ip,
        message=f"已绑定网卡「{iface}」({local_ip})",
        details=details,
    )
