"""双网络连通性验证（专网可达 + 外网可达 + 路由正确）。

实现 :class:`spider_gd.interfaces.network.INetworkValidator`。
"""

from __future__ import annotations

import socket

from loguru import logger

from spider_gd.infrastructure.network._powershell import run_ps, run_ps_json
from spider_gd.interfaces.network import ValidateReport

_DEFAULT_RUN_PS = run_ps


def _tcp_connect_probe(host: str, port: int, timeout: float = 3.0) -> bool:
    """直连 TCP 握手探测（毫秒级，走 OS 内核路由表、不受系统 HTTP 代理影响）。"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class NetworkValidator:
    def validate(
        self,
        target_domain: str,
        target_ips: list[str],
        *,
        private_iface: str = "",
        public_iface: str = "",
        private_probe_port: int = 443,
        public_probe_host: str = "www.baidu.com",
        public_probe_port: int = 443,
    ) -> ValidateReport:
        use_ps_probe = run_ps is not _DEFAULT_RUN_PS
        # 1. 专网探测（默认 443，支持从规则或站点 URL 推断实际端口，如 80/8080/18800）：
        #    有动态解析 IP 时优先测 IP，避免再次走系统 DNS。
        probe_port = int(private_probe_port) if 1 <= int(private_probe_port or 0) <= 65535 else 443
        private_targets = target_ips or [target_domain]
        private_ok = False
        for target in private_targets:
            if use_ps_probe:
                private_out = run_ps(f"(Test-NetConnection {target} -Port {probe_port}).TcpTestSucceeded")
                ok = private_out.strip().lower() == "true"
            else:
                ok = _tcp_connect_probe(target, probe_port, timeout=3.0)
            if ok:
                private_ok = True
                break

        # 2. 外网：验证公网默认出口仍可访问 HTTPS。
        if use_ps_probe:
            public_out = run_ps(
                f"(Test-NetConnection {public_probe_host} -Port {public_probe_port}).TcpTestSucceeded"
            )
            public_ok = public_out.strip().lower() == "true"
        else:
            public_ok = _tcp_connect_probe(public_probe_host, public_probe_port, timeout=3.0)

        # 3. 专网 /32 路由是否存在，且可选校验落在指定 U-Key/WiFi 网卡上；
        #    若配置了外网网卡，同时确认默认 0.0.0.0/0 出口仍指向外网网卡。
        routes = run_ps_json(
            "Get-NetRoute | Select-Object DestinationPrefix,NextHop,InterfaceAlias,RouteMetric,ifIndex"
        )
        routes_ok = True
        if target_ips:
            for ip in target_ips:
                prefix = f"{ip}/32"
                matches = [r for r in routes if r.get("DestinationPrefix") == prefix]
                if private_iface:
                    matches = [r for r in matches if r.get("InterfaceAlias") == private_iface]
                if not matches:
                    routes_ok = False
                    break

        public_route_note = ""
        if public_iface:
            default_routes = [
                r for r in routes if r.get("DestinationPrefix") == "0.0.0.0/0"
            ]
            pub_defaults = [
                r for r in default_routes if r.get("InterfaceAlias") == public_iface
            ]
            if not pub_defaults:
                public_route_note = (
                    f"外网网卡 {public_iface} 当前无默认路由 0.0.0.0/0，请检查网线或办公 WiFi 连接"
                )
                logger.warning(public_route_note)

        report = ValidateReport(
            public_ok=public_ok,
            private_ok=private_ok,
            routes_ok=routes_ok,
        )
        if public_route_note:
            report.details.append(f"WARN {public_route_note}")
        elif public_iface:
            report.details.append(f"OK 外网默认出口: {public_iface}")
        logger.info(
            "验证结果 public={} private={} routes={} passed={}",
            public_ok,
            private_ok,
            routes_ok,
            report.passed,
        )
        return report
