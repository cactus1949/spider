"""beta 分支 Code Review 回归测试：
1. 运行日报中文文件名日期识别（2026年12月运行日报（12.22）.pdf）与总览矩阵到位；
2. 现货交易-完整采集（含披露中心）多输出拆目录匹配、汇总完整度、缺子项检出与存量预检；
3. 模拟站粤港联络线负值曲线、内置广东标准完整度规则一次性预置（不覆盖用户重置）；
4. 内置任务自定义 path_structure 保留、跨月补缺按目标日展开 {YYYYMM}；
5. is_public_portal_url 覆盖公告/披露/行情公开频道，防降级拦截 ok -> partial 及透传规则。
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from urllib.parse import unquote

import openpyxl
import pytest

from spider_gd.core.builtin_tasks import (
    BUILTIN_PRIVATE_ID,
    BUILTIN_PUBLIC_ID,
    ensure_builtin_tasks,
    plan_task_gap_fill,
)
from spider_gd.core.crawler.shared_browser import is_public_portal_url
from spider_gd.core.excel_completeness import (
    analyze_xlsx_workbook,
    load_completeness_rules,
    save_completeness_rule,
)
from spider_gd.core.overview_matrix import (
    _extract_date_from_text,
    build_overview_matrix,
    find_latest_indicator_excel,
    preview_stock_scan,
)
from spider_gd.core.pipeline.file_versions import save_versioned_file
from spider_gd.infrastructure.storage.database import TaskStateStore

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT / "mock_site") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "mock_site"))


def _write_pdf(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n" + b"0" * 128)
    return path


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
def test_extract_date_from_chinese_run_report_filenames() -> None:
    assert _extract_date_from_text("2026年12月运行日报（12.22）.pdf") == ("2026-12-22", "2026-12")
    assert _extract_date_from_text("广东电力现货市场2026年11月运行日报（11.05）.pdf") == ("2026-11-05", "2026-11")
    assert _extract_date_from_text("2026年12月24日运行日报.pdf") == ("2026-12-24", "2026-12")
    assert _extract_date_from_text("2026年12月月结.xlsx") == ("", "2026-12")
    # 不含 4 位年份的版本号不能误判为日期
    assert _extract_date_from_text("report_v1.02.pdf") == ("", "")


@pytest.mark.unit
def test_run_report_and_spot_multi_output_complete_end_to_end(tmp_path: Path) -> None:
    import main as mock_main

    store = TaskStateStore(tmp_path / "state.db")
    dl = tmp_path / "downloads"
    try:
        store.save_settings({
            "downloadDir": str(dl),
            "stationProfiles": '[{"id":"st1","name":"场站一","wifiSsid":"ST01"}]',
        })
        store.save_workflow_config({
            "id": "运行日报",
            "name": "运行日报",
            "yaml_text": (
                "name: 运行日报\ntype: indicator\nsteps:\n"
                "  - action: repeat\n    start: -1\n    end: 0\n    steps:\n"
                "      - action: export\n        name: 日报附件\n"
            ),
        })
        store.save_workflow_config({
            "id": "现货交易-完整采集（含披露中心）",
            "name": "现货交易-完整采集（含披露中心）",
            "yaml_text": (
                "name: 现货交易-完整采集（含披露中心）\ntype: indicator\nsteps:\n"
                "  - action: export\n    name: 市场用电信息\n"
                "  - action: export\n    name: 日前/现货分时分类型出清电量\n"
                "  - action: export\n    name: 实时/现货分时分类型出清电量\n"
                "  - action: export\n    name: 信息披露查询预测信息\n"
                "  - action: export\n    name: 信息披露查询实际信息\n"
            ),
        })
        store.save_workflow_config({
            "id": "场站-日前交易结果发电侧导出",
            "name": "场站-日前交易结果发电侧导出",
            "yaml_text": (
                "name: 场站-日前交易结果发电侧导出\ntype: indicator\n"
                "date_kind: day\ndate_window:\n  start: -2\n  end: -1\n"
                "steps:\n  - action: export\n    name: 日前交易结果发电侧导出\n"
            ),
        })

        ensure_builtin_tasks(store)
        pub = store.get_task_config(BUILTIN_PUBLIC_ID)
        pri = store.get_task_config(BUILTIN_PRIVATE_ID)
        assert pub is not None and pri is not None
        pub["retention_days"] = 3
        pri["retention_days"] = 3
        store.save_task_config(pub)
        store.save_task_config(pri)

        # 已一次性预置内置完整度规则
        rules = load_completeness_rules(store)
        assert "现货交易-完整采集（含披露中心）" in rules
        assert "场站-日前交易结果发电侧导出" in rules

        # 写入运行日报 22/23/24 日（真实中文名 + 公有/运行日报/202612/ 目录）
        for day in ("22", "23", "24"):
            _write_pdf(dl / "公有" / "运行日报" / "202612" / f"2026年12月运行日报（12.{day}）.pdf")

        # 写入现货交易-完整采集 22/23 日全部 5 个拆分目录产物（用 mock_site 真实生成）
        spot_outputs = [
            ("市场用电信息", "load_info", ""),
            ("日前-现货分时分类型出清电量", "spot_hourly_energy", "日前"),
            ("实时-现货分时分类型出清电量", "spot_hourly_energy", "实时"),
            ("信息披露查询预测信息", "disclosure_export", "预测"),
            ("信息披露查询实际信息", "disclosure_export", "实际"),
        ]
        for day_iso in ("2026-12-22", "2026-12-23"):
            for folder, kind, mode in spot_outputs:
                raw, qname = mock_main._build_workflow_xlsx(kind, day_iso, day_iso, mode, "场站一")
                out_file = dl / "公有" / folder / "202612" / unquote(qname)
                out_file.parent.mkdir(parents=True, exist_ok=True)
                out_file.write_bytes(raw)
            # 场站-日前交易结果（含恒空「标签」列）
            raw_da, qname_da = mock_main._build_workflow_xlsx("station_dayahead_result", day_iso, day_iso, "", "场站一")
            da_file = dl / "私有" / "场站一" / "场站-日前交易结果发电侧导出" / "202612" / unquote(qname_da)
            da_file.parent.mkdir(parents=True, exist_ok=True)
            da_file.write_bytes(raw_da)

        # 验证粤港联络线不再被 max(0, ...) 钳成全 0
        disc_path = next((dl / "公有" / "信息披露查询实际信息" / "202612").glob("*.xlsx"))
        disc_detail = analyze_xlsx_workbook(disc_path, rule=rules["现货交易-完整采集（含披露中心）"], include_details=True)
        assert disc_detail["status"] == "ok", disc_detail["summary"]

        today = date(2026, 12, 24)
        matrix = build_overview_matrix(
            store,
            default_download_dir=str(dl),
            start_date=date(2026, 12, 22),
            end_date=date(2026, 12, 24),
            today=today,
        )
        pub_rows = {r["id"]: r for r in matrix["data"]["public"]["rows"]}
        assert pub_rows["运行日报"]["cells"]["2026-12-22"]["status"] == "ok"
        assert pub_rows["运行日报"]["cells"]["2026-12-23"]["status"] == "ok"
        assert pub_rows["运行日报"]["cells"]["2026-12-24"]["status"] == "ok"
        assert pub_rows["现货交易-完整采集（含披露中心）"]["cells"]["2026-12-22"]["status"] == "ok"
        assert pub_rows["现货交易-完整采集（含披露中心）"]["cells"]["2026-12-23"]["status"] == "ok"
        assert pub_rows["现货交易-完整采集（含披露中心）"]["cells"]["2026-12-24"]["status"] == "future"

        pri_rows = {r["id"]: r for r in matrix["data"]["st1"]["rows"]}
        assert pri_rows["场站-日前交易结果发电侧导出"]["cells"]["2026-12-22"]["status"] == "ok"
        assert pri_rows["场站-日前交易结果发电侧导出"]["cells"]["2026-12-23"]["status"] == "ok"

        # 缺口规划应为 0 缺口
        pub_plan = plan_task_gap_fill(store, store.get_task_config(BUILTIN_PUBLIC_ID), default_download_dir=str(dl), today=today)
        pri_plan = plan_task_gap_fill(store, store.get_task_config(BUILTIN_PRIVATE_ID), default_download_dir=str(dl), today=today)
        assert pub_plan["total_gaps"] == 0
        assert pri_plan["total_gaps"] == 0

        # 存量预检应识别全部拆分子目录文件，0 未匹配
        scan = preview_stock_scan(store, default_download_dir=str(dl), days=7, today=today)
        assert scan["unmatched_count"] == 0

        # find_latest_indicator_excel 能定位多输出拆分后的样本
        sample = find_latest_indicator_excel(store, "现货交易-完整采集（含披露中心）", default_download_dir=str(dl))
        assert sample is not None and sample.exists()

        # 历史私有场站直挂根目录的文件（如 场站一/信息披露实际数据导出/...）绝不能被公有指标误匹配
        legacy_pri_leak = dl / "场站一" / "信息披露实际数据导出" / "场站一_信息披露实际数据导出_2026-12-20.xlsx"
        legacy_pri_leak.parent.mkdir(parents=True, exist_ok=True)
        legacy_pri_leak.write_bytes(b"corrupt")
        legacy_pub_seed = dl / "公有数据" / "现货交易-完整采集（含披露中心）" / "现货交易-完整采集（含披露中心）_2026-12-20.xlsx"
        raw_legacy, _ = mock_main._build_workflow_xlsx("load_info", "2026-12-20", "2026-12-20", "", "场站一")
        legacy_pub_seed.parent.mkdir(parents=True, exist_ok=True)
        legacy_pub_seed.write_bytes(raw_legacy)
        m_legacy = build_overview_matrix(
            store,
            default_download_dir=str(dl),
            start_date=date(2026, 12, 20),
            end_date=date(2026, 12, 20),
            today=today,
        )
        spot_20 = {r["id"]: r for r in m_legacy["data"]["public"]["rows"]}["现货交易-完整采集（含披露中心）"]["cells"]["2026-12-20"]
        assert spot_20["status"] == "ok"
        assert "公有数据" in spot_20["file_path"]

        # 删掉 23 日 5 个子输出中的 1 个 -> 必须检出 partial，不会假绿
        next((dl / "公有" / "信息披露查询实际信息" / "202612").glob("*2026-12-23*.xlsx")).unlink()
        m_missing_one = build_overview_matrix(
            store,
            default_download_dir=str(dl),
            start_date=date(2026, 12, 22),
            end_date=date(2026, 12, 24),
            today=today,
        )
        spot_23 = {r["id"]: r for r in m_missing_one["data"]["public"]["rows"]}["现货交易-完整采集（含披露中心）"]["cells"]["2026-12-23"]
        assert spot_23["status"] == "partial"
        assert "信息披露查询实际信息" in spot_23["summary"]

        # 用户主动把某指标重置为默认规则后，再次 ensure_builtin_tasks 绝不能覆写回来
        save_completeness_rule(store, "场站-日前交易结果发电侧导出", None)
        assert "场站-日前交易结果发电侧导出" not in load_completeness_rules(store)
        ensure_builtin_tasks(store)
        assert "场站-日前交易结果发电侧导出" not in load_completeness_rules(store)
    finally:
        store.close()


@pytest.mark.unit
def test_ensure_builtin_tasks_preserves_custom_path_structure(tmp_path: Path) -> None:
    store = TaskStateStore(tmp_path / "state.db")
    try:
        store.save_workflow_config({"id": "运行日报", "name": "运行日报", "yaml_text": "name: 运行日报\nscope: public\n"})
        ensure_builtin_tasks(store)
        pub = store.get_task_config(BUILTIN_PUBLIC_ID)
        assert pub is not None
        custom_struct = "- 公有\n  - 自定义日报目录\n    - {YYYY-MM}\n      - [运行日报]"
        pub["path_structure"] = custom_struct
        store.save_task_config(pub)

        # 指标集未变时再次 ensure_builtin_tasks，不得覆盖用户自定义的 path_structure
        ensure_builtin_tasks(store)
        pub_after = store.get_task_config(BUILTIN_PUBLIC_ID)
        assert pub_after is not None
        assert pub_after["path_structure"] == custom_struct
    finally:
        store.close()


@pytest.mark.unit
def test_cross_month_path_structure_resolves_per_target_date(tmp_path: Path) -> None:
    from task_runner import TaskRunner

    wf_cfg = {
        "name": "市场用电",
        "steps": [
            {"action": "pick_date", "selector": ".date", "value": "today"},
            {"action": "export", "selector": ".btn", "name": "市场用电信息"},
        ],
    }
    task_cfg = {
        "name": "公有",
        "indicators": ["市场用电"],
        "path_structure": "- 公有\n  - 市场用电\n    - {YYYYMM}\n      - [市场用电]",
        "_structure_root": str(tmp_path),
        "_structure_ssid": "",
        "_structure_known_indicators": ["市场用电"],
    }
    runner = TaskRunner(
        task_cfg,
        download_dir=str(tmp_path / "公有" / "市场用电" / "202612"),
        workflow_loader=lambda _id: wf_cfg,
    )
    prepared = runner._prepare_indicator(
        "市场用电",
        target_date=None,
        repeat_dates=[date(2026, 11, 28), date(2026, 12, 22)],
        query_month=None,
        output_dates=None,
    )
    assert prepared is not None
    resolver = prepared["output_dir_resolver"]
    assert callable(resolver)
    nov_dir = Path(resolver("s0.1", date(2026, 11, 28)))
    dec_dir = Path(resolver("s0.1", date(2026, 12, 22)))
    assert nov_dir.parts[-3:] == ("公有", "市场用电", "202611")
    assert dec_dir.parts[-3:] == ("公有", "市场用电", "202612")


@pytest.mark.unit
def test_public_portal_url_and_ok_to_partial_downgrade_guard(tmp_path: Path) -> None:
    assert is_public_portal_url("https://pm.gd.csg.cn/portal/#/home") is True
    assert is_public_portal_url("http://127.0.0.1:18800/portal/#/notice") is True
    assert is_public_portal_url("https://pm.gd.csg.cn/portal/#/home/marketOperateOrg/publicInfo/transaction") is True
    assert is_public_portal_url("https://pm.gd.csg.cn/portal/#/homeInfoDisclosure/InformationDisclosureService") is True
    assert is_public_portal_url("https://pm.gd.csg.cn/portal/#/powerEnterprise") is False

    # ok -> partial 防降级拦截，且透传 custom completeness_rule 时放行合法文件
    dest = _make_xlsx(
        tmp_path / "sample(2026-12-22).xlsx",
        {"Sheet1": [["时刻", "电量", "标签"], ["00:00", 100.0, "OK"]]},
    )
    good_bytes = dest.read_bytes()

    partial_tmp = _make_xlsx(
        tmp_path / ".sample.1.tmp",
        {"Sheet1": [["时刻", "电量", "标签"], ["00:00", 120.0, ""]]},
    )
    blocked = save_versioned_file(partial_tmp, dest)
    assert blocked.downgrade_blocked is True
    assert dest.read_bytes() == good_bytes

    # 若规则显式忽略「标签」，则新文件为 ok，允许正常覆盖更新
    partial_tmp2 = _make_xlsx(
        tmp_path / ".sample.2.tmp",
        {"Sheet1": [["时刻", "电量", "标签"], ["00:00", 120.0, ""]]},
    )
    rule = {"sheets": [{"pattern": "*", "mode": "required", "ignore_metrics": ["标签"]}]}
    allowed = save_versioned_file(partial_tmp2, dest, completeness_rule=rule)
    assert allowed.downgrade_blocked is False
    assert allowed.overwritten is True


@pytest.mark.unit
def test_mock_site_notice_list_compat_api() -> None:
    from fastapi.testclient import TestClient
    import main as mock_main

    client = TestClient(mock_main.app)
    resp = client.post(
        "/portal/xhr/sso-portal/portal/notice/list",
        json={"broadHeading": "资讯公告", "noticeTypeId": 57, "pageNum": 1, "pageSize": 10, "flag": 1},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 200
    items = body["data"]["list"]
    assert len(items) == 10
    assert items[0]["noticeId"] == date.today().isoformat()
    assert "运行日报" in items[0]["noticeTitle"]


@pytest.mark.unit
def test_overview_strictly_uses_builtin_tasks_and_private_settlement_role(tmp_path: Path) -> None:
    from spider_gd.core.builtin_tasks import classify_workflow_role

    # 结算单 / 日清结果默认归私有；全省概览 / 统一结算价保持公有
    assert classify_workflow_role({"name": "结算管理-日清结果查询及结算单导出"}) == "private"
    assert classify_workflow_role({"name": "结算管理-月结算单下载"}) == "private"
    assert classify_workflow_role({"name": "结算管理-日清算概览导出"}) == "public"
    assert classify_workflow_role({"name": "结算管理-月结算概览导出"}) == "public"
    assert classify_workflow_role({"name": "现货交易-统一结算价发电侧导出"}) == "public"

    store = TaskStateStore(tmp_path / "state_strict.db")
    dl = tmp_path / "dl"
    try:
        store.save_settings({
            "downloadDir": str(dl),
            "stationProfiles": '[{"id":"st_a","name":"场站一","wifiSsid":"ST1"}]',
        })
        store.save_workflow_config({"id": "运行日报", "name": "运行日报", "yaml_text": "name: 运行日报\ntype: indicator\n"})
        store.save_workflow_config({"id": "交易日历-周明细", "name": "交易日历-周明细", "yaml_text": "name: 交易日历-周明细\ndate_kind: month\n"})
        store.save_workflow_config({"id": "结算管理-月结算单下载", "name": "结算管理-月结算单下载", "yaml_text": "name: 结算管理-月结算单下载\ndate_kind: month\n"})
        ensure_builtin_tasks(store)

        # 模拟旧版遗留的停用自定义任务（历史上曾导致运行日报/交易日历串到场站下）
        store.save_task_config({
            "id": "legacy_run_report",
            "name": "运行日报",
            "indicators": ["运行日报", "交易日历-周明细"],
            "station_mode": "all",
            "enabled": False,
        })

        matrix = build_overview_matrix(
            store,
            default_download_dir=str(dl),
            start_date=date(2026, 12, 22),
            end_date=date(2026, 12, 24),
            today=date(2026, 12, 24),
        )
        pub_ids = {r["id"] for r in matrix["data"]["public"]["rows"]}
        pri_ids = {r["id"] for r in matrix["data"]["st_a"]["rows"]}
        assert "运行日报" in pub_ids
        assert "交易日历-周明细" in pub_ids
        assert "结算管理-月结算单下载" not in pub_ids
        assert "结算管理-月结算单下载" in pri_ids
        assert "运行日报" not in pri_ids
        assert "交易日历-周明细" not in pri_ids
    finally:
        store.close()


@pytest.mark.unit
def test_overview_pack_preview_and_multi_output_layouts(tmp_path: Path) -> None:
    import zipfile
    from spider_gd.core.overview_matrix import pack_overview_files, preview_pack_overview_layout

    dl = tmp_path / "dl"
    f1 = _make_xlsx(dl / "公有" / "市场用电信息" / "202612" / "市场用电信息(2026-12-22).xlsx", {"S": [["t", "v"], ["0", 1]]})
    f2 = _make_xlsx(dl / "公有" / "信息披露查询实际信息" / "202612" / "场站一-信息披露实际数据导出(2026-12-22).xlsx", {"S": [["t", "v"], ["0", 2]]})
    f3 = _make_xlsx(dl / "私有" / "场站一" / "场站-日前交易结果发电侧导出" / "202612" / "场站一-日前交易结果发电侧导出(2026-12-22).xlsx", {"S": [["t", "v"], ["0", 3]]})

    items = [
        {
            "owner": "公有数据",
            "indicator": "现货交易-完整采集(含披露中心)",
            "indicator_id": "现货交易-完整采集(含披露中心)",
            "date": "2026-12-22",
            "file_path": str(f1),
            "files": [str(f1), str(f2)],
        },
        {
            "owner": "场站一",
            "indicator": "场站-日前交易结果发电侧导出",
            "indicator_id": "场站-日前交易结果发电侧导出",
            "date": "2026-12-22",
            "file_path": str(f3),
        },
    ]

    # original 保留原存储目录结构，并展开全部多产物文件
    prev_orig = preview_pack_overview_layout(items, layout="original", download_root=dl)
    assert prev_orig["ok"] is True
    assert prev_orig["total_files"] == 3
    assert "公有/市场用电信息/202612/市场用电信息(2026-12-22).xlsx" in prev_orig["sample_paths"]
    assert "公有/信息披露查询实际信息/202612/场站一-信息披露实际数据导出(2026-12-22).xlsx" in prev_orig["sample_paths"]
    assert "私有/场站一/场站-日前交易结果发电侧导出/202612/场站一-日前交易结果发电侧导出(2026-12-22).xlsx" in prev_orig["sample_paths"]

    # date_station 按日期/归属分组
    prev_ds = preview_pack_overview_layout(items, layout="date_station", download_root=dl)
    assert prev_ds["ok"] is True
    assert "2026-12-22/公有数据/市场用电信息(2026-12-22).xlsx" in prev_ds["sample_paths"]
    assert "2026-12-22/场站一/场站一-日前交易结果发电侧导出(2026-12-22).xlsx" in prev_ds["sample_paths"]

    # custom_structure 使用 YAML 结构树
    custom_yaml = (
        "- 导出汇总\n"
        "  - {YYYYMM}\n"
        "    - [现货交易-完整采集(含披露中心)]\n"
        "  - {场站}\n"
        "    - [场站-日前交易结果发电侧导出]\n"
    )
    prev_custom = preview_pack_overview_layout(items, layout="custom_structure", download_root=dl, custom_structure=custom_yaml)
    assert prev_custom["ok"] is True
    assert "导出汇总/202612/市场用电信息(2026-12-22).xlsx" in prev_custom["sample_paths"]
    assert "导出汇总/场站一/场站一-日前交易结果发电侧导出(2026-12-22).xlsx" in prev_custom["sample_paths"]

    # 实际打包 ZIP 与预览路径完全一致
    zip_out = tmp_path / "packed.zip"
    packed = pack_overview_files(
        items,
        target_path=zip_out,
        mode="zip",
        layout="custom_structure",
        download_root=dl,
        custom_structure=custom_yaml,
    )
    assert packed["ok"] is True
    assert packed["count"] == 3
    with zipfile.ZipFile(zip_out) as zf:
        assert sorted(zf.namelist()) == sorted(prev_custom["sample_paths"])
