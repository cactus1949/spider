"""端到端回归：验证全部 15 个真实生产工作流（原样 https://pm.gd.csg.cn YAML）在更新后的 mock_site 上全部跑通。

覆盖：
1. 登陆流程测试（证书登录 + 真实 PNG 验证码刷新/识别 + pfxh-token）
2. 运行日报（门户首页 hover 资讯公告 → 市场运行报告 → #noticeTitle 查询 → 详情 PDF 下载 → 返回）
3. 交易日历-周明细（中长期交易新标签 → 切周视图 → extract_calendar_month_weeks → CSV）
4. 公有 7 项（实时/日前节点电价、现货完整采集 5 导出、现货分日出清量价、统一结算价、日清算概览、月结算概览）
5. 场站私有 5 项（日前交易结果、实际运行结果、信息披露实际、日清结果+结算单、月结算单 month_only）
6. 所有导出产物通过 openpyxl / PDF 头 / CSV 结构校验，且验证 _target_origin 透明改写无需改动任何 YAML。
"""

from __future__ import annotations

import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
import yaml
from openpyxl import load_workbook
from workflow_runner import WorkflowRunner

_REPO_ROOT = Path(__file__).resolve().parents[2]
_MOCK_DIR = _REPO_ROOT / "mock_site"


def _free_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


async def _launch_headless(playwright):
    try:
        return await playwright.chromium.launch(headless=True)
    except Exception:
        return await playwright.chromium.launch(channel="chrome", headless=True)


@pytest.fixture(scope="module")
def full_mock_server() -> str:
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
        raise RuntimeError("mock_site 启动超时")

    yield f"http://127.0.0.1:{port}"

    server.should_exit = True
    thread.join(timeout=5)


def _speed_up_waits(obj: Any) -> Any:
    if isinstance(obj, list):
        return [_speed_up_waits(x) for x in obj]
    if isinstance(obj, dict):
        out = {k: _speed_up_waits(v) for k, v in obj.items()}
        if out.get("action") == "wait" and "ms" in out:
            out["ms"] = min(int(out["ms"]), 150)
        if "timeout" in out:
            out["timeout"] = min(int(out["timeout"]), 10000)
        if out.get("action") == "captcha":
            out["retry"] = 2
            out["refresh_before"] = 1
            out["refresh_interval_ms"] = 850
        return out
    return obj


