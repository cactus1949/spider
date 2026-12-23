"""内置「公有 / 私有」全量填满任务、缺口重试规划与周定时映射单元测试。"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import openpyxl
import pytest

from spider_gd.app import _repeat_to_cron, _task_schedule_crons, _task_schedule_signature
from spider_gd.core.builtin_tasks import (
    BUILTIN_PRIVATE_ID,
    BUILTIN_PUBLIC_ID,
    classify_workflow_role,
    ensure_builtin_tasks,
    normalize_retry_times,
    plan_task_gap_fill,
    prepare_gap_fill_task_config,
)
from spider_gd.core.scheduler.task_scheduler import _posix_cron_for_apscheduler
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
def test_ensure_builtin_tasks_seeds_and_classifies_workflows(tmp_path: Path) -> None:
    store = TaskStateStore(tmp_path / "state.db")
    try:
        store.save_workflow_config({"id": "wf_login", "name": "登录", "type": "login", "yaml_text": "name: 登录\ntype: login\n"})
        store.save_workflow_config({"id": "wf_pub1", "name": "日前节点电价查询导出", "yaml_text": "name: 日前节点电价查询导出\n"})
        store.save_workflow_config({"id": "wf_pub2", "name": "运行日报", "yaml_text": "name: 运行日报\nscope: public\n"})
        store.save_workflow_config({"id": "wf_pri1", "name": "场站-日前交易结果发电侧导出", "yaml_text": "name: 场站-日前交易结果发电侧导出\n"})
        store.save_workflow_config({"id": "wf_pri2", "name": "月度清算单", "yaml_text": "name: 月度清算单\nscope: private\n"})

        ensured = ensure_builtin_tasks(store)
        assert [t["id"] for t in ensured] == [BUILTIN_PUBLIC_ID, BUILTIN_PRIVATE_ID]

        pub = store.get_task_config(BUILTIN_PUBLIC_ID)
        pri = store.get_task_config(BUILTIN_PRIVATE_ID)
        assert pub is not None and pri is not None
        assert pub["builtin_role"] == "public"
        assert pub["station_mode"] == "any_one"
        assert pub["auto_fill_gaps"] is True
        assert pub["retention_days"] == 30
        assert pub["login"] == "wf_login"
        assert set(pub["indicators"]) == {"wf_pub1", "wf_pub2"}
        assert len(pub["retry_times"]) >= 3

        assert pri["builtin_role"] == "private"
        assert pri["station_mode"] == "all"
        assert pri["auto_fill_gaps"] is True
        assert pri["retention_days"] == 60
        assert set(pri["indicators"]) == {"wf_pri1", "wf_pri2"}

        # 新增一个公有指标后，再次 ensure 自动同步进去
        store.save_workflow_config({"id": "wf_pub3", "name": "市场用电信息", "yaml_text": "name: 市场用电信息\n"})
        ensure_builtin_tasks(store)
        pub2 = store.get_task_config(BUILTIN_PUBLIC_ID)
        assert pub2 is not None
        assert "wf_pub3" in pub2["indicators"]
    finally:
        store.close()


@pytest.mark.unit
def test_gap_fill_planner_skips_complete_dates_and_retries_missing_or_empty(tmp_path: Path) -> None:
    store = TaskStateStore(tmp_path / "state_gap.db")
    dl = tmp_path / "downloads"
    try:
        store.save_settings({"downloadDir": str(dl)})
        store.save_workflow_config({
            "id": "wf_pub",
            "name": "公有市场数据",
            "yaml_text": "name: 公有市场数据\ndate_kind: day\ndate_window:\n  start: -1\n  end: -1\n",
        })
        ensure_builtin_tasks(store)
        pub = store.get_task_config(BUILTIN_PUBLIC_ID)
        assert pub is not None
        pub["retention_days"] = 4
        store.save_task_config(pub)

        today = date(2026, 12, 16)
        # 保留 4 天且 lag=-1，水位内应覆盖 12-13, 12-14, 12-15（12-16 为 future）
        # 12-13 完整到位 -> 跳过
        _make_xlsx(dl / "公有市场数据(2026-12-13).xlsx", {"Sheet1": [["时刻", "电量"], ["00:00", 120.5]]})
        # 12-14 仅表头空表 -> 需要换时段重试
        _make_xlsx(dl / "公有市场数据(2026-12-14).xlsx", {"Sheet1": [["时刻", "电量"]]})
        # 12-15 缺失文件 -> 需要补采

        prepared, plan = prepare_gap_fill_task_config(
            store,
            store.get_task_config(BUILTIN_PUBLIC_ID),
            default_download_dir=str(dl),
            today=today,
        )
        assert plan["total_cells"] == 3
        assert plan["ok_cells"] == 1
        assert plan["missing_cells"] == 1
        assert plan["incomplete_cells"] == 1
        assert plan["total_gaps"] == 2
        assert prepared["indicators"] == ["wf_pub"]
        assert prepared["indicator_dates"] == {"wf_pub": ["2026-12-15", "2026-12-14"]}

        # 补齐 12-14 和 12-15 后，再次规划应全满（0 缺口）
        _make_xlsx(dl / "公有市场数据(2026-12-14).xlsx", {"Sheet1": [["时刻", "电量"], ["00:00", 130.0]]})
        _make_xlsx(dl / "公有市场数据(2026-12-15).xlsx", {"Sheet1": [["时刻", "电量"], ["00:00", 140.0]]})
        prepared_full, plan_full = prepare_gap_fill_task_config(
            store,
            store.get_task_config(BUILTIN_PUBLIC_ID),
            default_download_dir=str(dl),
            today=today,
        )
        assert plan_full["total_gaps"] == 0
        assert plan_full["fill_rate_pct"] == 100.0
        assert prepared_full["indicators"] == []
    finally:
        store.close()


@pytest.mark.unit
def test_private_gap_fill_narrows_to_stations_with_gaps(tmp_path: Path) -> None:
    store = TaskStateStore(tmp_path / "state_pri.db")
    dl = tmp_path / "downloads"
    try:
        store.save_settings({
            "downloadDir": str(dl),
            "stationProfiles": (
                '[{"id":"st1","name":"阳江明阳","wifiSsid":"YJ01"},'
                '{"id":"st2","name":"湛江徐闻","wifiSsid":"ZJ02"}]'
            ),
        })
        store.save_workflow_config({
            "id": "wf_pri",
            "name": "场站-日前交易结果",
            "yaml_text": "name: 场站-日前交易结果\nscope: private\ndate_kind: day\ndate_window:\n  start: -1\n  end: -1\n",
        })
        ensure_builtin_tasks(store)
        pri = store.get_task_config(BUILTIN_PRIVATE_ID)
        assert pri is not None
        pri["retention_days"] = 2
        store.save_task_config(pri)

        today = date(2026, 12, 16)
        # 2 天窗口 + lag=-1 -> 只需 2026-12-15
        # st1 已有完整文件，st2 缺失
        _make_xlsx(dl / "阳江明阳" / "场站-日前交易结果(2026-12-15).xlsx", {"Sheet1": [["时刻", "电量"], ["00:00", 88.2]]})

        prepared, plan = prepare_gap_fill_task_config(
            store,
            store.get_task_config(BUILTIN_PRIVATE_ID),
            default_download_dir=str(dl),
            today=today,
        )
        assert plan["total_cells"] == 2
        assert plan["ok_cells"] == 1
        assert plan["total_gaps"] == 1
        assert plan["needed_station_ids"] == ["st2"]
        assert prepared["ukey_station_ids"] == ["st2"]
        assert prepared["indicator_dates"] == {"wf_pri": ["2026-12-15"]}
    finally:
        store.close()


@pytest.mark.unit
def test_retry_times_and_posix_weekday_scheduler_alignment() -> None:
    assert normalize_retry_times("15:00, 11:30, 08:15, 11:30", primary_time="08:15") == ["11:30", "15:00"]

    task = {
        "id": BUILTIN_PUBLIC_ID,
        "name": "公有",
        "repeat": "daily",
        "time": "08:15",
        "retry_times": ["11:30", "15:00"],
    }
    slots = _task_schedule_crons(task)
    assert slots == [
        ("task_builtin_public", "15 8 * * *"),
        ("task_builtin_public__retry_1130", "30 11 * * *"),
        ("task_builtin_public__retry_1500", "0 15 * * *"),
    ]
    sig1 = _task_schedule_signature([task])
    sig2 = _task_schedule_signature([{**task, "retry_times": ["11:30", "18:00"]}])
    assert sig1 != sig2

    # 周一/周三/周五（POSIX 1,3,5）经 _posix_cron_for_apscheduler 后必须真的在 Mon/Wed/Fri 触发
    from apscheduler.triggers.cron import CronTrigger

    cron = _repeat_to_cron({"repeat": "weekly", "time": "09:30", "weekdays": [1, 3, 5]})
    assert cron == "30 9 * * 1,3,5"
    ap_cron = _posix_cron_for_apscheduler(cron)
    assert ap_cron == "30 9 * * mon,wed,fri"
    trigger = CronTrigger.from_crontab(ap_cron)
    cur = datetime(2026, 12, 13, 0, 0)  # Sunday
    fired_days = []
    for _ in range(3):
        cur = trigger.get_next_fire_time(None, cur)
        assert cur is not None
        fired_days.append(cur.strftime("%A"))
        cur = cur.replace(second=1)
    assert fired_days == ["Monday", "Wednesday", "Friday"]

    assert classify_workflow_role({"name": "登录", "type": "login"}) is None
    assert classify_workflow_role({"name": "场站-结算单"}) == "private"
    assert classify_workflow_role({"name": "运行日报"}) == "public"


@pytest.mark.unit
def test_builtin_path_structure_separates_day_and_month_dimensions():
    from spider_gd.core.builtin_tasks import build_builtin_path_structure
    from spider_gd.core.path_structure import resolve_structure

    pub_struct = build_builtin_path_structure(
        "public",
        ["实时节点电价查询", "交易日历明细"],
        {"实时节点电价查询": "day", "交易日历明细": "month"},
    )
    pub_res = resolve_structure(
        pub_struct,
        ["实时节点电价查询", "交易日历明细"],
        when=date(2026, 12, 23),
    )
    assert pub_res.assignments["实时节点电价查询::"] == ["公有", "实时节点电价查询", "202612"]
    assert pub_res.assignments["交易日历明细::"] == ["公有", "交易日历明细"]

    pri_struct = build_builtin_path_structure(
        "private",
        ["场站-日前交易结果导出", "结算-月结账单"],
        {"场站-日前交易结果导出": "day", "结算-月结账单": "month"},
    )
    pri_res = resolve_structure(
        pri_struct,
        ["场站-日前交易结果导出", "结算-月结账单"],
        when=date(2026, 12, 23),
        station="场站一",
    )
    assert pri_res.assignments["场站-日前交易结果导出::"] == ["私有", "场站一", "场站-日前交易结果导出", "202612"]
    assert pri_res.assignments["结算-月结账单::"] == ["私有", "场站一", "结算-月结账单"]

    # 多输出工作流按每个输出独立建文件夹，保证一目录一类文件
    from spider_gd.core.workflow_outputs import OutputSpec

    multi_outputs = {
        "现货交易-完整采集": [
            OutputSpec(
                key="市场用电信息",
                indicator="现货交易-完整采集",
                step_index=0,
                action="export",
                save_as="",
                label="市场用电信息",
            ),
            OutputSpec(
                key="日前/出清电量",
                indicator="现货交易-完整采集",
                step_index=1,
                action="export",
                save_as="",
                label="日前/出清电量",
            ),
        ],
    }
    multi_struct = build_builtin_path_structure(
        "public",
        ["现货交易-完整采集"],
        {"现货交易-完整采集": "day"},
        multi_outputs,
    )
    multi_res = resolve_structure(
        multi_struct,
        ["现货交易-完整采集"],
        outputs=multi_outputs,
        when=date(2026, 12, 23),
    )
    assert multi_res.assignments["现货交易-完整采集::市场用电信息"] == ["公有", "市场用电信息", "202612"]
    assert multi_res.assignments["现货交易-完整采集::日前/出清电量"] == ["公有", "日前-出清电量", "202612"]
