"""真实本地 TCP SMTP 端到端测试：邮件告警、附件发送、密码脱敏、失败重试与配置校验。"""

from __future__ import annotations

import asyncio
import base64
from email import policy
from email.parser import BytesParser
from pathlib import Path
import socket
import threading
import zipfile

import pytest

from spider_gd.config.delivery_env import delivery_env_values_to_overrides
from spider_gd.config.settings import AppSettings, load_config
from spider_gd.gateway.alert.alert_gateway import AlertGateway
from spider_gd.gateway.alert.email_sender import (
    SmtpEmailConfig,
    parse_recipients,
    resolve_smtp_security,
    send_email_detailed,
    validate_smtp_email_config,
)
from spider_gd.interfaces.alert import AlertLevel


class _LocalSmtpCaptureServer:
    """轻量真实 RFC 5321 TCP SMTP 服务端（后台线程），用于无外网闭环验证 smtplib 真发信。"""

    def __init__(self, *, expected_user: str = "", expected_pass: str = "") -> None:
        self.expected_user = expected_user
        self.expected_pass = expected_pass
        self.messages: list[dict[str, object]] = []
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(5)
        self._sock.settimeout(0.2)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=2.0)

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except OSError:
                continue
            with conn:
                self._handle_client(conn)

    def _handle_client(self, conn: socket.socket) -> None:
        conn.settimeout(5.0)
        rf = conn.makefile("rb")
        wf = conn.makefile("wb")

        def send(line: str) -> None:
            wf.write((line + "\r\n").encode("utf-8"))
            wf.flush()

        send("220 localhost ESMTP test-capture")
        mail_from = ""
        rcpt_to: list[str] = []
        authed = not bool(self.expected_user)

        while True:
            raw_line = rf.readline()
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
            upper = line.upper()
            if upper.startswith("EHLO") or upper.startswith("HELO"):
                send("250-localhost")
                send("250 AUTH PLAIN LOGIN")
            elif upper.startswith("AUTH PLAIN"):
                parts = line.split(" ", 2)
                b64 = parts[2].strip() if len(parts) >= 3 else ""
                if not b64:
                    send("334 ")
                    b64 = rf.readline().decode("utf-8", errors="replace").strip()
                decoded = base64.b64decode(b64).decode("utf-8", errors="replace").split("\x00")
                user = decoded[1] if len(decoded) >= 3 else ""
                pwd = decoded[2] if len(decoded) >= 3 else ""
                if user == self.expected_user and pwd == self.expected_pass:
                    authed = True
                    send("235 Authentication successful")
                else:
                    send("535 Authentication failed")
            elif upper.startswith("AUTH LOGIN"):
                send("334 VXNlcm5hbWU6")
                u_b64 = rf.readline().decode("utf-8", errors="replace").strip()
                send("334 UGFzc3dvcmQ6")
                p_b64 = rf.readline().decode("utf-8", errors="replace").strip()
                user = base64.b64decode(u_b64).decode("utf-8", errors="replace")
                pwd = base64.b64decode(p_b64).decode("utf-8", errors="replace")
                if user == self.expected_user and pwd == self.expected_pass:
                    authed = True
                    send("235 Authentication successful")
                else:
                    send("535 Authentication failed")
            elif upper.startswith("MAIL FROM:"):
                if not authed:
                    send("530 Authentication required")
                    continue
                mail_from = line.split(":", 1)[1].strip().strip("<>")
                rcpt_to = []
                send("250 OK")
            elif upper.startswith("RCPT TO:"):
                rcpt_to.append(line.split(":", 1)[1].strip().strip("<>"))
                send("250 OK")
            elif upper == "DATA":
                send("354 End data with <CR><LF>.<CR><LF>")
                buf = bytearray()
                while True:
                    dline = rf.readline()
                    if not dline or dline in (b".\r\n", b".\n"):
                        break
                    if dline.startswith(b".."):
                        dline = dline[1:]
                    buf.extend(dline)
                parsed = BytesParser(policy=policy.default).parsebytes(bytes(buf))
                self.messages.append({
                    "mail_from": mail_from,
                    "rcpt_to": list(rcpt_to),
                    "subject": str(parsed["Subject"] or ""),
                    "raw": bytes(buf),
                    "parsed": parsed,
                })
                send("250 Message accepted")
            elif upper == "QUIT":
                send("221 Bye")
                break
            else:
                send("250 OK")


