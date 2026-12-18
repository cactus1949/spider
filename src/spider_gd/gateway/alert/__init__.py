"""告警网关（链路4）—— 单向推送。"""

from __future__ import annotations

from spider_gd.gateway.alert.alert_gateway import AlertGateway, NullAlertGateway
from spider_gd.gateway.alert.email_sender import (
    SmtpEmailConfig,
    send_email,
    send_email_detailed,
)
from spider_gd.gateway.alert.webhook_sender import build_dingtalk_signed_url, send_dingtalk

__all__ = [
    "AlertGateway",
    "NullAlertGateway",
    "SmtpEmailConfig",
    "build_dingtalk_signed_url",
    "send_dingtalk",
    "send_email",
    "send_email_detailed",
]