PROD_WORKFLOW_YAMLS: list[tuple[str, int, str, str]] = [
    (
        "登陆流程测试",
        0,
        "none",
        """
name: 登陆流程测试
type: login
needs_login: false
start_from: main
require_storage_keys:
- pfxh-token
steps:
- action: login
  url: https://pm.gd.csg.cn/portal/#/home
- action: click
  selector: button:has-text('登 录')
- action: wait
  ms: 2000
- action: click
  selector: text=证书登录
- action: wait
  ms: 1000
- action: fill
  selector: input[placeholder*='证书密码'], input[placeholder*='PIN'], input[type='password']
  value: "111111"
- action: captcha
  captcha_img: img[src^='data:image']
  captcha_input: '#validateOnly_verifyCode'
  retry: 3
  refresh_before: 2
  refresh_interval_ms: 1200
- action: click
  selector: button:has-text('立即登录')
- action: wait
  ms: 5000
""",
    ),
    (
        "运行日报",
        2,
        "pdf",
        """
name: 运行日报
type: indicator
category: 资讯公告
needs_login: true
start_from: dashboard
steps:
  - action: navigate
    url: https://pm.gd.csg.cn/portal/#/home
    expect: same_tab
  - action: wait
    ms: 1500
  - action: hover
    selector: ".ant-menu-submenu-title:has-text('资讯公告')"
    timeout: 5000
  - action: wait
    ms: 1200
  - action: click
    selector: ".ant-menu-item:has-text('市场运行报告')"
    timeout: 10000
  - action: wait
    ms: 1500
  - action: repeat
    start: -1
    end: 0
    steps:
      - action: wait
        selector: "#noticeTitle"
        timeout: 15000
      - action: fill
        selector: "#noticeTitle"
        value: "{target}"
      - action: click
        selector: "button:has-text('查 询')"
        timeout: 10000
      - action: wait
        selector: "tr.ant-table-row"
        timeout: 30000
      - action: click
        selector: "tr.ant-table-row:first-child td.ant-table-cell:first-child > span:first-child"
        timeout: 15000
      - action: wait
        selector: ".attachments button"
        timeout: 15000
      - action: export
        selector: ".attachments button"
        name: 日报附件
        timeout: 60000
      - action: wait
        ms: 5000
      - action: click
        selector: ".btns button:has-text('返 回')"
        timeout: 15000
""",
    ),
    (
        "交易日历-周明细",
        1,
        "csv",
        """
name: 交易日历-周明细
type: indicator
date_kind: month
needs_login: false
start_from: dashboard
date_window:
  start: 0
  end: 0
steps:
  - action: navigate
    url: https://pm.gd.csg.cn/portal/#/powerEnterprise
  - action: click
    selector: text="中长期交易"
    expect: new_tab
    timeout: 20000
  - action: wait
    selector: .calendar-box
    timeout: 25000
  - action: wait
    ms: 2500
  - action: click
    selector: .calendar-box .el-radio-button:has-text("周")
    timeout: 10000
  - action: wait
    selector: .calendar-box:has(.fc-dayGridWeek-view)
    timeout: 15000
  - action: wait
    ms: 2000
  - action: extract_calendar_month_weeks
    selector: .calendar-box:has(.fc-dayGridWeek-view)
    save_as: 交易日历明细{month_iso}.csv
    include_other: true
    include_empty_days: false
    merge: true
""",
    ),
    (
        "实时节点电价查询导出",
        1,
        "xlsx",
        """
name: 实时节点电价查询导出
type: indicator
needs_login: false
start_from: main
steps:
  - action: navigate
    url: https://pm.gd.csg.cn/portal/#/powerEnterprise
  - action: click
    selector: text=现货交易
    expect: new_tab
  - action: wait
    selector: .style-box-head
    timeout: 15000
  - action: click
    selector: .el-submenu__title:has-text('组织中心')
  - action: click
    selector: .el-menu-item:has-text('实时节点电价查询')
  - action: wait
    selector: .style-box-head .title:has-text('实时节点电价查询')
    timeout: 15000
  - action: pick_date
    selector: .dateBox .el-input__inner
    value: -1d
  - action: export
    selector: .style-box-head:has(.title:has-text('实时节点电价查询')) .exportBtnColor
    name: 实时节点电价查询
    timeout: 30000
""",
    ),
    (
        "日前节点电价查询导出",
        1,
        "xlsx",
        """
name: 日前节点电价查询导出
type: indicator
needs_login: false
start_from: main
steps:
  - action: navigate
    url: https://pm.gd.csg.cn/portal/#/powerEnterprise
  - action: click
    selector: text=现货交易
    expect: new_tab
  - action: wait
    selector: .style-box-head
    timeout: 15000
  - action: click
    selector: .el-submenu__title:has-text('组织中心')
  - action: click
    selector: .el-menu-item:has-text('日前节点电价查询')
  - action: wait
    selector: .style-box-head .title:has-text('日前节点电价查询')
    timeout: 15000
  - action: pick_date
    selector: .dateBox .el-input__inner
    value: -1d
  - action: export
    selector: .style-box-head:has(.title:has-text('日前节点电价查询')) .exportBtnColor
    name: 日前节点电价查询
    timeout: 30000
""",
    ),
    (
        "现货交易-完整采集(含披露中心)",
        5,
        "xlsx",
        """
name: 现货交易-完整采集(含披露中心)
type: indicator
needs_login: false
start_from: main
steps:
  - action: navigate
    url: https://pm.gd.csg.cn/portal/#/powerEnterprise
  - action: click
    selector: text=现货交易
    expect: new_tab
  - action: wait
    selector: .style-box-head
    timeout: 15000
  - action: pick_date
    selector: .dateBox .el-input__inner
    value: today
  - action: export
    selector: .style-box-head:has(.title:has-text('负荷信息')) .exportBtnColor
    name: 市场用电信息
  - action: click
    selector: .style-box-head:has(.title:has-text('现货分时分类型出清电量')) .btnStyle:has-text('日前')
  - action: export
    selector: .style-box-head:has(.title:has-text('现货分时分类型出清电量')) .exportBtnColor
    name: 日前/现货分时分类型出清电量
  - action: click
    selector: .style-box-head:has(.title:has-text('现货分时分类型出清电量')) .btnStyle:has-text('实时')
  - action: export
    selector: .style-box-head:has(.title:has-text('现货分时分类型出清电量')) .exportBtnColor
    name: 实时/现货分时分类型出清电量
  - action: click
    selector: .el-submenu__title:has-text('披露中心')
  - action: click
    selector: .el-menu-item:has-text('信息披露查询')
  - action: wait
    selector: .elx-table--body
    timeout: 15000
  - action: click
    selector: .headBtn:has-text('预测')
  - action: pick_date
    selector: .dateBox .el-input__inner
    value: today
  - action: export
    selector: .head-item:has-text('全部导出')
    name: 信息披露查询预测信息
  - action: click
    selector: .headBtn:has-text('实际')
  - action: pick_date
    selector: .dateBox .el-input__inner
    value: today
  - action: export
    selector: .head-item:has-text('全部导出')
    name: 信息披露查询实际信息
""",
    ),
    (
        "现货交易-现货分日出清量价导出",
        1,
        "xlsx",
        """
name: 现货交易-现货分日出清量价导出
type: indicator
needs_login: false
start_from: dashboard
steps:
- action: navigate
  url: https://pm.gd.csg.cn/portal/#/powerEnterprise
  skip_if_loaded: true
- action: click
  selector: text=现货交易
  timeout: 15000
  expect: new_tab
- action: wait
  selector: .el-menu
  timeout: 20000
- action: click
  selector: .el-menu-item:has-text("首页")
  timeout: 15000
- action: click
  selector: span:text-is("现货分日出清量价")
  timeout: 15000
- action: click
  selector: span:text-is("按日")
  timeout: 15000
- action: wait
  selector: .dateBox .el-input__inner
  timeout: 20000
- action: pick_date
  selector: .dateBox .el-input__inner
  value: yesterday
  timeout: 15000
- action: export
  selector: '.style-box.leftW:has(.title span:text-is("现货分日出清量价")) .style-box-head .rightBut button.exportBtnColor'
  name: 现货分日出清量价导出
  timeout: 60000
""",
    ),
    (
        "现货交易-统一结算价发电侧导出",
        1,
        "xlsx",
        """
date_kind: day
date_window:
  start: -1
  end: -1
name: 现货交易-统一结算价发电侧导出
type: indicator
needs_login: false
start_from: dashboard
steps:
- action: navigate
  url: https://pm.gd.csg.cn/portal/#/powerEnterprise
  skip_if_loaded: true
- action: click
  selector: text=现货交易
  timeout: 15000
  expect: new_tab
- action: wait
  selector: .el-menu
  timeout: 20000
- action: click
  selector: .el-submenu__title:has-text('组织中心')
  timeout: 15000
- action: click
  selector: .el-menu-item:has-text('统一结算价(发电侧)')
  timeout: 15000
- action: wait
  selector: .dateBox .el-input__inner
  timeout: 20000
- action: repeat
  start: -1
  end: -1
  steps:
  - action: pick_date
    selector: .dateBox .el-input__inner
    value: '{target}'
    timeout: 15000
  - action: export
    selector: button.exportBtnColor
    name: 统一结算价发电侧导出
    timeout: 60000
""",
    ),
    (
        "结算管理-日清算概览导出",
        1,
        "xlsx",
        """
name: 结算管理-日清算概览导出
type: indicator
needs_login: false
start_from: main
steps:
  - action: navigate
    url: https://pm.gd.csg.cn/portal/#/powerEnterprise
  - action: click
    selector: text=结算管理
    expect: new_tab
  - action: wait
    selector: .el-menu
    timeout: 15000
  - action: click
    selector: .el-submenu__title:has-text('账单中心')
  - action: click
    selector: .el-submenu__title:has-text('日清算概览')
  - action: click
    selector: .el-menu-item:has-text('日清算概览')
  - action: wait
    selector: button:has-text('导出')
    timeout: 15000
  - action: pick_date
    selector: .el-date-editor input
    value: yesterday
  - action: click
    selector: button:has-text('查询')
  - action: export
    selector: button:has-text('导出')
    name: 日清算概览
    timeout: 60000
""",
    ),
    (
        "结算管理-月结算概览导出",
        1,
        "xlsx",
        """
date_kind: month
date_window:
  start: -1
  end: -1
name: 结算管理-月结算概览导出
type: indicator
needs_login: false
start_from: main
steps:
- action: navigate
  url: https://pm.gd.csg.cn/portal/#/powerEnterprise
- action: click
  selector: text=结算管理
  expect: new_tab
- action: wait
  selector: .el-menu
  timeout: 15000
- action: click
  selector: .el-submenu__title:has-text('账单中心')
- action: click
  selector: .el-submenu__title:has-text('月结算概览')
- action: click
  selector: .el-menu-item:has-text('月结算概览')
- action: wait
  selector: button:has-text('导出')
  timeout: 15000
- action: pick_date
  selector: .el-date-editor input
  value: previous_month_start
- action: click
  selector: button:has-text('查询')
- action: export
  selector: button:has-text('导出')
  name: 月结算概览
  timeout: 60000
""",
    ),
    (
        "场站-日前交易结果发电侧导出",
        2,
        "xlsx",
        """
date_kind: day
date_window:
  start: -2
  end: -1
name: 场站-日前交易结果发电侧导出
type: indicator
needs_login: false
start_from: dashboard
steps:
- action: navigate
  url: https://pm.gd.csg.cn/portal/#/powerEnterprise
  skip_if_loaded: true
- action: click
  selector: text=现货交易
  timeout: 15000
  expect: new_tab
- action: wait
  selector: .el-menu
  timeout: 20000
- action: click
  selector: .el-submenu__title:has-text('组织中心')
  timeout: 15000
- action: click
  selector: .el-menu-item:has-text('日前交易结果(发电侧)')
  timeout: 15000
- action: wait
  selector: .dateBox .el-input__inner
  timeout: 20000
- action: repeat
  start: -2
  end: -1
  steps:
  - action: pick_date
    selector: .dateBox .el-input__inner
    value: '{target}'
    timeout: 15000
  - action: export
    selector: button.exportBtnColor
    name: 日前交易结果发电侧导出
    timeout: 60000
""",
    ),
    (
        "场站-实际运行结果发电侧导出",
        2,
        "xlsx",
        """
date_kind: day
date_window:
  start: -2
  end: -1
name: 场站-实际运行结果发电侧导出
type: indicator
needs_login: false
start_from: dashboard
steps:
- action: navigate
  url: https://pm.gd.csg.cn/portal/#/powerEnterprise
  skip_if_loaded: true
- action: click
  selector: text=现货交易
  timeout: 15000
  expect: new_tab
- action: wait
  selector: .el-menu
  timeout: 20000
- action: click
  selector: .el-submenu__title:has-text('组织中心')
  timeout: 15000
- action: click
  selector: .el-menu-item:has-text('实际运行结果(发电侧)')
  timeout: 15000
- action: wait
  selector: .dateBox .el-input__inner
  timeout: 20000
- action: repeat
  start: -2
  end: -1
  steps:
  - action: pick_date
    selector: .dateBox .el-input__inner
    value: '{target}'
    timeout: 15000
  - action: export
    selector: button.exportBtnColor
    name: 实际运行结果发电侧导出
    timeout: 60000
""",
    ),
    (
        "场站-信息披露实际数据导出",
        2,
        "xlsx",
        """
date_kind: day
date_window:
  start: -2
  end: -1
name: 场站-信息披露实际数据导出
type: indicator
needs_login: false
start_from: dashboard
steps:
- action: navigate
  url: https://pm.gd.csg.cn/portal/#/powerEnterprise
  skip_if_loaded: true
- action: click
  selector: text=现货交易
  timeout: 15000
  expect: new_tab
- action: wait
  selector: .el-menu
  timeout: 20000
- action: click
  selector: .el-submenu__title:has-text('披露中心')
  timeout: 15000
- action: click
  selector: .el-menu-item:has-text('信息披露查询')
  timeout: 15000
- action: wait
  selector: .headBtnBox
  timeout: 20000
- action: click
  selector: .headBtnBox .headBtn:text-is("实际")
  timeout: 15000
- action: repeat
  start: -2
  end: -1
  steps:
  - action: pick_date
    selector: .dateBox .el-input__inner
    value: '{target}'
    timeout: 15000
  - action: export
    selector: .head-item:has-text("全部导出")
    name: 信息披露实际数据导出
    timeout: 60000
""",
    ),
    (
        "结算管理-日清结果查询及结算单导出",
        2,
        "xlsx",
        """
name: 结算管理-日清结果查询及结算单导出
type: indicator
needs_login: false
start_from: dashboard
steps:
- action: navigate
  url: https://pm.gd.csg.cn/portal/#/powerEnterprise
  skip_if_loaded: true
- action: click
  selector: text=结算管理
  timeout: 15000
  expect: new_tab
- action: wait
  selector: .menu-list-warp
  timeout: 20000
- action: click
  selector: .menu-list-warp:has-text("日清算结果查询")
  timeout: 15000
- action: wait
  selector: .el-form-item:has-text("开始日期") input
  timeout: 20000
- action: pick_date
  selector: .el-form-item:has-text("开始日期") input
  value: previous_month_start
  timeout: 15000
- action: pick_date
  selector: .el-form-item:has-text("结束日期") input
  value: previous_month_end
  timeout: 15000
- action: click
  selector: button:has-text("查询")
  timeout: 15000
- action: export
  selector: button:text-is("导出")
  name: 日清结果
  timeout: 60000
- action: export
  selector: button:has-text("结算单下载")
  name: 结算单
  timeout: 60000
""",
    ),
    (
        "结算管理-月结算单下载",
        1,
        "xlsx",
        """
name: 结算管理-月结算单下载
type: indicator
needs_login: false
start_from: dashboard
steps:
  - action: navigate
    url: https://pm.gd.csg.cn/portal/#/powerEnterprise
    skip_if_loaded: true
  - action: click
    selector: text=结算管理
    expect: new_tab
    timeout: 15000
  - action: wait
    selector: .el-menu
    timeout: 15000
  - action: click
    selector: .el-submenu__title:has-text('账单中心')
  - action: click
    selector: .el-menu-item:has-text('月结算正式结果查询')
  - action: wait
    selector: .el-date-editor--month input
    timeout: 15000
  - action: pick_date
    selector: .el-date-editor--month input
    value: previous_month_start
    month_only: true
    timeout: 15000
  - action: click
    selector: button:has-text('查询')
  - action: export
    selector: button:has-text('结算单下载')
    name: 月结算单
    timeout: 60000
""",
    ),
]


