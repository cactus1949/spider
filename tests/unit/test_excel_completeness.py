"""Excel 多版式智能完整度体检引擎、可配置规则与防降级重采覆盖单元测试。"""

from __future__ import annotations

import zipfile
from datetime import date
from pathlib import Path

import openpyxl
import pytest

from spider_gd.core.excel_completeness import (
    analyze_xlsx_workbook,
    load_completeness_rules,
    normalize_sheet_name,
    save_completeness_rule,
)
from spider_gd.core.overview_matrix import (
    build_overview_matrix,
    inspect_file_completeness,
)
from spider_gd.core.pipeline.file_versions import save_versioned_file
from spider_gd.infrastructure.storage.database import TaskStateStore


def _make_xlsx(path: Path, sheets: dict[str, list[list[object]]]) -> Path:
    wb = openpyxl.Workbook()
    first = True
    for name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(title=name)
        ws.title = name
        first = False
        for row in rows:
            ws.append(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    wb.close()
    return path


@pytest.mark.unit
def test_normalize_sheet_name_strips_date_suffixes() -> None:
    assert normalize_sheet_name("负荷实际信息(2026-10-23)") == "负荷实际信息"
    assert normalize_sheet_name("实时出清情况-机组详情（2026-06-20）") == "实时出清情况-机组详情"
    assert normalize_sheet_name("实际运行结果(正式)-发电侧-图表数据2026-10-25") == "实际运行结果(正式)-发电侧-图表数据"
    assert normalize_sheet_name("日清算概况_2026-06-16") == "日清算概况"
    assert normalize_sheet_name("现货分时分类型出清电量-日前（全部）") == "现货分时分类型出清电量-日前（全部）"


@pytest.mark.unit
def test_broken_dimension_ref_and_trailing_phantom_empty_col(tmp_path: Path) -> None:
    """回归测试：
    1. Java POI 导出的 <dimension ref="A1:A1"/> 不应截断真实数据行；
    2. 数据行尾部多带空单元格不应编造幽灵列「列N+1」导致误判 partial。
    """
    fp = _make_xlsx(
        tmp_path / "poi_export.xlsx",
        {
            "sheet1": [
                ["时刻", "电量(MWh)", "电价(元/MWh)"],
                ["00:00", 120.5, 385.2, None, ""],
                ["01:00", 118.0, 390.1, None, None],
            ]
        },
    )
    # 模拟 Java POI 写入错误的 <dimension ref="A1:A1"/>
    corrupted_dim = tmp_path / "poi_bad_dim.xlsx"
    with zipfile.ZipFile(fp, "r") as zin, zipfile.ZipFile(corrupted_dim, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "xl/worksheets/sheet1.xml":
                text = data.decode("utf-8")
                import re
                text = re.sub(r'<dimension ref="[^"]*"\s*/>', '<dimension ref="A1:A1"/>', text)
                data = text.encode("utf-8")
            zout.writestr(info, data)

    res = analyze_xlsx_workbook(corrupted_dim, include_details=True)
    assert res["status"] == "ok"
    assert res["sheets_detail"][0]["data_rows"] == 2
    assert [m["key"] for m in res["sheets_detail"][0]["metrics"]] == ["电量(MWh)", "电价(元/MWh)"]


@pytest.mark.unit
def test_time_matrix_rows_catches_missing_row_and_aggregates_multi_unit(tmp_path: Path) -> None:
    # 1. 类似「市场用电信息」：日前行有数、实时行全空 -> 必须检出 partial
    hours = [f"{h:02d}:00" for h in range(8)]
    f_missing_rt = _make_xlsx(
        tmp_path / "market_partial.xlsx",
        {
            "首页统一结算价数据信息(2026-06-16)": [
                ["类型", *hours],
                ["日前统一结算价", 410.2, 405.1, 398.0, 395.5, 402.0, 415.0, 420.0, 430.0],
                ["实时统一结算价", None, "", 0, 0, None, "", 0, 0],
            ]
        },
    )
    res_part = analyze_xlsx_workbook(f_missing_rt, include_details=True)
    assert res_part["status"] == "partial"
    assert res_part["sheets_detail"][0]["layout"] == "time_matrix_rows"
    assert "实时统一结算价" in res_part["sheets_detail"][0]["detail"]

    # 2. 类似「实际运行结果-图表数据」：A机组停机全0，B机组有数 -> 按「数据项」聚合应判 ok
    f_multi_unit = _make_xlsx(
        tmp_path / "actual_run.xlsx",
        {
            "图表数据2026-10-25": [
                ["机组名称", "数据项", *hours],
                ["机组A", "日前电量", 10, 12, 11, 13, 14, 15, 16, 17],
                ["机组A", "实时电量", 0, 0, 0, 0, 0, 0, 0, 0],
                ["机组B", "日前电量", 20, 22, 21, 23, 24, 25, 26, 27],
                ["机组B", "实时电量", 18, 19, 20, 21, 22, 23, 24, 25],
            ]
        },
    )
    res_ok = analyze_xlsx_workbook(f_multi_unit, include_details=True)
    assert res_ok["status"] == "ok"
    assert [m["key"] for m in res_ok["sheets_detail"][0]["metrics"]] == ["日前电量", "实时电量"]


@pytest.mark.unit
def test_kv_blocks_layout_and_allow_zero_default(tmp_path: Path) -> None:
    """类似「日清算概况」：多区块合并分组 + Label:Value 交替列，0.0 合法，真空白报 partial。"""
    f_kv_ok = _make_xlsx(
        tmp_path / "settlement_summary_ok.xlsx",
        {
            "Sheet0": [
                ["机组结算情况", None, None, None, "现货新能源机组结算情况", None, None, None],
                ["电量（兆瓦时）", None, "其他", None, "电量（兆瓦时）", None, "价格", None],
                ["机组总上网电量", 1606441.4, "省内分摊阻塞", 0.0, "机组总上网电量", 86317.2, "均价", 332.3],
                ["中长期电量", 1401531.4, "考核电费", -106.0, "日前偏差电量", 50454.7, "偏差均价", 373.3],
            ]
        },
    )
    res_ok = analyze_xlsx_workbook(f_kv_ok, include_details=True)
    assert res_ok["status"] == "ok"
    assert res_ok["sheets_detail"][0]["layout"] == "kv_blocks"
    keys = [m["key"] for m in res_ok["sheets_detail"][0]["metrics"]]
    assert "机组结算情况 / 机组总上网电量" in keys
    assert "现货新能源机组结算情况 / 机组总上网电量" in keys

    # 若某个 KV 值为空白 -> 检出 partial
    f_kv_blank = _make_xlsx(
        tmp_path / "settlement_summary_blank.xlsx",
        {
            "Sheet0": [
                ["机组结算情况", None, None, None, "现货新能源机组结算情况", None, None, None],
                ["电量（兆瓦时）", None, "其他", None, "电量（兆瓦时）", None, "价格", None],
                ["机组总上网电量", 1606441.4, "省内分摊阻塞", None, "机组总上网电量", 86317.2, "均价", 332.3],
                ["中长期电量", 1401531.4, "考核电费", -106.0, "日前偏差电量", 50454.7, "偏差均价", 373.3],
            ]
        },
    )
    res_blank = analyze_xlsx_workbook(f_kv_blank, include_details=True)
    assert res_blank["status"] == "partial"
    assert "省内分摊阻塞" in res_blank["sheets_detail"][0]["detail"]


@pytest.mark.unit
def test_single_col_text_sheet_and_custom_rules(tmp_path: Path) -> None:
    f_multi = _make_xlsx(
        tmp_path / "disclosure(2026-10-23).xlsx",
        {
            "线路停运情况(2026-10-23)": [["内容"], ["220kV线路（共86条）：端布甲线…"]],
            "人工主动安全调控情况信息(2026-10-23)": [["序号", "干预设备", "干预原因"]],
            "无用说明表(2026-10-23)": [["说明"]],
            "峡沙海风场": [
                ["时刻", "电量(MWh)", "标签", "出清电价", "考核"],
                ["00:00", 63.1, "", 478.8, 0],
            ],
        },
    )
    # 零配置下：2 个空 Sheet + 1 个 Sheet 缺标签/考核 -> partial
    default_res = analyze_xlsx_workbook(f_multi, include_details=True)
    assert default_res["status"] == "partial"
    assert default_res["sheets_detail"][0]["layout"] == "single_col"
    assert default_res["sheets_detail"][0]["status"] == "ok"

    # 配置规则：事件型 Sheet 放过 + 忽略说明表 + 通配 * 忽略「标签」且「考核」允许全 0 -> ok
    rule = {
        "default_sheet_mode": "required",
        "sheets": [
            {"pattern": "人工主动安全调控情况信息", "mode": "optional"},
            {"pattern": "无用说明表", "mode": "ignore"},
            {
                "pattern": "*海风场",
                "mode": "required",
                "metric_mode": "exclude",
                "ignore_metrics": ["标签"],
                "allow_zero_metrics": ["考核"],
            },
        ],
    }
    custom_res = analyze_xlsx_workbook(f_multi, rule=rule, include_details=True)
    assert custom_res["status"] == "ok"


@pytest.mark.unit
def test_require_only_mode_catches_missing_metric_and_store_integration(tmp_path: Path) -> None:
    store = TaskStateStore(tmp_path / "state.db")
    dl = tmp_path / "downloads"
    try:
        store.save_settings({"downloadDir": str(dl)})
        store.save_task_config({
            "id": "t_pub",
            "name": "公有",
            "indicators": ["日前交易结果"],
            "station_mode": "any_one",
            "indicator_windows": {"日前交易结果": {"start": -1, "end": 0}},
            "enabled": True,
        })
        fp = _make_xlsx(
            dl / "日前交易结果(2026-11-26).xlsx",
            {
                "机组A": [
                    ["时刻", "电量(MWh)", "标签", "出清电价"],
                    ["00:00", 120.5, "", 420.0],
                ]
            },
        )
        # 未配规则前因「标签」为空 -> partial
        m1 = build_overview_matrix(
            store,
            default_download_dir=str(dl),
            start_date=date(2026, 11, 25),
            end_date=date(2026, 11, 26),
            today=date(2026, 11, 26),
        )
        assert m1["data"]["public"]["rows"][0]["cells"]["2026-11-26"]["status"] == "partial"

        # 保存通配规则忽略「标签」-> 矩阵立即变为 ok
        save_completeness_rule(
            store,
            "日前交易结果",
            {"sheets": [{"pattern": "*", "mode": "required", "ignore_metrics": ["标签"]}]},
        )
        assert "日前交易结果" in load_completeness_rules(store)
        m2 = build_overview_matrix(
            store,
            default_download_dir=str(dl),
            start_date=date(2026, 11, 25),
            end_date=date(2026, 11, 26),
            today=date(2026, 11, 26),
        )
        assert m2["data"]["public"]["rows"][0]["has_completeness_rule"] is True
        assert m2["data"]["public"]["rows"][0]["cells"]["2026-11-26"]["status"] == "ok"

        # 白名单模式要求不存在的指标「实时电价」-> partial
        res_wl = analyze_xlsx_workbook(
            fp,
            rule={
                "sheets": [{
                    "pattern": "*",
                    "mode": "required",
                    "metric_mode": "require_only",
                    "required_metrics": ["电量(MWh)", "实时电价"],
                }]
            },
        )
        assert res_wl["status"] == "partial"
    finally:
        store.close()


@pytest.mark.unit
def test_downgrade_guard_blocks_empty_overwrite_and_allows_valid_update(tmp_path: Path) -> None:
    dest = _make_xlsx(
        tmp_path / "现货(2026-11-26).xlsx",
        {"Sheet1": [["时刻", "电价"], ["00:00", 412.5]]},
    )
    good_bytes = dest.read_bytes()

    # 1. 新下载是全 0 空表（临时文件后缀 .tmp）-> 防降级拦截，保留原文件！
    bad_tmp = _make_xlsx(
        tmp_path / ".现货.111.tmp",
        {"Sheet1": [["时刻", "电价"], ["00:00", 0]]},
    )
    res_block = save_versioned_file(bad_tmp, dest)
    assert res_block.downgrade_blocked is True
    assert res_block.changed is False
    assert "防降级拦截" in res_block.downgrade_reason
    assert dest.read_bytes() == good_bytes
    assert not bad_tmp.exists()
    assert not (tmp_path / "_versions").exists()

    # 2. 新下载是损坏的非 ZIP 报错 HTML -> 同样防降级拦截！
    html_tmp = tmp_path / ".现货.222.tmp"
    html_tmp.write_bytes(b"<html><body>502 Bad Gateway</body></html>")
    res_html = save_versioned_file(html_tmp, dest)
    assert res_html.downgrade_blocked is True
    assert dest.read_bytes() == good_bytes
    assert not html_tmp.exists()

    # 3. 新下载是更新后的真实有效 Excel -> 直接原地覆盖、不建 _versions、首页标记 updated_today=True！
    newer_tmp = _make_xlsx(
        tmp_path / ".现货.333.tmp",
        {"Sheet1": [["时刻", "电价"], ["00:00", 438.9]]},
    )
    newer_bytes = newer_tmp.read_bytes()
    res_ok = save_versioned_file(newer_tmp, dest)
    assert res_ok.downgrade_blocked is False
    assert res_ok.changed is True
    assert res_ok.overwritten is True
    assert dest.read_bytes() == newer_bytes
    assert not (tmp_path / "_versions").exists()

    inspect_meta = inspect_file_completeness(dest, today=date.today(), use_cache=False)
    assert inspect_meta["status"] == "ok"
    assert inspect_meta["updated_today"] is True
    assert inspect_meta["prev_hash"]


@pytest.mark.unit
def test_completeness_rule_api_endpoints_end_to_end(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from spider_gd.app import assemble
    from spider_gd.config.settings import load_config
    from spider_gd.gateway.api.server import create_app
    from spider_gd.gateway.control_service import ControlService

    settings = load_config("configs/mode_d_offline.yaml")
    settings.storage.sqlite_path = str(tmp_path / "rules_api.db")
    settings.storage.data_dir = str(tmp_path / "dl")
    settings.log.persist_to_file = False
    ctx = assemble(settings)
    app = create_app(ControlService(ctx))
    sample = _make_xlsx(
        tmp_path / "日前交易结果(2026-10-26).xlsx",
        {
            "峡沙海风场": [["时刻", "电量(MWh)", "标签", "出清电价"], ["00:00", 60.5, "", 450.0]],
            "峡阳A海风场": [["时刻", "电量(MWh)", "标签", "出清电价"], ["00:00", 72.1, "", 448.0]],
        },
    )
    try:
        client = TestClient(app)
        # 1. 默认读取为空规则
        r_get = client.get("/api/completeness-rules/日前交易结果")
        assert r_get.status_code == 200
        assert r_get.json()["is_default"] is True

        # 2. 实时试跑默认规则 -> 因「标签」空列判 partial
        r_ins1 = client.post(
            "/api/completeness-rules/inspect",
            json={"file_path": str(sample), "indicator": "日前交易结果"},
        )
        assert r_ins1.status_code == 200
        d1 = r_ins1.json()
        assert d1["status"] == "partial"
        assert d1["total_sheets"] == 2

        # 3. 实时试跑草稿通配规则（未保存）-> 立刻变 ok
        draft_rule = {
            "version": 1,
            "default_sheet_mode": "required",
            "sheets": [
                {
                    "pattern": "*",
                    "mode": "required",
                    "layout": "auto",
                    "metric_mode": "exclude",
                    "ignore_metrics": ["标签"],
                    "allow_zero_metrics": [],
                    "required_metrics": [],
                    "allow_zero_default": None,
                }
            ],
        }
        r_ins2 = client.post(
            "/api/completeness-rules/inspect",
            json={"file_path": str(sample), "indicator": "日前交易结果", "rule": draft_rule},
        )
        assert r_ins2.status_code == 200
        assert r_ins2.json()["status"] == "ok"

        # 4. 保存规则后，再次不带 draft 试跑也直接生效为 ok
        r_put = client.put(
            "/api/completeness-rules/日前交易结果",
            json={"rule": draft_rule},
        )
        assert r_put.status_code == 200
        assert r_put.json()["is_default"] is False

        r_list = client.get("/api/completeness-rules")
        assert "日前交易结果" in r_list.json()["rules"]

        r_ins3 = client.post(
            "/api/completeness-rules/inspect",
            json={"file_path": str(sample), "indicator": "日前交易结果"},
        )
        assert r_ins3.status_code == 200
        assert r_ins3.json()["status"] == "ok"
    finally:
        ctx.state_store.close()