@pytest.mark.unit
def test_email_helpers_and_validation() -> None:
    assert parse_recipients("a@example.com, b@example.com；A@example.com\nc@example.com") == [
        "a@example.com",
        "b@example.com",
        "c@example.com",
    ]
    assert resolve_smtp_security("auto", 465) == "ssl"
    assert resolve_smtp_security("auto", 587) == "starttls"
    assert resolve_smtp_security("auto", 25) == "none"
    assert resolve_smtp_security("ssl", 587) == "ssl"

    errs = validate_smtp_email_config(SmtpEmailConfig(smtp_host="", smtp_port=465))
    assert any("SMTP 服务器" in e for e in errs)
    assert any("发件邮箱" in e for e in errs)
    assert any("收件邮箱" in e for e in errs)

    bad_rcpt = validate_smtp_email_config(
        SmtpEmailConfig(
            smtp_host="smtp.qq.com",
            smtp_port=465,
            username="bot@qq.com",
            to_addrs="not-an-email",
        )
    )
    assert any("收件邮箱格式无效" in e for e in bad_rcpt)


@pytest.mark.unit
async def test_real_smtp_alert_auth_attachment_and_bad_password(tmp_path: Path) -> None:
    srv = _LocalSmtpCaptureServer(expected_user="bot@example.com", expected_pass="AUTH_SECRET_88")
    srv.start()
    try:
        # 1) 错误授权码应明确返回认证失败且不重试
        bad_cfg = SmtpEmailConfig(
            smtp_host="127.0.0.1",
            smtp_port=srv.port,
            smtp_security="none",
            username="bot@example.com",
            password="WRONG",
            to_addrs="ops@example.com",
        )
        ok, err = await send_email_detailed(bad_cfg, "正文", title="测试", retry_attempts=3)
        assert ok is False
        assert "认证失败" in err

        # 2) 正确凭据 + 多收件人 + 中文主题正文 + 真实 ZIP 附件
        zip_path = tmp_path / "广东电力_2026-12-16.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("report.txt", "hello-cgn")
        zip_bytes = zip_path.read_bytes()

        good_cfg = SmtpEmailConfig(
            smtp_host="127.0.0.1",
            smtp_port=srv.port,
            smtp_security="none",
            username="bot@example.com",
            password="AUTH_SECRET_88",
            to_addrs="ops1@example.com, ops2@example.com",
        )
        ok2, err2 = await send_email_detailed(
            good_cfg,
            "阳江明阳风电采集完成，附件见压缩包。",
            title="广东电力采集完成",
            attachment_path=zip_path,
        )
        assert ok2 is True and err2 == ""
        assert len(srv.messages) == 1
        rec = srv.messages[0]
        assert rec["mail_from"] == "bot@example.com"
        assert rec["rcpt_to"] == ["ops1@example.com", "ops2@example.com"]
        assert rec["subject"] == "广东电力采集完成"
        parsed = rec["parsed"]
        assert "阳江明阳风电采集完成" in parsed.get_body(preferencelist=("plain",)).get_content()
        attachments = list(parsed.iter_attachments())
        assert len(attachments) == 1
        assert attachments[0].get_filename() == zip_path.name
        assert attachments[0].get_payload(decode=True) == zip_bytes
    finally:
        srv.stop()


