"""全栈端到端集成测试：仅使用唯一统一模拟站 spider/mock_site 覆盖全部软件业务与异常场景。

覆盖清单（零物理硬件依赖）：
1. 6 虚拟场站隔离（A/B 私有数据互不串站）、切站旧会话立即 401、拔出 UKey 立即 409、专网断开 403；
2. 验证码 500、查询 500、一次性网关 400 故障注入与自动恢复；
3. 真机 Chrome 登录模拟站 → 导出「空表头 Excel」和「HTML 伪装损坏 PDF」→ 数据总览体检判为 empty（0%）→
   再测「多 Sheet 残缺 Excel」判为 partial → 故障恢复后自动补缺覆盖 → 体检变为 100% 完整到位 → 二次运行 0 缺口跳过；
4. 同进程内置上传接收端（POST /guangdong/data/upload + verify_remote_url）逐字节 SHA256 核对。
"""

from __future__ import annotations

import json
import socket
import sys
import threading
import time
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
import yaml
from openpyxl import load_workbook

_REPO_ROOT = Path(__file__).resolve().parents[2]
_MOCK_DIR = _REPO_ROOT / "mock_site"
_TOOLS_DIR = _REPO_ROOT / "tools"


def _free_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


async def _launch_headless_browser(playwright):
    """优先 Playwright Chromium，缺失时自动回退系统 Chrome（无外网依赖）。"""
    try:
        return await playwright.chromium.launch(headless=True)
    except Exception:
        return await playwright.chromium.launch(channel="chrome", headless=True)


