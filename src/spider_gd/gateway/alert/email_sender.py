"""标准库 SMTP 邮件发送器（支持告警文本 + 任务结果 ZIP 附件）。

仅依赖 Python 标准库（smtplib / ssl / email），打包 PyInstaller EXE 零额外依赖：
- 支持 SSL (465)、STARTTLS (587)、无加密中继 (25/本地测试) 及自动推断 (auto)
- 支持多人收件（英文/中文逗号、分号或换行分隔）
- 支持可选附件（如采集产物 ZIP），自动处理 UTF-8 中文主题、正文与附件文件名
- 阻塞式 SMTP I/O 放进 asyncio.to_thread，避免阻塞 FastAPI 事件循环
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
import mimetypes
from pathlib import Path
import re
import smtplib
import socket
import ssl
from typing import Sequence

from loguru import logger

_RECIPIENT_SPLIT_RE = re.compile(r"[,;，；\r\n]+")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_VALID_SECURITIES = frozenset({"auto", "ssl", "starttls", "none"})


@dataclass(frozen=True)
class SmtpEmailConfig:
    """SMTP 邮件发送配置。"""

    smtp_host: str
    smtp_port: int = 465
    smtp_security: str = "auto"  # auto / ssl / starttls / none
    username: str = ""
    password: str = ""
    from_addr: str = ""
    to_addrs: str | Sequence[str] = ""


def parse_recipients(raw: str | Sequence[str] | None) -> list[str]:
    """解析并去重收件人邮箱列表（支持逗号/分号/中文标点/换行分隔）。"""
    items: list[str] = []
    if raw is None:
        return items
    if isinstance(raw, str):
        candidates = _RECIPIENT_SPLIT_RE.split(raw)
    else:
        candidates = []
        for entry in raw:
            candidates.extend(_RECIPIENT_SPLIT_RE.split(str(entry or "")))
    seen: set[str] = set()
    for part in candidates:
        addr = part.strip()
        if not addr:
            continue
        key = addr.lower()
        if key in seen:
            continue
        seen.add(key)
        items.append(addr)
    return items


def resolve_smtp_security(security: str, port: int) -> str:
    """根据显式配置或端口推断 SMTP 加密方式。"""
    norm = (security or "auto").strip().lower()
    if norm in {"ssl", "smtps"}:
        return "ssl"
    if norm in {"starttls", "tls"}:
        return "starttls"
    if norm in {"none", "plain", "off"}:
        return "none"
    # auto: 465 走隐式 SSL，587 走 STARTTLS，其余端口（如 25 / 1025 本地测试）走明文
    if int(port) == 465:
        return "ssl"
    if int(port) == 587:
        return "starttls"
    return "none"


def validate_smtp_email_config(config: SmtpEmailConfig) -> list[str]:
    """校验 SMTP 配置完整性，返回可读错误列表。"""
    errors: list[str] = []
    host = (config.smtp_host or "").strip()
    if not host:
        errors.append("SMTP 服务器地址未配置")
    try:
        port = int(config.smtp_port)
        if not (1 <= port <= 65535):
            errors.append(f"SMTP 端口无效: {config.smtp_port}")
    except (TypeError, ValueError):
        errors.append(f"SMTP 端口无效: {config.smtp_port}")

    sec = (config.smtp_security or "auto").strip().lower()
    if sec not in _VALID_SECURITIES:
        errors.append(f"不支持的 SMTP 加密方式: {config.smtp_security}")

    sender = (config.from_addr or config.username or "").strip()
    if not sender:
        errors.append("发件邮箱账号未配置")
    elif not _EMAIL_RE.match(sender):
        errors.append(f"发件邮箱格式无效: {sender}")

    recipients = parse_recipients(config.to_addrs)
    if not recipients:
        errors.append("收件邮箱未配置")
    else:
        bad = [addr for addr in recipients if not _EMAIL_RE.match(addr)]
        if bad:
            errors.append(f"收件邮箱格式无效: {', '.join(bad)}")
    return errors


def _build_email_message(
    *,
    from_addr: str,
    to_addrs: list[str],
    subject: str,
    content: str,
    attachment_path: str | Path | None = None,
) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = ", ".join(to_addrs)
    msg["Subject"] = subject.strip() or "spider-gd 通知"
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid()
    msg.set_content(content or "", subtype="plain", charset="utf-8")

    if attachment_path is not None:
        path = Path(attachment_path)
        if not path.is_file():
            raise FileNotFoundError(f"邮件附件不存在: {path}")
        guessed, _ = mimetypes.guess_type(path.name)
        if guessed and "/" in guessed:
            maintype, subtype = guessed.split("/", 1)
        else:
            maintype, subtype = "application", "octet-stream"
        msg.add_attachment(
            path.read_bytes(),
            maintype=maintype,
            subtype=subtype,
            filename=path.name,
        )
    return msg


def _format_smtp_error(exc: Exception, host: str, port: int) -> str:
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return "SMTP 登录认证失败，请核对邮箱账号与授权码（QQ/163/企业邮需填写客户端授权码而非网页登录密码）"
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return f"收件邮箱被服务器拒绝: {list(exc.recipients.keys())}"
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return f"发件邮箱 {exc.sender} 被服务器拒绝，请确认发件人与登录账号一致"
    if isinstance(exc, smtplib.SMTPConnectError):
        return f"无法连接 SMTP 服务器 {host}:{port}（{exc.smtp_code}）"
    if isinstance(exc, ssl.SSLError):
        return f"SMTP SSL/TLS 握手失败（{host}:{port}），请检查端口与加密方式是否匹配（465=SSL，587=STARTTLS）"
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return f"连接 SMTP 服务器 {host}:{port} 超时，请检查外网/办公网络与防火墙设置"
    if isinstance(exc, socket.gaierror):
        return f"无法解析 SMTP 服务器域名 {host}，请检查 DNS 或服务器地址"
    if isinstance(exc, OSError):
        return f"连接 SMTP 服务器 {host}:{port} 失败: {exc}"
    return str(exc)


def _send_email_sync(
    config: SmtpEmailConfig,
    *,
    subject: str,
    content: str,
    attachment_path: str | Path | None = None,
    timeout_sec: float = 15.0,
) -> tuple[bool, str]:
    errors = validate_smtp_email_config(config)
    if errors:
        return False, "；".join(errors)

    host = config.smtp_host.strip()
    port = int(config.smtp_port)
    security = resolve_smtp_security(config.smtp_security, port)
    username = config.username.strip()
    password = config.password or ""
    from_addr = (config.from_addr or username).strip()
    to_addrs = parse_recipients(config.to_addrs)

    try:
        msg = _build_email_message(
            from_addr=from_addr,
            to_addrs=to_addrs,
            subject=subject,
            content=content,
            attachment_path=attachment_path,
        )
    except Exception as exc:
        return False, str(exc)

    timeout = max(3.0, float(timeout_sec))
    try:
        if security == "ssl":
            ctx = ssl.create_default_context()
            with smtplib.SMTP_SSL(host, port, timeout=timeout, context=ctx) as server:
                server.ehlo()
                if username and password:
                    server.login(username, password)
                server.send_message(msg, from_addr=from_addr, to_addrs=to_addrs)
        else:
            with smtplib.SMTP(host, port, timeout=timeout) as server:
                server.ehlo()
                if security == "starttls":
                    ctx = ssl.create_default_context()
                    server.starttls(context=ctx)
                    server.ehlo()
                if username and password:
                    server.login(username, password)
                server.send_message(msg, from_addr=from_addr, to_addrs=to_addrs)
        return True, ""
    except Exception as exc:
        return False, _format_smtp_error(exc, host, port)


async def send_email_detailed(
    config: SmtpEmailConfig,
    content: str,
    *,
    title: str = "spider-gd 通知",
    attachment_path: str | Path | None = None,
    timeout_sec: float = 15.0,
    retry_attempts: int = 2,
    retry_delay_sec: float = 0.5,
) -> tuple[bool, str]:
    """异步发送邮件（带重试），返回 ``(ok, error_message)``。"""
    attempts = max(1, int(retry_attempts))
    delay = max(0.0, float(retry_delay_sec))
    last_err = ""
    for attempt in range(1, attempts + 1):
        ok, err = await asyncio.to_thread(
            _send_email_sync,
            config,
            subject=title,
            content=content,
            attachment_path=attachment_path,
            timeout_sec=timeout_sec,
        )
        if ok:
            return True, ""
        last_err = err or "邮件发送失败"
        # 配置错误或认证错误无需重试，避免频繁输错触发邮箱风控
        if any(
            marker in last_err
            for marker in ("未配置", "格式无效", "认证失败", "被服务器拒绝", "不存在")
        ):
            logger.warning("SMTP 邮件发送失败（不重试）: {}", last_err)
            return False, last_err
        logger.warning("SMTP 邮件发送失败 ({}/{}): {}", attempt, attempts, last_err)
        if attempt < attempts and delay > 0:
            await asyncio.sleep(delay * attempt)
    return False, last_err


async def send_email(
    config: SmtpEmailConfig,
    content: str,
    *,
    title: str = "spider-gd 通知",
    attachment_path: str | Path | None = None,
    timeout_sec: float = 15.0,
    retry_attempts: int = 2,
    retry_delay_sec: float = 0.5,
) -> bool:
    """异步发送邮件，返回是否成功。"""
    ok, _ = await send_email_detailed(
        config,
        content,
        title=title,
        attachment_path=attachment_path,
        timeout_sec=timeout_sec,
        retry_attempts=retry_attempts,
        retry_delay_sec=retry_delay_sec,
    )
    return ok