@pytest.mark.unit
async def test_settings_api_email_masking_alert_test_and_delivery_hook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    from spider_gd.app import _build_delivery_hook, assemble, build_delivery_test_plan
    from spider_gd.gateway.api.server import create_app
    from spider_gd.gateway.control_service import ControlService

    srv = _LocalSmtpCaptureServer(expected_user="sender@example.com", expected_pass="SMTP_CODE_999")
    srv.start()
    home = tmp_path / "email_home"
    dl = home / "downloads"
    dl.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SPIDER_GD_HOME", str(home))
    monkeypatch.setenv("SPIDER_GD_CHANNEL", "beta")

    settings = load_config("configs/mode_d_offline.yaml")
    settings.log.persist_to_file = False
    settings.storage.data_dir = str(dl)
    ctx = assemble(settings)
    try:
        client = TestClient(create_app(ControlService(ctx)))

        # 保存邮箱配置
        put_res = client.put("/api/settings", json={
            "settings": {
                "deliveryEnabled": "true",
                "deliveryBackend": "smtp_email",
                "deliveryEmailSmtpHost": "127.0.0.1",
                "deliveryEmailSmtpPort": str(srv.port),
                "deliveryEmailSmtpSecurity": "none",
                "deliveryEmailUsername": "sender@example.com",
                "deliveryEmailPassword": "SMTP_CODE_999",
                "deliveryEmailTo": "lead@example.com; ops@example.com",
            }
        })
        assert put_res.status_code == 200
        # 响应读回密码必须打星脱敏
        assert put_res.json()["settings"]["deliveryEmailPassword"] == "******"

        get_res = client.get("/api/settings")
        assert get_res.status_code == 200
        assert get_res.json()["settings"]["deliveryEmailPassword"] == "******"

        # 再次只改收件人、不传密码，原授权码必须被保留
        put_res2 = client.put("/api/settings", json={
            "settings": {
                "deliveryEmailTo": "lead@example.com",
                "deliveryEmailPassword": "",
            }
        })
        assert put_res2.status_code == 200
        assert ctx.state_store.get_setting("deliveryEmailPassword") == "SMTP_CODE_999"

        # 调 /api/alert/test 真发测试邮件
        test_res = client.post("/api/alert/test")
        assert test_res.status_code == 200
        assert test_res.json()["sent"] is True
        assert len(srv.messages) == 1
        assert srv.messages[0]["rcpt_to"] == ["lead@example.com"]
        assert "测试通知" in srv.messages[0]["parsed"].get_body().get_content()

        # 调 delivery plan 与 delivery hook 发 ZIP 附件
        zip_file = tmp_path / "task_result.zip"
        with zipfile.ZipFile(zip_file, "w") as zf:
            zf.writestr("a.csv", "k,v\n1,2\n")
        plan = build_delivery_test_plan(ctx, file_path=zip_file, dry_run=True)
        assert plan["ok"] is True
        assert plan["smtp_email_configured"] is True
        assert any("SMTP 邮件附件直发" in a for a in plan["actions"])

        hook = _build_delivery_hook(ctx)
        assert hook is not None
        await hook("task-email-1", str(tmp_path), str(zip_file), {"total": 2, "success": 2, "failed": 0})
        assert len(srv.messages) == 2
        att = list(srv.messages[1]["parsed"].iter_attachments())
        assert len(att) == 1 and att[0].get_filename() == "task_result.zip"
    finally:
        ctx.state_store.close()
        srv.stop()


@pytest.mark.unit
async def test_email_alert_outbox_retry_and_env_overrides(tmp_path: Path) -> None:
    # 1) env 文件覆盖推导 smtp_email
    overrides = delivery_env_values_to_overrides({
        "SPIDER_GD_EMAIL_SMTP_HOST": "smtp.qq.com",
        "SPIDER_GD_EMAIL_SMTP_PORT": "465",
        "SPIDER_GD_EMAIL_USERNAME": "a@qq.com",
        "SPIDER_GD_EMAIL_PASSWORD": "code",
        "SPIDER_GD_EMAIL_TO": "b@qq.com",
    })
    assert overrides["deliveryEnabled"] == "true"
    assert overrides["deliveryBackend"] == "smtp_email"
    assert overrides["deliveryEmailSmtpHost"] == "smtp.qq.com"

    # 2) test 类型失败不写 outbox；error 类型失败写 outbox
    outbox = tmp_path / "alert_outbox.jsonl"
    gw = AlertGateway(
        channels=[{
            "type": "smtp_email",
            "smtp_host": "127.0.0.1",
            "smtp_port": 1,
            "smtp_security": "none",
            "username": "a@example.com",
            "password": "p",
            "from_addr": "a@example.com",
            "to_addrs": "b@example.com",
        }],
        outbox_path=outbox,
    )
    res_test = await gw.send_alert(AlertLevel.INFO, "测试失败不进队列", event_type="test")
    assert res_test.sent is False
    assert not outbox.exists()

    res_err = await gw.send_alert(AlertLevel.ERROR, "采集失败进入补发队列", event_type="task_failed")
    assert res_err.sent is False
    assert outbox.exists()
    assert "采集失败进入补发队列" in outbox.read_text(encoding="utf-8")