class _FixedCaptchaSolver:
    def recognize(self, _image_bytes: bytes) -> str:
        return "1234"


@pytest.mark.integration
@pytest.mark.parametrize(("wf_name", "expected_files", "kind", "raw_yaml"), PROD_WORKFLOW_YAMLS)
async def test_all_15_prod_workflows_run_verbatim_against_mock_site(
    wf_name: str,
    expected_files: int,
    kind: str,
    raw_yaml: str,
    full_mock_server: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    pytest.importorskip("playwright")
    from playwright.async_api import async_playwright

    import spider_gd.core.crawler.captcha_solver as captcha_solver

    monkeypatch.setattr(captcha_solver, "CaptchaSolver", _FixedCaptchaSolver)

    cfg = _speed_up_waits(yaml.safe_load(raw_yaml))
    # 核心：不改任何 YAML 中的 https://pm.gd.csg.cn，只传 _target_origin 验证透明改写
    cfg["_target_origin"] = full_mock_server
    download_dir = tmp_path / wf_name
    events: list[dict] = []

    async with async_playwright() as p:
        try:
            browser = await _launch_headless(p)
        except Exception as exc:
            pytest.skip(f"Playwright Chromium 不可用: {exc}")
        context = await browser.new_context(
            viewport={"width": 1440, "height": 900},
            accept_downloads=True,
        )
        page = await context.new_page()
        pages = [page]

        if wf_name not in ("登陆流程测试", "运行日报"):
            await page.goto(f"{full_mock_server}/portal/#/powerEnterprise")
            await page.evaluate("() => { localStorage.setItem('pfxh-token', 'mock-session-tok'); }")

        runner = WorkflowRunner(cfg, download_dir=str(download_dir), headless=True)
        context.on("page", runner._on_new_page)
        try:
            await runner.run(events.append, None, browser=browser, context=context, pages=pages)
            if wf_name == "登陆流程测试":
                tok = await page.evaluate("() => localStorage.getItem('pfxh-token')")
                assert tok and tok.startswith("mock-pfxh-token-"), f"登录未写入 token: {tok!r}"
                assert "powerEnterprise" in page.url
        finally:
            await context.close()
            await browser.close()

    assert runner.failed is False, f"[{wf_name}] 失败: {runner.failure_reason}"

    artifacts = [
        f
        for f in download_dir.rglob("*")
        if f.is_file() and f.name != ".file_versions.json" and "_versions" not in f.parts
    ]
    assert len(artifacts) >= expected_files, f"[{wf_name}] 期望 >= {expected_files} 个产物，实际 {artifacts}"

    for f in artifacts:
        if kind == "xlsx":
            wb = load_workbook(f, read_only=True)
            ws = wb.active
            assert ws.max_row >= 2, f"{f.name} 缺少数据行"
            wb.close()
        elif kind == "pdf":
            raw = f.read_bytes()
            assert raw.startswith(b"%PDF-"), f"{f.name} 不是合法 PDF"
            assert len(raw) > 100
        elif kind == "csv":
            txt = f.read_text(encoding="utf-8-sig")
            lines = [ln for ln in txt.splitlines() if ln.strip()]
            assert len(lines) >= 2, f"{f.name} 缺少数据行"


EXTRA_PUBLIC_YMLS: list[tuple[str, int, str]] = [
    (
        "信息披露-发电企业导出",
        1,
        """
name: 信息披露-发电企业导出
type: indicator
needs_login: false
no_login: true
steps:
- action: navigate
  url: https://pm.gd.csg.cn/portal/#/homeInfoDisclosure/InformationDisclosureService?code=1&nodeName=%E5%8F%91%E7%94%B5%E4%BC%81%E4%B8%9A
  expect: same_tab
- action: wait
  ms: 300
- action: click
  selector: .ant-select:has(#companyNature) .ant-select-selector
- action: click
  selector: .ant-select-item-option[title='国有企业']
- action: click
  selector: button:has-text('查 询')
- action: export
  selector: button:has-text('导出')
  save_as: 信息披露_发电企业_国有企业_{date}.xlsx
""",
    ),
    (
        "中长期交易-月份信息明细",
        1,
        """
name: 中长期交易-月份信息明细
type: indicator
needs_login: false
no_login: true
steps:
- action: navigate
  url: https://pm.gd.csg.cn/portal/#/home/marketOperateOrg/publicInfo/transaction
  expect: same_tab
- action: wait
  selector: .MarketOperateOrgContainer
  timeout: 10000
- action: click
  selector: .tab-title:has-text('中长期交易')
- action: extract_table
  selector: table
  save_as: 中长期交易_月份信息明细_{date}.xlsx
  format: xlsx
""",
    ),
    (
        "交易行情-完整采集",
        2,
        """
name: 交易行情-完整采集
type: indicator
needs_login: false
no_login: true
steps:
- action: navigate
  url: https://pm.gd.csg.cn/portal/#/home/marketOperateOrg/publicInfo/transaction
  expect: same_tab
- action: wait
  selector: .MarketOperateOrgContainer
  timeout: 10000
- action: pick_date
  selector: .curLeftWrap .ant-picker input
  value: yesterday
- action: extract_echarts
  selector: '#geoChart'
  save_as: 现货价格地区分布_{date}.xlsx
  extract_data_only: true
  format: xlsx
- action: pick_date
  selector: .curRightWrap .ant-picker input
  value: today
- action: extract_echarts
  selector: '#lineEchart'
  save_as: 全省发电侧加权价格曲线_{date}.xlsx
  extract_data_only: true
  format: xlsx
""",
    ),
]


@pytest.mark.integration
@pytest.mark.parametrize(("wf_name", "expected_files", "raw_yaml"), EXTRA_PUBLIC_YMLS)
async def test_extra_public_customer_workflows_without_login(
    wf_name: str,
    expected_files: int,
    raw_yaml: str,
    full_mock_server: str,
    tmp_path: Path,
):
    """验证客户备份中公开频道工作流（交易行情 ECharts / 中长期表格 / 发电企业信息披露）无需登录直通。"""
    pytest.importorskip("playwright")
    from playwright.async_api import async_playwright

    cfg = _speed_up_waits(yaml.safe_load(raw_yaml))
    cfg["_target_origin"] = full_mock_server
    download_dir = tmp_path / wf_name
    async with async_playwright() as p:
        try:
            browser = await _launch_headless(p)
        except Exception as exc:
            pytest.skip(f"Playwright Chromium 不可用: {exc}")
        context = await browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
        page = await context.new_page()
        runner = WorkflowRunner(cfg, download_dir=str(download_dir), headless=True)
        context.on("page", runner._on_new_page)
        try:
            await runner.run(lambda _e: None, None, browser=browser, context=context, pages=[page])
        finally:
            await context.close()
            await browser.close()

    assert runner.failed is False, f"[{wf_name}] 失败: {runner.failure_reason}"
    artifacts = [
        f
        for f in download_dir.rglob("*.xlsx")
        if f.is_file() and "_versions" not in f.parts
    ]
    assert len(artifacts) >= expected_files, f"[{wf_name}] 期望 >= {expected_files} 个 xlsx，实际 {artifacts}"
    for f in artifacts:
        wb = load_workbook(f, read_only=True)
        ws = wb.active
        assert ws.max_row >= 2, f"{f.name} 缺少数据行"
        wb.close()


@pytest.mark.integration
async def test_already_logged_in_on_public_home_enters_workbench_without_pause(
    full_mock_server: str,
    tmp_path: Path,
):
    """回归：运行日报结束停在 /portal/#/home（已登录）后，下一个任务执行登录流程应自动切入工作台不暂停。"""
    pytest.importorskip("playwright")
    from playwright.async_api import async_playwright

    login_yaml = PROD_WORKFLOW_YAMLS[0][3]
    cfg = _speed_up_waits(yaml.safe_load(login_yaml))
    cfg["_target_origin"] = full_mock_server
    async with async_playwright() as p:
        try:
            browser = await _launch_headless(p)
        except Exception as exc:
            pytest.skip(f"Playwright Chromium 不可用: {exc}")
        context = await browser.new_context(viewport={"width": 1440, "height": 900})
        page = await context.new_page()
        await page.goto(f"{full_mock_server}/portal/#/home")
        await page.evaluate("() => { localStorage.setItem('pfxh-token', 'mock-session-tok'); localStorage.setItem('pfxh-userInfo', '{\"screenName\":\"阳江明阳风电操作员\"}'); }")
        await page.reload()
        runner = WorkflowRunner(cfg, download_dir=str(tmp_path), headless=True)
        try:
            await runner.run(lambda _e: None, None, browser=browser, context=context, pages=[page])
            assert runner.failed is False, runner.failure_reason
            assert "powerEnterprise" in page.url, f"未自动切回工作台: {page.url}"
        finally:
            await context.close()
            await browser.close()
