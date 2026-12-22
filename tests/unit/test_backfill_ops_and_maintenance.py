"""智能补缺优先级（T0 水位线近端优先 + T1 倒序限额）、维护静默窗、自动上传边界、持久化缓存与运维热配置测试。"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import openpyxl
import pytest
import respx
from fastapi.testclient import TestClient

from spider_gd.app import assemble
from spider_gd.config.settings import load_config
from spider_gd.core.builtin_tasks import (
    BUILTIN_PUBLIC_ID,
    ensure_builtin_tasks,
    prepare_gap_fill_task_config,
)
from spider_gd.core.dates import plan_repeat_rounds
from spider_gd.core.overview_matrix import (
    build_overview_matrix,
    clear_inspect_memory_cache,
    inspect_file_completeness,
    preview_stock_scan,
)
from spider_gd.core.runtime_ops import (
    RuntimeOpsConfig,
    check_maintenance_window,
    load_runtime_ops_config,
    make_run_budget_guard,
)
from spider_gd.gateway.api.server import create_app
from spider_gd.gateway.control_service import ControlService
from spider_gd.gateway.data_upload_flow import filter_routine_upload_paths, maybe_upload_after_run
from spider_gd.gateway.upload_profiles import save_profiles
from spider_gd.infrastructure.storage.database import TaskStateStore
from task_runner import plan_tiered_workflow_runs
from workflow_runner import WorkflowRunner


def _make_xlsx(path: Path, rows: list[list[object]]) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    for r in rows:
        ws.append(r)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    wb.close()
    return path


@pytest.mark.unit
def test_waterline_aware_t0_priority_and_t1_desc_quota_for_d2_indicator(tmp_path: Path) -> None:
    """D-2 延迟发布指标按自身水位线 D-2 倒推 7 天（D-8~D-2）作为 T0，T1 历史按倒序限 15 天。"""
    store = TaskStateStore(tmp_path / "ops_d2.db")
    dl = tmp_path / "downloads"
    try:
        store.save_settings({
            "downloadDir": str(dl),
            "gapHotDays": "7",
            "gapMaxHistoricalDays": "15",
            "gapDateOrder": "desc",
        })
        store.save_workflow_config({
            "id": "wf_d2",
            "name": "结算延迟数据",
            "yaml_text": "name: 结算延迟数据\ndate_kind: day\ndate_window:\n  start: -2\n  end: -2\n",
        })
        store.save_workflow_config({
            "id": "wf_d1",
            "name": "日前电价数据",
            "yaml_text": "name: 日前电价数据\ndate_kind: day\ndate_window:\n  start: -1\n  end: -1\n",
        })
        ensure_builtin_tasks(store)
        pub = store.get_task_config(BUILTIN_PUBLIC_ID)
        assert pub is not None
        pub["retention_days"] = 40
        store.save_task_config(pub)

        today = date(2026, 12, 18)
        prepared, plan = prepare_gap_fill_task_config(
            store,
            store.get_task_config(BUILTIN_PUBLIC_ID),
            default_download_dir=str(dl),
            today=today,
        )

        # wf_d2 水位线 = 2026-12-16 -> T0 = [12-16 .. 12-10] (7天)，T1 截取最新 15 天 [12-09 .. 11-25]
        assert plan["t0_indicator_dates"]["wf_d2"] == [
            (date(2026, 12, 16) - timedelta(days=i)).isoformat() for i in range(7)
        ]
        assert len(plan["t1_indicator_dates"]["wf_d2"]) == 15
        assert plan["t1_indicator_dates"]["wf_d2"][0] == "2026-12-09"
        assert plan["t1_indicator_dates"]["wf_d2"][-1] == "2026-11-25"
        assert plan["t1_deferred"] > 0

        # wf_d1 水位线 = 2026-12-17 -> T0 = [12-17 .. 12-11]
        assert plan["t0_indicator_dates"]["wf_d1"][0] == "2026-12-17"
        assert plan["t0_indicator_dates"]["wf_d1"][-1] == "2026-12-11"

        # 两级波次排程：必须先排完所有指标的 T0，再排 T1，且每轮严格保持从新到旧倒序
        runs = plan_tiered_workflow_runs(
            prepared["indicators"],
            configs={
                "wf_d2": {"date_kind": "day", "steps": [{"action": "repeat", "steps": [{"action": "export"}]}]},
                "wf_d1": {"date_kind": "day", "steps": [{"action": "repeat", "steps": [{"action": "export"}]}]},
            },
            t0_dates=prepared["t0_indicator_dates"],
            t1_dates=prepared["t1_indicator_dates"],
            date_order="desc",
        )
        tiers = [r["tier"] for r in runs]
        assert tiers == ["T0", "T0", "T1", "T1"]
        for r in runs:
            assert r["dates"] == sorted(r["dates"], reverse=True)

        # plan_repeat_rounds 在 reverse=True 下严格维持最新优先
        d_list = [date(2026, 12, 16), date(2026, 12, 15), date(2026, 12, 14)]
        rounds = plan_repeat_rounds([{"action": "export"}], "s0", d_list, None, reverse=True)
        assert [d for d, _ in rounds] == d_list
    finally:
        store.close()


@pytest.mark.unit
def test_maintenance_window_overnight_wrap_and_budget_soft_brake(tmp_path: Path) -> None:
    """夜间维护静默 23:00~09:00 跨午夜、提前 5 分钟缓冲与 60 分钟软刹车验证。"""
    cfg = RuntimeOpsConfig(
        maintenance_window_enabled=True,
        maintenance_window_start="23:00",
        maintenance_window_end="09:00",
        maintenance_lead_minutes=5,
        gap_max_run_minutes=60,
    )
    assert check_maintenance_window(cfg, now=datetime(2026, 12, 18, 22, 50), include_lead=True)["blocked"] is False
    near = check_maintenance_window(cfg, now=datetime(2026, 12, 18, 22, 56), include_lead=True)
    assert near["blocked"] is True and near["near_window"] is True
    assert check_maintenance_window(cfg, now=datetime(2026, 12, 18, 23, 0), include_lead=False)["in_window"] is True
    assert check_maintenance_window(cfg, now=datetime(2026, 12, 19, 3, 15), include_lead=False)["in_window"] is True
    assert check_maintenance_window(cfg, now=datetime(2026, 12, 19, 8, 59), include_lead=False)["in_window"] is True
    assert check_maintenance_window(cfg, now=datetime(2026, 12, 19, 9, 0), include_lead=True)["blocked"] is False

    # 60 分钟时长上限软刹车
    clock = {"t": 100.0}
    guard = make_run_budget_guard(
        cfg,
        started_monotonic=100.0,
        check_maintenance=False,
        monotonic_fn=lambda: clock["t"],
    )
    assert guard() == ""
    clock["t"] = 100.0 + 3600.0
    assert "60 分钟" in guard()


@pytest.mark.asyncio
async def test_workflow_repeat_respects_desc_order_and_budget_soft_brake(tmp_path: Path) -> None:
    """WorkflowRunner._do_repeat 按倒序执行且命中软刹车时优雅停在安全点不报错。"""
    executed: list[str] = []
    guard_hits = {"n": 0}

    def _guard() -> str:
        guard_hits["n"] += 1
        return "已达单次运行时长上限" if guard_hits["n"] >= 3 else ""

    runner = WorkflowRunner(
        {"name": "倒序测试", "steps": []},
        download_dir=str(tmp_path),
        repeat_dates=[date(2026, 12, 14), date(2026, 12, 16), date(2026, 12, 15)],
        date_order="desc",
        budget_guard=_guard,
    )

    async def _fake_exec(step: dict) -> None:
        executed.append(runner.target_date.isoformat())

    runner._exec_step = _fake_exec  # type: ignore[method-assign]
    events: list[dict] = []
    runner._on_event = events.append
    await runner._do_repeat({"action": "repeat", "steps": [{"action": "wait", "value": "10"}]})

    # 先跑 12-16，再跑 12-15，第 3 轮 12-14 前触发软刹车优雅退出
    assert executed == ["2026-12-16", "2026-12-15"]
    assert runner.failed is False
    assert "时长上限" in runner._budget_stopped_reason
    assert any(e.get("event") == "budget_stop" for e in events)


@pytest.mark.asyncio
@respx.mock
async def test_auto_upload_filters_historical_backfill_while_keeping_d2_routine(tmp_path: Path) -> None:
    """开启 autoUploadSkipHistorical 后，D-2 指标近 7 个可发布日正常自动上传，历史补旧文件跳过自动上传。"""
    today = date(2026, 12, 18)
    waterlines = {
        "结算延迟数据": {"cutoff": "2026-12-16", "hot_start": "2026-12-10", "lag": -2, "date_kind": "day"},
        "日前电价数据": {"cutoff": "2026-12-17", "hot_start": "2026-12-11", "lag": -1, "date_kind": "day"},
    }
    p_d2_ok = str(tmp_path / "结算延迟数据_2026-12-10.xlsx")   # D-2 倒推第 7 天 -> 日常保留！
    p_d2_old = str(tmp_path / "结算延迟数据_2026-11-20.xlsx")  # 历史旧数据 -> 跳过自动上传！
    p_d1_old = str(tmp_path / "日前电价数据_2026-12-10.xlsx")  # D-1 第 8 天 -> 跳过自动上传！
    p_nodate = str(tmp_path / "汇总报告.xlsx")                  # 无日期 -> 放行！

    routine, hist = filter_routine_upload_paths(
        [p_d2_ok, p_d2_old, p_d1_old, p_nodate],
        waterlines=waterlines,
        recent_days=7,
        today=today,
    )
    assert routine == [p_d2_ok, p_nodate]
    assert hist == [p_d2_old, p_d1_old]

    # 端到端验证 maybe_upload_after_run：仅有历史文件时不发 HTTP 请求
    store = TaskStateStore(tmp_path / "upload_filter.db")
    try:
        save_profiles(store, [{
            "id": "up1", "name": "云端", "url": "https://example.test/upload",
            "enabled": True, "wifiSsid": "", "wifiPassword": "",
        }])
        dl = tmp_path / "dl"
        dl.mkdir()
        (dl / "结算延迟数据_2026-11-20.xlsx").write_bytes(b"old-data")
        route = respx.post("https://example.test/upload").mock(return_value=httpx.Response(200))

        offer = await maybe_upload_after_run(
            store,
            profile_id="up1",
            auto_upload=True,
            exec_id="",
            download_dir=str(dl),
            before={},
            indicator_waterlines=waterlines,
            today=today,
        )
        assert offer is not None
        assert offer["paths"] == []
        assert offer.get("historical_skipped") == 1
        assert route.call_count == 0
    finally:
        store.close()


@pytest.mark.unit
def test_persistent_cache_xls_guard_aliases_and_cooldown_disk_wins(tmp_path: Path) -> None:
    """持久化体检缓存、.xls 假 HTML 防呆、别名匹配存量预检，以及“磁盘文件优先覆盖无数据冷却”规则。"""
    store = TaskStateStore(tmp_path / "cache_cd.db")
    dl = tmp_path / "downloads"
    dl.mkdir()
    try:
        # 1) .xls 假 HTML 拦截 vs 真 OLE2 放行
        fake_xls = dl / "假文件_2026-12-15.xls"
        fake_xls.write_bytes(b"<html><body>502 Bad Gateway</body></html>")
        assert inspect_file_completeness(fake_xls, state_store=store)["status"] == "empty"

        real_xls = dl / "真文件_2026-12-15.xls"
        real_xls.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600)
        assert inspect_file_completeness(real_xls, state_store=store)["status"] == "ok"
        assert store.count_file_inspect_cache() >= 2

        # 清内存缓存后仍命中 SQLite 缓存
        clear_inspect_memory_cache()
        assert inspect_file_completeness(real_xls, state_store=store)["status"] == "ok"

        # 2) .crdownload 半截文件必须被扫描忽略 + 别名匹配手工拷入存量文件
        (dl / "日前电价_2026-12-14.xlsx.crdownload").write_bytes(b"partial")
        _make_xlsx(dl / "老简称电价_2026-12-14.xlsx", [["时刻", "电价"], ["00:00", 350.2]])
        store.save_settings({
            "downloadDir": str(dl),
            "indicatorFileAliases": json.dumps({"日前节点电价查询导出": ["老简称电价"]}, ensure_ascii=False),
        })
        store.save_workflow_config({
            "id": "wf_price",
            "name": "日前节点电价查询导出",
            "yaml_text": "name: 日前节点电价查询导出\ndate_kind: day\ndate_window:\n  start: -1\n  end: -1\n",
        })
        ensure_builtin_tasks(store)

        today = date(2026, 12, 18)
        scan = preview_stock_scan(store, default_download_dir=str(dl), days=30, today=today)
        assert scan["matched_ok_count"] >= 1

        # 3) 老日期 2 次无数据 -> confirmed -> 矩阵显示 no_data；随后手工拷入有效文件 -> 磁盘胜出恢复 ok 并清冷却
        for _ in range(2):
            store.record_gap_cooldown(
                "public", "wf_price", "2026-11-25",
                kind="no_data", reason="该日暂无数据", age_days=23, confirm_age_days=14, confirm_attempts=2,
            )
        mat1 = build_overview_matrix(
            store, default_download_dir=str(dl),
            start_date=date(2026, 11, 24), end_date=date(2026, 12, 18), today=today,
        )
        row1 = mat1["data"]["public"]["rows"][0]
        assert row1["cells"]["2026-11-25"]["status"] == "no_data"

        # 手工拷入有效文件后，磁盘为唯一真相源立即变 ok 且自动清掉冷却行
        _make_xlsx(dl / "老简称电价_2026-11-25.xlsx", [["时刻", "电价"], ["00:00", 312.0]])
        mat2 = build_overview_matrix(
            store, default_download_dir=str(dl),
            start_date=date(2026, 11, 24), end_date=date(2026, 12, 18), today=today,
        )
        assert mat2["data"]["public"]["rows"][0]["cells"]["2026-11-25"]["status"] == "ok"
        assert store.list_gap_cooldowns() == []
    finally:
        store.close()


@pytest.mark.unit
def test_ops_config_hot_reload_and_stock_scan_api(tmp_path: Path) -> None:
    """验证 /api/ops/config 热更新、重置、冷却管理与存量目录预检接口。"""
    settings = load_config("configs/mode_d_offline.yaml")
    settings.storage.sqlite_path = str(tmp_path / "api_ops.db")
    settings.storage.data_dir = str(tmp_path / "dl")
    settings.log.persist_to_file = False
    ctx = assemble(settings)
    try:
        client = TestClient(create_app(ControlService(ctx)))
        r0 = client.get("/api/ops/config")
        assert r0.status_code == 200
        body0 = r0.json()
        assert body0["hot_reload"] is True
        assert body0["config"]["maintenanceWindowStart"] == "23:00"
        assert body0["config"]["maintenanceWindowEnd"] == "09:00"
        assert body0["config"]["gapMaxRunMinutes"] == 60
        assert body0["config"]["gapMaxHistoricalDays"] == 15
        assert body0["config"]["autoUploadSkipHistorical"] is True

        # 热修改配置
        r1 = client.put("/api/ops/config", json={
            "config": {
                "gapHotDays": 10,
                "gapMaxHistoricalDays": 20,
                "maintenanceWindowStart": "23:30",
                "indicatorFileAliases": '{"日前电价": ["da_price"]}',
            }
        })
        assert r1.status_code == 200, r1.text
        assert r1.json()["restart_required"] is False
        assert load_runtime_ops_config(ctx.state_store).gap_hot_days == 10
        assert load_runtime_ops_config(ctx.state_store).maintenance_window_start == "23:30"

        # 非法参数拦截 400
        r_bad = client.put("/api/ops/config", json={"config": {"maintenanceWindowStart": "99:99"}})
        assert r_bad.status_code == 400

        # 存量扫描 & 缓存清理 & 冷却清理 & 重置
        assert client.post("/api/overview/stock-scan", json={"days": 30}).status_code == 200
        assert client.post("/api/overview/cache/clear").status_code == 200
        assert client.get("/api/overview/cooldowns").status_code == 200
        assert client.delete("/api/overview/cooldowns").status_code == 200
        r_rst = client.post("/api/ops/config/reset")
        assert r_rst.status_code == 200
        assert r_rst.json()["config"]["gapHotDays"] == 7
        assert r_rst.json()["config"]["maintenanceWindowStart"] == "23:00"
    finally:
        ctx.state_store.close()


def test_wifi_networks_real_only_bypasses_virtual_mock_hotspots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """即使 siteUrl 指向本地模拟站（auto->virtual），办公 WiFi 带 real_only=true 也必须扫描本机真实网卡。"""
    from spider_gd.app import assemble
    from spider_gd.config.settings import load_config
    from spider_gd.gateway.control_service import ControlService
    from spider_gd.infrastructure.network import WifiConnector, WifiNetwork

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("SPIDER_GD_HOME", str(tmp_path))
    monkeypatch.setenv("SPIDER_GD_CHANNEL", "stable")

    settings = load_config("configs/mode_d_offline.yaml")
    settings.log.persist_to_file = False
    settings.storage.sqlite_path = str(tmp_path / "state.db")
    settings.storage.data_dir = str(tmp_path / "dl")

    ctx = assemble(settings)
    ctx.state_store.save_settings({
        "siteUrl": "http://127.0.0.1:8000/mock/portal/login",
        "hardwareMode": "auto",
        "wifiInterfaceName": "utun8",
        "publicInterfaceName": "en0",
        "stationProfiles": json.dumps([
            {"id": "s1", "name": "阳江明阳", "wifiSsid": "MiFi-阳江明阳"},
        ], ensure_ascii=False),
    })

    scanned_ifaces: list[str] = []

    def _fake_scan_networks(self, interface_name: str = "") -> tuple[list[WifiNetwork], str]:
        scanned_ifaces.append(interface_name)
        return [WifiNetwork(ssid="Office-5G", signal="88%", security="WPA2", current=True)], "Office-5G"

    monkeypatch.setattr(WifiConnector, "scan_networks", _fake_scan_networks)

    client = TestClient(create_app(ControlService(ctx)))
    try:
        # 1) 默认模式（专网/虚拟站）返回虚拟场站热点
        r_virt = client.get("/api/network/wifi/networks")
        assert r_virt.status_code == 200
        assert [n["ssid"] for n in r_virt.json()["networks"]] == ["MiFi-阳江明阳"]

        # 2) real_only=true（外网办公 WiFi）强制走本机真实网卡 en0，绝不返回 MiFi-阳江明阳
        r_real = client.get("/api/network/wifi/networks?real_only=true")
        assert r_real.status_code == 200
        assert [n["ssid"] for n in r_real.json()["networks"]] == ["Office-5G"]
        assert scanned_ifaces == ["en0"]
    finally:
        ctx.state_store.close()


@pytest.mark.unit
def test_compute_task_next_run_distinguishes_full_vs_gaps_and_maintenance() -> None:
    """公有已满自动跳过今日补缺时段，私有有缺口命中今日下个补缺重试点，且避开维护静默窗。"""
    from spider_gd.core.builtin_tasks import compute_task_next_run
    from spider_gd.infrastructure.network.wifi_connector import windows_wlan_profile_name

    now = datetime(2026, 12, 18, 16, 50)
    ops = RuntimeOpsConfig(
        maintenance_window_enabled=True,
        maintenance_window_start="23:00",
        maintenance_window_end="09:00",
    )

    pub_cfg = {
        "id": "builtin_public",
        "name": "公有",
        "enabled": True,
        "repeat": "daily",
        "time": "09:15",
        "retry_times": ["11:30", "15:00", "18:30", "21:30", "23:30"],
        "auto_fill_gaps": True,
    }
    pub_full = compute_task_next_run(pub_cfg, now=now, maintenance_cfg=ops, total_gaps=0, scheduler_armed=True)
    assert pub_full["next_run_at"] == "2026-12-19 09:15"
    assert pub_full["next_run_day_label"] == "明天"
    assert pub_full["next_run_kind"] == "daily"
    assert pub_full["skipped_retry_slots"] == ["18:30", "21:30"]  # 23:30 在维护窗内本来就不跑

    priv_cfg = {
        "id": "builtin_private",
        "name": "私有",
        "enabled": True,
        "repeat": "daily",
        "time": "09:30",
        "retry_times": ["12:00", "15:30", "19:00", "22:00"],
        "auto_fill_gaps": True,
    }
    priv_gap = compute_task_next_run(priv_cfg, now=now, maintenance_cfg=ops, total_gaps=108, scheduler_armed=False, channel="beta")
    assert priv_gap["next_run_at"] == "2026-12-18 19:00"
    assert priv_gap["next_run_day_label"] == "今天"
    assert priv_gap["next_run_kind"] == "gap_retry"
    assert priv_gap["scheduler_armed"] is False
    assert "自动补缺" in priv_gap["next_run_label"]
    assert priv_gap["countdown_text"] == "2小时10分后"

    # WLAN 配置名：纯英文直接用原 SSID，中文用可读 gdpower- 前缀
    assert windows_wlan_profile_name("mFi_2BB870") == "mFi_2BB870"
    assert windows_wlan_profile_name("free") == "free"
    assert windows_wlan_profile_name("iPhone什么").startswith("gdpower-iPhone-")