@pytest.mark.unit
async def test_multi_channel_coexistence_email_wecom_and_dingtalk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker
) -> None:
    """邮箱 + 企业微信 + 钉钉同时开启时，三条通道共存并全部收到推送；且支持按通道单独测试与密钥脱敏。"""
    from fastapi.testclient import TestClient

    from spider_gd.app import assemble
    from spider_gd.gateway.alert import alert_gateway as ag_module
    from spider_gd.gateway.api.server import create_app
    from spider_gd.gateway.control_service import ControlService

    srv = _LocalSmtpCaptureServer(expected_user="bot@example.com", expected_pass="SMTP_PW_1")
    srv.start()
    home = tmp_path / "multi_notify_home"
    dl = home / "downloads"
    dl.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SPIDER_GD_HOME", str(home))
    monkeypatch.setenv("SPIDER_GD_CHANNEL", "beta")

    settings = load_config("configs/mode_d_offline.yaml")
    settings.log.persist_to_file = False
    settings.storage.data_dir = str(dl)
    ctx = assemble(settings)
    try:
        wecom_mock = mocker.patch.object(ag_module, "send_wecom", return_value=True)
        dingtalk_mock = mocker.patch.object(ag_module, "send_dingtalk", return_value=True)
        client = TestClient(create_app(ControlService(ctx)))

        put_res = client.put("/api/settings", json={
            "settings": {
                "notifyEmailEnabled": "true",
                "notifyWecomEnabled": "true",
                "notifyDingtalkEnabled": "true",
                "deliveryEnabled": "true",
                "deliveryBackend": "smtp_email",
                "deliveryEmailSmtpHost": "127.0.0.1",
                "deliveryEmailSmtpPort": str(srv.port),
                "deliveryEmailSmtpSecurity": "none",
                "deliveryEmailUsername": "bot@example.com",
                "deliveryEmailPassword": "SMTP_PW_1",
                "deliveryEmailTo": "ops@example.com",
                "deliveryEmailRecipientsJson": '[{"email":"ops@example.com","note":"值班张工"}]',
                "deliveryWecomWebhook": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=k1",
                "deliveryDingtalkWebhook": "https://oapi.dingtalk.com/robot/send?access_token=t1",
                "deliveryDingtalkSecret": "SEC_DING_SECRET_99",
            }
        })
        assert put_res.status_code == 200
        assert put_res.json()["settings"]["deliveryDingtalkSecret"] == "******"
        assert client.get("/api/settings").json()["settings"]["deliveryDingtalkSecret"] == "******"

        # 1) 正式告警广播：邮箱 + 企微 + 钉钉三头全部同时推送
        res = await ctx.alert.send_alert(AlertLevel.ERROR, "多通道共存告警测试", event_type="task_failed")
        assert res.sent is True
        assert len(srv.messages) == 1
        wecom_mock.assert_awaited_once()
        dingtalk_mock.assert_awaited_once()
        assert dingtalk_mock.await_args.kwargs["secret"] == "SEC_DING_SECRET_99"

        # 2) 单通道测试只发指定通道（钉钉）
        wecom_mock.reset_mock()
        dingtalk_mock.reset_mock()
        test_dd = client.post("/api/alert/test", json={"channel": "dingtalk_webhook"})
        assert test_dd.status_code == 200 and test_dd.json()["sent"] is True
        dingtalk_mock.assert_awaited_once()
        wecom_mock.assert_not_called()
        assert len(srv.messages) == 1
    finally:
        ctx.state_store.close()
        srv.stop()