@pytest.fixture(scope="module")
def unified_mock_server() -> str:
    import uvicorn

    if str(_MOCK_DIR) not in sys.path:
        sys.path.insert(0, str(_MOCK_DIR))
    import main as mock_main

    port = _free_port()
    config = uvicorn.Config(mock_main.app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    if not server.started:
        raise RuntimeError("统一 mock_site 启动超时")

    base = f"http://127.0.0.1:{port}"
    try:
        yield base
    finally:
        server.should_exit = True
        thread.join(timeout=5)


@pytest.mark.integration
def test_unified_mocksite_station_isolation_and_fault_injection(unified_mock_server: str) -> None:
    """校验多场站隔离、拔 UKey / 切站失效、专网断开、验证码 500、查询 500、一次性网关 400 恢复。"""
    base = unified_mock_server
    yesterday = (date.today() - timedelta(days=1)).isoformat()

    with httpx.Client(base_url=base, timeout=10.0) as client:
        assert client.post("/mock/api/reset").status_code == 200
        assert client.get("/mock/console").status_code == 200

        # 1) 专网断开 -> 403
        client.post("/mock/api/config", json={"network_online": False})
        assert client.get("/mock/api/captcha").status_code == 403
        client.post("/mock/api/config", json={"network_online": True})

        # 2) 拔出 UKey -> 409
        client.post("/mock/api/config", json={"station": ""})
        assert client.get("/mock/api/captcha").status_code == 409
        client.post("/mock/api/config", json={"station": "A"})

        # 3) 验证码 500 -> 恢复后正常登录 A 站
        client.post("/mock/api/config", json={"captcha_500": True})
        assert client.get("/mock/api/captcha").status_code == 500
        client.post("/mock/api/config", json={"captcha_500": False})

        cap = client.get("/mock/api/captcha?fixture=workflow").json()
        assert client.post("/mock/api/login", json={"pin": "DEMO", "code": "4826", "challengeId": cap["id"]}).status_code == 200

        # 4) 一次性网关 400 -> 第二次查询自动恢复 200
        client.post("/mock/api/config", json={"gateway_400_once": True})
        assert client.post("/mock/api/query", json={"scope": "private", "date": yesterday}).status_code == 400
        q_a = client.post("/mock/api/query", json={"scope": "private", "date": yesterday})
        assert q_a.status_code == 200
        assert q_a.json()["owner"] == "A"

        # 5) 查询 500 故障开关
        client.post("/mock/api/config", json={"query_500": True})
        assert client.post("/mock/api/query", json={"scope": "private", "date": yesterday}).status_code == 500
        client.post("/mock/api/config", json={"query_500": False})

        # 6) 切换到 B 站：旧会话立刻 401 失效，重新登录后私有数据归属 B
        client.post("/mock/api/config", json={"station": "B"})
        assert client.post("/mock/api/query", json={"scope": "private", "date": yesterday}).status_code == 401
        cap_b = client.get("/mock/api/captcha?fixture=workflow").json()
        assert client.post("/mock/api/login", json={"pin": "DEMO", "code": "4826", "challengeId": cap_b["id"]}).status_code == 200
        q_b = client.post("/mock/api/query", json={"scope": "private", "date": yesterday})
        assert q_b.status_code == 200
        assert q_b.json()["owner"] == "B"
        assert q_b.json()["rows"][0]["amount"] != q_a.json()["rows"][0]["amount"]

        client.post("/mock/api/reset")


@pytest.mark.integration
async def test_unified_mocksite_chrome_gapfill_excel_pdf_and_upload_loop(
    unified_mock_server: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真机 Chrome 跑通：空表/残缺 Excel + 损坏 PDF 拦截 → 自动补缺覆盖 → 100% 跳过 → 本地上传核对。"""
    pytest.importorskip("playwright")
    from playwright.async_api import async_playwright

    if str(_TOOLS_DIR) not in sys.path:
        sys.path.insert(0, str(_TOOLS_DIR))
    from workflow_runner import WorkflowRunner

    from spider_gd.app import assemble, ensure_dual_nic_ready
    from spider_gd.config.settings import load_config
    from spider_gd.core.builtin_tasks import (
        BUILTIN_PUBLIC_ID,
        ensure_builtin_tasks,
        prepare_gap_fill_task_config,
    )
    from spider_gd.gateway.workshop_uploader import upload_file_to_cloud
    from spider_gd.infrastructure.hardware_provider import resolve_hardware_provider

    base = unified_mock_server
    home = tmp_path / "beta_home"
    dl = home / "downloads"
    dl.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SPIDER_GD_HOME", str(home))
    monkeypatch.setenv("SPIDER_GD_CHANNEL", "beta")
    monkeypatch.delenv("SPIDER_HARDWARE_MODE", raising=False)

    settings = load_config("configs/mode_d_offline.yaml")
    settings.log.persist_to_file = False
    settings.storage.data_dir = str(dl)
    ctx = assemble(settings)

    try:
        ctx.state_store.save_settings({
            "downloadDir": str(dl),
            "siteUrl": f"{base}/portal/#/home",
            "hardwareMode": "auto",
            "wifiAutoConnectEnabled": "true",
            "wifiSsid": "CGN-Real-Not-Needed",
        })
        assert resolve_hardware_provider(ctx).is_virtual is True
        assert ensure_dual_nic_ready(ctx)[0] is True

        wf_dir = _MOCK_DIR / "workflows"
        login_text = (wf_dir / "login.yml").read_text(encoding="utf-8").replace("http://127.0.0.1:8000", base)
        pub_text = (wf_dir / "public.yml").read_text(encoding="utf-8").replace("http://127.0.0.1:8000", base)
        pdf_text = (wf_dir / "notice_pdf.yml").read_text(encoding="utf-8").replace("http://127.0.0.1:8000", base)

        ctx.state_store.save_workflow_config({"id": "wf_login", "name": "演练登录", "type": "login", "yaml_text": login_text})
        ctx.state_store.save_workflow_config({"id": "wf_pub_excel", "name": "演练公有数据", "type": "indicator", "yaml_text": pub_text})
        ctx.state_store.save_workflow_config({"id": "wf_pub_pdf", "name": "演练运行日报PDF", "type": "indicator", "yaml_text": pdf_text})

        ensure_builtin_tasks(ctx.state_store)
        pub_task = ctx.state_store.get_task_config(BUILTIN_PUBLIC_ID)
        assert pub_task is not None
        pub_task["retention_days"] = 2
        ctx.state_store.save_task_config(pub_task)

        yesterday = (date.today() - timedelta(days=1)).isoformat()

        async def _crawl_once(cfg_text: str, out_dir: Path, browser, context, page) -> None:
            cfg = yaml.safe_load(cfg_text)
            for step in cfg.get("steps") or []:
                if isinstance(step.get("value"), str):
                    step["value"] = step["value"].replace("{date}", yesterday)
                if isinstance(step.get("save_as"), str):
                    step["save_as"] = step["save_as"].replace("{date}", yesterday)
            runner = WorkflowRunner(cfg, download_dir=str(out_dir), headless=True)
            events: list[dict] = []
            await runner.run(events.append, browser=browser, context=context, pages=[page])
            assert not runner.failed, runner.failure_reason

        async with async_playwright() as p:
            try:
                browser = await _launch_headless_browser(p)
            except Exception as exc:
                pytest.skip(f"浏览器不可用: {exc}")
            context = await browser.new_context(accept_downloads=True, viewport={"width": 1280, "height": 800})
            page = await context.new_page()
            try:
                with httpx.Client(base_url=base, timeout=10.0) as api_client:
                    api_client.post("/mock/api/reset")
                    # 阶段 1：注入空表头 Excel + 损坏 PDF（HTML 伪装）
                    api_client.post("/mock/api/config", json={"empty_excel": True, "corrupt_pdf": True})

                    await _crawl_once(login_text, dl, browser, context, page)
                    await _crawl_once(pub_text, dl, browser, context, page)
                    await _crawl_once(pdf_text, dl, browser, context, page)

                    _, plan_bad = prepare_gap_fill_task_config(
                        ctx.state_store, ctx.state_store.get_task_config(BUILTIN_PUBLIC_ID), default_download_dir=str(dl)
                    )
                    assert plan_bad["total_cells"] == 2
                    assert plan_bad["ok_cells"] == 0
                    assert plan_bad["incomplete_cells"] == 2
                    assert plan_bad["fill_rate_pct"] == 0.0

                    # 阶段 2：注入残缺 Excel（多 Sheet 空表头 + 电价列全 0）-> 依然识别为异常缺口
                    api_client.post("/mock/api/config", json={"empty_excel": False, "partial_excel": True})
                    await _crawl_once(pub_text, dl, browser, context, page)
                    _, plan_partial = prepare_gap_fill_task_config(
                        ctx.state_store, ctx.state_store.get_task_config(BUILTIN_PUBLIC_ID), default_download_dir=str(dl)
                    )
                    assert plan_partial["ok_cells"] == 0
                    assert plan_partial["total_gaps"] == 2

                    # 阶段 3：故障恢复 → 自动补缺覆写 → 完整度 100%，二次运行 0 缺口直接跳过
                    api_client.post("/mock/api/config", json={"empty_excel": False, "partial_excel": False, "corrupt_pdf": False})
                    await _crawl_once(pub_text, dl, browser, context, page)
                    await _crawl_once(pdf_text, dl, browser, context, page)

                    prepared_done, plan_done = prepare_gap_fill_task_config(
                        ctx.state_store, ctx.state_store.get_task_config(BUILTIN_PUBLIC_ID), default_download_dir=str(dl)
                    )
                    assert plan_done["total_gaps"] == 0
                    assert plan_done["fill_rate_pct"] == 100.0
                    assert prepared_done["indicators"] == []

                    # 阶段 4：校验真实下载产物内容，并用内置上传端做 SHA256 远端回读比对
                    xlsx_file = dl / f"演练公有数据_{yesterday}.xlsx"
                    pdf_file = dl / f"演练运行日报PDF_{yesterday}.pdf"
                    assert xlsx_file.exists() and pdf_file.exists()
                    wb = load_workbook(xlsx_file, read_only=True)
                    try:
                        rows = list(wb.active.values)[1:]
                        assert len(rows) == 6
                    finally:
                        wb.close()
                    assert pdf_file.read_bytes().startswith(b"%PDF-1.4")

                    for artifact in (xlsx_file, pdf_file):
                        up = await upload_file_to_cloud(
                            base,
                            "",
                            artifact,
                            relative_path="/demo/public",
                            verify_remote_url=True,
                            retry_attempts=1,
                        )
                        assert up.ok, up.message
                        assert up.remote_url.startswith(f"{base}/mock/uploads/")

                    uploads_resp = api_client.get("/mock/uploads").json()
                    assert uploads_resp["count"] >= 2

                    # 阶段 5：验证真实 API 闭环（总览矩阵 → 打包导出 ZIP → 数据上传 → 0缺口跳过 → 全操作入执行日志）
                    from fastapi.testclient import TestClient
                    from spider_gd.gateway.api.server import create_app
                    from spider_gd.gateway.control_service import ControlService
                    import zipfile

                    app_client = TestClient(create_app(ControlService(ctx)))

                    mat_resp = app_client.get(f"/api/overview/matrix?start={yesterday}&end={yesterday}")
                    assert mat_resp.status_code == 200
                    mat = mat_resp.json()
                    pub_rows = mat["data"]["public"]["rows"]
                    assert len(pub_rows) == 2
                    assert all(r["cells"][yesterday]["status"] == "ok" for r in pub_rows)

                    # 打包导出流式接口：打包刚爬下的 Excel + PDF 并核对真实 ZIP 内容
                    pack_dir = home / "packed_out"
                    pack_dir.mkdir(parents=True, exist_ok=True)
                    pack_items = [
                        {
                            "owner": "公有数据",
                            "indicator": r["name"],
                            "date": yesterday,
                            "file_path": r["cells"][yesterday]["file_path"],
                        }
                        for r in pub_rows
                    ]
                    pack_resp = app_client.post("/api/overview/pack/stream", json={
                        "items": pack_items,
                        "target_path": str(pack_dir),
                        "mode": "zip",
                        "layout": "station_indicator",
                        "filename": "e2e_pack.zip",
                    })
                    assert pack_resp.status_code == 200
                    assert '"ok": true' in pack_resp.text.lower()
                    zip_out = pack_dir / "e2e_pack.zip"
                    assert zip_out.exists()
                    with zipfile.ZipFile(zip_out) as zf:
                        names = zf.namelist()
                        assert len(names) == 2
                        assert any(n.endswith(".xlsx") for n in names)
                        assert any(n.endswith(".pdf") for n in names)

                    # 内置公有任务 0 缺口时点击立即运行 -> 不启浏览器直接回报 100% 跳过并入日志
                    skip_resp = app_client.post("/api/tasks/builtin_public/run/stream", json={})
                    assert skip_resp.status_code == 200
                    assert "无需重复采集" in skip_resp.text

                    # 硬件自检 + 纯软件双网卡校验 + 工作台状态 -> 全部写入执行日志
                    st_resp = app_client.post("/api/hardware/self-test")
                    assert st_resp.status_code == 200
                    assert st_resp.json()["ok"] is True

                    logs_resp = app_client.get("/api/execution-logs?page=1&page_size=50").json()
                    log_types = {item["type"] for item in logs_resp["items"]}
                    assert {"overview_pack", "scheduled_manual", "network_route"}.issubset(log_types)

                    api_client.post("/mock/api/reset")
            finally:
                await context.close()
                await browser.close()
    finally:
        ctx.state_store.close()


@pytest.mark.integration
async def test_multi_pin_element_ui_wake_switch_and_pin_lockout_loop(
    unified_mock_server: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真机 Chrome 完整演练：
    1) 0.2.9 风格 YAML 批量导入 → 自动归入内置公有/私有任务；
    2) 槽3 随身 WiFi 设为休眠 → EXE 扫描搜不到 → HTTP 调用虚拟工作台唤醒 → 收到上线信号 → 切换连网；
    3) 不同证书密码 (111111 vs 333333) 登录区分场站 → Element UI 日期选择器 (pick_date) 选日期导出；
    4) 校验 A 站与 C 站私有 Excel 内容严格隔离；
    5) 错误证书密码触发 U-Key 防锁卡熔断，更新密码后自动解除；
    6) POST /api/network/wifi/switch-test 逐站切网测试闭环。
    """
    pytest.importorskip("playwright")
    from fastapi.testclient import TestClient
    from playwright.async_api import async_playwright

    if str(_TOOLS_DIR) not in sys.path:
        sys.path.insert(0, str(_TOOLS_DIR))
    from workflow_runner import WorkflowRunner

    from spider_gd.app import assemble
    from spider_gd.config.settings import load_config
    from spider_gd.core.builtin_tasks import BUILTIN_PRIVATE_ID, BUILTIN_PUBLIC_ID
    from spider_gd.core.pin_guard import check_pin_tripped, is_pin_error_message, trip_pin_guard
    from spider_gd.gateway.api.server import create_app
    from spider_gd.gateway.control_service import ControlService

    base = unified_mock_server
    home = tmp_path / "beta_home_multi"
    dl = home / "downloads"
    dl.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SPIDER_GD_HOME", str(home))
    monkeypatch.setenv("SPIDER_GD_CHANNEL", "beta")
    monkeypatch.delenv("SPIDER_HARDWARE_MODE", raising=False)

    settings = load_config("configs/mode_d_offline.yaml")
    settings.log.persist_to_file = False
    settings.storage.data_dir = str(dl)
    ctx = assemble(settings)

    try:
        ctx.state_store.save_settings({
            "downloadDir": str(dl),
            "siteUrl": f"{base}/portal/#/home",
            "hardwareMode": "auto",
            "multiStationEnabled": "true",
            "workbenchEnabled": "true",
            "workbenchTransport": "http",
            "workbenchUrl": f"{base}/mock/workbench",
            "stationProfiles": (
                '[{"id":"st_a","name":"阳江明阳风电","orgName":"中广核阳江明阳风电有限公司","wifiSsid":"MiFi-阳江明阳","wifiPassword":"p1","certPassword":"111111"},'
                '{"id":"st_c","name":"韶关浈江","orgName":"中广核韶关浈江新能源有限公司","wifiSsid":"MiFi-韶关浈江","wifiPassword":"p3","certPassword":"333333"}]'
            ),
        })
        app_client = TestClient(create_app(ControlService(ctx)))

        # 1) 模拟老版本 YAML 批量导入，自动同步内置公有/私有任务
        wf_dir = _MOCK_DIR / "workflows"
        login_yml = (wf_dir / "login_multi_station.yml").read_text(encoding="utf-8").replace("http://127.0.0.1:8000", base)
        pub_yml = (wf_dir / "public_element_ui.yml").read_text(encoding="utf-8").replace("http://127.0.0.1:8000", base)
        pri_yml = (wf_dir / "private_element_ui.yml").read_text(encoding="utf-8").replace("http://127.0.0.1:8000", base)

        imp = app_client.post("/api/workflows/import", json={
            "files": [
                {"name": "wf_login_pin", "yaml_text": login_yml},
                {"name": "wf_pub_el", "yaml_text": pub_yml},
                {"name": "wf_pri_el", "yaml_text": pri_yml},
            ]
        })
        assert imp.status_code == 200 and len(imp.json()["imported"]) == 3
        pub_task = ctx.state_store.get_task_config(BUILTIN_PUBLIC_ID)
        pri_task = ctx.state_store.get_task_config(BUILTIN_PRIVATE_ID)
        assert pub_task is not None and "wf_pub_el" in pub_task["indicators"]
        assert pri_task is not None and "wf_pri_el" in pri_task["indicators"]

        # 2) 把槽3 (韶关浈江 / MiFi-韶关浈江) 设为休眠 → 调 WiFi 切换测试 → 验证工作台唤醒并连网成功
        with httpx.Client(base_url=base, timeout=10.0) as api_cli:
            api_cli.post("/mock/api/reset")
            api_cli.post("/mock/api/config", json={"wake_delay_ms": 100})
            api_cli.post("/mock/workbench/api/slot/3/sleep")

            # 休眠状态下扫描 WiFi 不包含 MiFi-韶关浈江
            nets_before = app_client.get("/api/network/wifi/networks").json()["networks"]
            assert "MiFi-韶关浈江" not in {n["ssid"] for n in nets_before}

            # 调逐站切网测试：A 站直接连，C 站扫不到 → 自动调用工作台唤醒槽3 → 上线连网
            sw = app_client.post("/api/network/wifi/switch-test", json={})
            assert sw.status_code == 200
            sw_body = sw.json()
            assert sw_body["ok"] is True
            assert sw_body["passed"] == 2
            st_c_res = next(r for r in sw_body["results"] if r["id"] == "st_c")
            assert st_c_res["woke_by_workbench"] is True

            # 唤醒后扫描可见且工作台状态已变在线
            nets_after = app_client.get("/api/network/wifi/networks").json()["networks"]
            assert "MiFi-韶关浈江" in {n["ssid"] for n in nets_after}

            # 3) 真机 Chrome：用不同证书密码 (111111 vs 333333) 登录 + Element UI pick_date 导出私有/公有 Excel
            yesterday = (date.today() - timedelta(days=1)).isoformat()
            async with async_playwright() as p:
                try:
                    browser = await _launch_headless_browser(p)
                except Exception as exc:
                    pytest.skip(f"浏览器不可用: {exc}")
                try:
                    station_outputs: dict[str, Path] = {}
                    for pin, st_code, st_name in [("111111", "A", "阳江明阳风电"), ("333333", "C", "韶关浈江")]:
                        context = await browser.new_context(accept_downloads=True, viewport={"width": 1280, "height": 800})
                        page = await context.new_page()
                        out_dir = dl / "私有数据" / yesterday[:7] / st_name
                        out_dir.mkdir(parents=True, exist_ok=True)
                        try:
                            # 登录（不同 PIN）
                            l_cfg = yaml.safe_load(login_yml.replace("${CERT_PASSWORD}", pin))
                            l_runner = WorkflowRunner(l_cfg, download_dir=str(out_dir), headless=True)
                            await l_runner.run(lambda _e: None, browser=browser, context=context, pages=[page])
                            assert not l_runner.failed, l_runner.failure_reason

                            # 导出私有数据（真实 Element UI pick_date）
                            p_cfg = yaml.safe_load(pri_yml)
                            for st in p_cfg.get("steps") or []:
                                if isinstance(st.get("value"), str):
                                    st["value"] = st["value"].replace("{date}", yesterday)
                                if isinstance(st.get("save_as"), str):
                                    st["save_as"] = st["save_as"].replace("{date}", yesterday)
                            p_runner = WorkflowRunner(p_cfg, download_dir=str(out_dir), headless=True)
                            await p_runner.run(lambda _e: None, browser=browser, context=context, pages=[page])
                            assert not p_runner.failed, p_runner.failure_reason

                            f_path = out_dir / f"场站私有结算单（ElementUI日历）_{yesterday}.xlsx"
                            assert f_path.exists()
                            station_outputs[st_code] = f_path
                        finally:
                            await context.close()

                    # 4) 验证 A 站与 C 站导出的私有 Excel 内容严格归属各自场站
                    wb_a = load_workbook(station_outputs["A"], read_only=True)
                    wb_c = load_workbook(station_outputs["C"], read_only=True)
                    try:
                        rows_a = list(wb_a.active.values)[1:]
                        rows_c = list(wb_c.active.values)[1:]
                        assert "阳江明阳" in str(rows_a[0])
                        assert "韶关浈江" in str(rows_c[0])
                        assert rows_a[0] != rows_c[0]
                    finally:
                        wb_a.close()
                        wb_c.close()
                finally:
                    await browser.close()

            # 5) 错误 PIN 触发 U-Key 防锁卡熔断，修改密码后自动恢复
            cap = api_cli.get("/mock/api/captcha?fixture=workflow").json()
            bad_login = api_cli.post("/mock/api/login", json={"pin": "999999", "code": "4826", "challengeId": cap["id"]})
            assert bad_login.status_code == 401
            err_detail = bad_login.json()["detail"]
            assert is_pin_error_message(err_detail)
            trip_pin_guard(ctx.state_store, "st_c", "999999", err_detail)
            assert "防锁卡" in check_pin_tripped(ctx.state_store, "st_c", "999999")
            # 更新为正确密码 333333 后自动解除熔断
            assert check_pin_tripped(ctx.state_store, "st_c", "333333") == ""

            api_cli.post("/mock/api/reset")
    finally:
        ctx.state_store.close()


@pytest.mark.integration
async def test_official_portal_home_tabs_easycaptcha_and_workbench_flow(
    unified_mock_server: str,
    tmp_path: Path,
) -> None:
    """真机 Chrome + 真 ddddocr 跑通官方完整链路：
    门户首页(/mock/portal/home) → 点右上角「登 录」→ 切换「证书登录」Tab →
    填场站 PIN (222222) → ddddocr 自动识别 130x48 EasyCaptcha 验证码 →
    勾选协议 → 立即登录 → 进入工作台导航页(/mock/portal/workbench) →
    点击「结算管理」进入场站私有页导出阳西光伏隔离数据。
    """
    pytest.importorskip("playwright")
    from playwright.async_api import async_playwright

    if str(_TOOLS_DIR) not in sys.path:
        sys.path.insert(0, str(_TOOLS_DIR))
    from workflow_runner import WorkflowRunner

    base = unified_mock_server
    with httpx.Client(base_url=base, timeout=10.0) as api_cli:
        api_cli.post("/mock/api/reset")
        # 校验根路径和旧入口均统一跳到新版客户 YML 门户、EasyCaptcha 尺寸为 130x48
        r_root = api_cli.get("/", follow_redirects=False)
        assert r_root.status_code == 302 and r_root.headers["location"] == "/portal/#/home"
        r_wb = api_cli.get("/mock/portal/workbench", follow_redirects=False)
        assert r_wb.status_code == 302 and r_wb.headers["location"] == "/portal/#/powerEnterprise"

        cap = api_cli.get("/mock/api/captcha").json()
        assert cap["image"].startswith("data:image/png;base64,")
        import base64
        import io
        from PIL import Image
        raw_png = base64.b64decode(cap["image"].split(",", 1)[1])
        assert Image.open(io.BytesIO(raw_png)).size == (130, 48)

        official_yml = (
            (_MOCK_DIR / "workflows" / "login_official_flow.yml")
            .read_text(encoding="utf-8")
            .replace("http://127.0.0.1:8000", base)
            .replace("${CERT_PASSWORD}", "222222")
        )
        out_dir = tmp_path / "official_flow_dl"
        out_dir.mkdir(parents=True, exist_ok=True)

        async with async_playwright() as pw:
            browser = await _launch_headless_browser(pw)
            context = await browser.new_context(accept_downloads=True, viewport={"width": 1280, "height": 800})
            page = await context.new_page()
            try:
                cfg = yaml.safe_load(official_yml)
                runner = WorkflowRunner(cfg, download_dir=str(out_dir), headless=True)
                await runner.run(lambda _e: None, browser=browser, context=context, pages=[page])
                assert not runner.failed, runner.failure_reason
                assert "/portal/#/powerEnterprise" in page.url
                body_text = await page.inner_text("body")
                assert "阳西光伏" in body_text
                assert "现货交易" in body_text
                assert "结算管理" in body_text
                assert "中长期交易" in body_text
                assert "信息披露" in body_text

                # 从工作台点击「结算管理」卡片打开结算子系统并验证归属 B 站（阳西光伏）
                async with context.expect_page() as new_page_info:
                    await page.locator("a.portal-card:has-text('结算管理')").click()
                settle_page = await new_page_info.value
                await settle_page.wait_for_load_state("domcontentloaded")
                assert "/pfjs/stc/check" in settle_page.url
                assert "阳西光伏" in await settle_page.inner_text("body")
                token = await page.evaluate("() => localStorage.getItem('pfxh-token')")
                assert token and token.startswith("mock-pfxh-token-B-")
            finally:
                await context.close()
                await browser.close()

        api_cli.post("/mock/api/reset")
