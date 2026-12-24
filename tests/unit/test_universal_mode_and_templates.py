"""通用双模式（公共值守 / 个人单机）、全局目录模板库与上传三路网卡分流单元测试。"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from spider_gd.core.builtin_tasks import compute_task_next_run
from spider_gd.core.capabilities import (
    KEY_AUTO_SCHEDULE,
    KEY_DATA_UPLOAD,
    KEY_DUAL_NIC,
    KEY_RUN_MODE_PRESET,
    KEY_WORKBENCH,
    MODE_PERSONAL,
    MODE_WORKSTATION,
    is_auto_schedule_enabled,
    is_data_upload_enabled,
    is_dual_nic_enabled,
    is_personal_mode,
    load_capabilities,
)
from spider_gd.core.directory_templates import (
    BUILTIN_DIRECTORY_TEMPLATES,
    load_directory_templates,
    save_directory_templates,
)
from spider_gd.core.overview_matrix import build_overview_matrix
from spider_gd.gateway.data_upload_flow import maybe_upload_after_run, replace_profiles
from spider_gd.gateway.upload_profiles import load_profiles, public_profiles
from spider_gd.infrastructure.network import nic_route
from spider_gd.infrastructure.storage.database import TaskStateStore


@pytest.mark.unit
def test_capabilities_personal_mode_forces_heavy_modules_off(tmp_path: Path) -> None:
    store = TaskStateStore(tmp_path / "state.db")
    try:
        # 旧库未显式设置时，默认向后兼容为公共值守模式
        default_cap = load_capabilities(store)
        assert default_cap.run_mode == MODE_WORKSTATION
        assert not default_cap.is_personal
        assert default_cap.auto_schedule_enabled is True
        assert default_cap.dual_nic_enabled is True
        assert default_cap.data_upload_enabled is True

        # 切换到个人单机模式：即便底层各项曾保存为 true，也一律强制关闭重型模块
        store.save_settings({
            KEY_RUN_MODE_PRESET: MODE_PERSONAL,
            KEY_AUTO_SCHEDULE: "true",
            KEY_DUAL_NIC: "true",
            KEY_WORKBENCH: "true",
            KEY_DATA_UPLOAD: "true",
        })
        assert is_personal_mode(store) is True
        assert is_auto_schedule_enabled(store) is False
        assert is_dual_nic_enabled(store) is False
        assert is_data_upload_enabled(store) is False
        personal_cap = load_capabilities(store)
        assert personal_cap.workbench_enabled is False

        # 切回公共值守模式后立即恢复
        store.save_settings({KEY_RUN_MODE_PRESET: MODE_WORKSTATION})
        assert is_personal_mode(store) is False
        assert is_auto_schedule_enabled(store) is True
        assert is_dual_nic_enabled(store) is True
        assert is_data_upload_enabled(store) is True
    finally:
        store.close()


@pytest.mark.unit
def test_directory_templates_crud_and_default_fallback(tmp_path: Path) -> None:
    store = TaskStateStore(tmp_path / "state.db")
    try:
        initial = load_directory_templates(store)
        assert len(initial["templates"]) == len(BUILTIN_DIRECTORY_TEMPLATES)
        assert initial["defaultId"] == "builtin_original"

        # 保存自定义模板并设为默认（即使传入空内置列表，内置模板也绝不丢失）
        saved = save_directory_templates(
            store,
            [
                {
                    "id": "tpl_ops_monthly",
                    "name": "运营月报归档",
                    "description": "按年月分目录归档",
                    "layout": "custom_structure",
                    "customStructure": "- {YYYYMM}\n  - 日报\n    - [运行日报::日报附件]",
                }
            ],
            default_id="tpl_ops_monthly",
        )
        assert len(saved["templates"]) == len(BUILTIN_DIRECTORY_TEMPLATES) + 1
        assert saved["defaultId"] == "tpl_ops_monthly"
        custom_only = [t for t in saved["templates"] if not t["builtin"]]
        assert len(custom_only) == 1
        assert custom_only[0]["name"] == "运营月报归档"

        # 重名模板应被拒绝
        with pytest.raises(ValueError, match="名称重复"):
            save_directory_templates(
                store,
                [
                    {"name": "同一模板", "layout": "flat"},
                    {"name": "同一模板", "layout": "station_date"},
                ],
            )

        # 自定义结构模板缺少树内容应被拒绝
        with pytest.raises(ValueError, match="尚未编排目录结构"):
            save_directory_templates(
                store,
                [{"name": "空结构模板", "layout": "custom_structure", "customStructure": ""}],
            )

        # 删除当前默认的自定义模板后，自动回退到 builtin_original
        after_delete = save_directory_templates(store, [])
        assert len(after_delete["templates"]) == len(BUILTIN_DIRECTORY_TEMPLATES)
        assert after_delete["defaultId"] == "builtin_original"
    finally:
        store.close()


@pytest.mark.unit
def test_upload_profiles_three_way_network_mode_and_legacy_migration(tmp_path: Path) -> None:
    store = TaskStateStore(tmp_path / "state.db")
    try:
        saved = replace_profiles(
            store,
            [
                {
                    "name": "默认网关上传",
                    "url": "https://upload.example.com/api",
                    "networkMode": "default",
                },
                {
                    "name": "随身办公 WiFi",
                    "url": "https://upload.example.com/api",
                    "networkMode": "wifi",
                    "wifiSsid": "Office-5G",
                    "wifiPassword": "secret-pass",
                    "wifiInterface": "WLAN",
                },
                {
                    "name": "内网专线网口",
                    "url": "http://10.88.1.20:8080/upload",
                    "networkMode": "interface",
                    "bindInterface": "以太网 2",
                },
            ],
        )
        assert [p["networkMode"] for p in saved] == ["default", "wifi", "interface"]
        assert saved[2]["bindInterface"] == "以太网 2"

        # 校验 wifi 模式缺少 SSID、interface 模式缺少网卡名均报错
        with pytest.raises(ValueError, match="WiFi"):
            replace_profiles(
                store,
                [{"name": "缺SSID", "url": "https://a.example.com", "networkMode": "wifi"}],
            )
        with pytest.raises(ValueError, match="网卡"):
            replace_profiles(
                store,
                [{"name": "缺网卡", "url": "http://10.0.0.1/up", "networkMode": "interface"}],
            )

        # 旧配置仅填了 wifiSsid 未填 networkMode，读取时自动推断为 wifi
        store.save_settings({
            "dataUploadProfiles": (
                '[{"id":"up_legacy","name":"旧配置","url":"https://a.example.com",'
                '"wifiSsid":"LegacyWiFi"}]'
            )
        })
        loaded = load_profiles(store)
        assert len(loaded) == 1
        assert loaded[0].effective_network_mode() == "wifi"
        pub = public_profiles(loaded)
        assert pub[0]["networkMode"] == "wifi"
    finally:
        store.close()


@pytest.mark.unit
def test_nic_route_prepare_interface_safety_and_cross_subnet() -> None:
    # 1. 网卡未连接（即便配置了静态 IP 残留）-> 明确提示未连接
    with patch.object(
        nic_route,
        "get_interface_ipv4_and_gateway",
        return_value=("192.168.3.144", "192.168.3.1", "Disconnected"),
    ):
        plan = nic_route.prepare_interface_route("以太网", "http://10.88.1.20/up", platform_name="win32")
        assert not plan.ok
        assert "未连接" in plan.message

    # 2. Windows 同网段 / 系统路由已命中该网卡 -> 不写路由，直接放行
    with (
        patch.object(nic_route, "get_interface_ipv4_and_gateway", return_value=("10.88.1.15", "10.88.1.1", "Up")),
        patch.object(nic_route, "_windows_find_route_interface", return_value="以太网 2"),
        patch.object(nic_route, "_windows_ensure_host_route") as mock_add,
    ):
        plan = nic_route.prepare_interface_route("以太网 2", "http://10.88.1.20/up", platform_name="win32")
        assert plan.ok
        assert plan.local_ip == "10.88.1.15"
        assert plan.route_added is False
        mock_add.assert_not_called()

    # 3. Windows 跨网段 + 非管理员 -> 明确告知需要管理员或配置静态路由
    with (
        patch.object(nic_route, "get_interface_ipv4_and_gateway", return_value=("10.88.1.15", "10.88.1.1", "Up")),
        patch.object(nic_route, "_windows_find_route_interface", return_value="WLAN"),
        patch.object(nic_route, "is_admin", return_value=False),
    ):
        plan = nic_route.prepare_interface_route("以太网 2", "http://10.99.2.30/up", platform_name="win32")
        assert not plan.ok
        assert "管理员" in plan.message

    # 4. Windows 跨网段 + 管理员 -> 仅补 /32 精准路由，绝不触碰 0.0.0.0/0
    captured_cmds: list[list[str]] = []

    def _fake_run_capture(args: list[str], **_kwargs):
        captured_cmds.append(args)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    with (
        patch.object(nic_route, "get_interface_ipv4_and_gateway", return_value=("10.88.1.15", "10.88.1.1", "Up")),
        patch.object(nic_route, "_windows_find_route_interface", return_value="WLAN"),
        patch.object(nic_route, "is_admin", return_value=True),
        patch.object(nic_route, "run_capture", side_effect=_fake_run_capture),
    ):
        plan = nic_route.prepare_interface_route("以太网 2", "http://10.99.2.30/up", platform_name="win32")
        assert plan.ok
        assert plan.route_added is True
        assert captured_cmds, "应调用 PowerShell 写入 /32 主机路由"
        ps_script = captured_cmds[0][-1]
        assert "10.99.2.30/32" in ps_script
        assert "0.0.0.0/0" not in ps_script


@pytest.mark.unit
def test_compute_task_next_run_paused_when_scheduler_unarmed() -> None:
    sched = compute_task_next_run(
        {"id": "builtin_public", "name": "公有任务", "enabled": True, "time": "09:00"},
        now=datetime(2026, 12, 24, 8, 30),
        scheduler_armed=False,
    )
    assert sched["enabled"] is False
    assert sched["next_run_kind"] == "paused"
    assert "手动模式" in sched["next_run_label"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_maybe_upload_after_run_skipped_in_personal_mode(tmp_path: Path) -> None:
    store = TaskStateStore(tmp_path / "state.db")
    try:
        store.save_settings({KEY_RUN_MODE_PRESET: MODE_PERSONAL})
        f = tmp_path / "sample.xlsx"
        f.write_bytes(b"fake")
        res = await maybe_upload_after_run(
            store,
            profile_id="up_1",
            auto_upload=True,
            exec_id="exec_1",
            download_dir=tmp_path,
            before={},
        )
        assert res is None
    finally:
        store.close()


@pytest.mark.unit
def test_overview_matrix_scans_personal_manual_task_custom_dir(tmp_path: Path) -> None:
    store = TaskStateStore(tmp_path / "state.db")
    default_dl = tmp_path / "default_downloads"
    custom_dl = tmp_path / "my_personal_exports"
    try:
        store.save_settings({
            "downloadDir": str(default_dl),
            KEY_RUN_MODE_PRESET: MODE_PERSONAL,
        })
        store.save_workflow_config({
            "id": "运行日报",
            "name": "运行日报",
            "yaml_text": "name: 运行日报\ntype: indicator\nsteps:\n  - action: export\n    name: 日报\n",
        })
        store.save_task_config({
            "id": "t_manual_1",
            "name": "个人常用日报",
            "indicators": ["运行日报"],
            "download_dir": str(custom_dl),
            "download_dir_custom": True,
            "enabled": False,
        })
        pdf = custom_dl / "运行日报" / "2026年12月运行日报（12.22）.pdf"
        pdf.parent.mkdir(parents=True, exist_ok=True)
        pdf.write_bytes(b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n" + b"0" * 128)

        matrix = build_overview_matrix(
            store,
            default_download_dir=str(default_dl),
            start_date=date(2026, 12, 20),
            end_date=date(2026, 12, 24),
            today=date(2026, 12, 24),
        )
        pub_rows = matrix["data"].get("public", {}).get("rows", [])
        row = next((r for r in pub_rows if r["id"] == "运行日报"), None)
        assert row is not None
        assert row["cells"]["2026-12-22"]["status"] == "ok"
    finally:
        store.close()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_reload_task_jobs_clears_all_auto_jobs_when_switching_to_personal(tmp_path: Path) -> None:
    from spider_gd.app import _TASK_SCHEDULE_SIGNATURES, reload_task_jobs_if_changed
    from spider_gd.config.settings import AppSettings

    class _FakeScheduler:
        def __init__(self) -> None:
            self.jobs: dict[str, object] = {}
            self.removed: list[str] = []

        async def list_jobs(self):
            return list(self.jobs.values())

        async def add_job(self, spec, _handler):
            self.jobs[spec.job_id] = spec
            return spec.job_id

        async def remove_job(self, job_id: str):
            self.removed.append(job_id)
            self.jobs.pop(job_id, None)
            return True

    store = TaskStateStore(tmp_path / "state.db")
    try:
        store.save_task_config({
            "id": "t_auto",
            "name": "测试自动任务",
            "indicators": [],
            "repeat": "daily",
            "time": "09:00",
            "enabled": True,
        })
        sched = _FakeScheduler()
        settings = AppSettings()
        settings.schedule.crawl_cron = ["0 8 * * *"]
        settings.schedule.backfill_cron = "0 9 * * *"
        settings.schedule.retention_cron = "0 10 * * *"
        ctx = SimpleNamespace(state_store=store, scheduler=sched, settings=settings)

        _TASK_SCHEDULE_SIGNATURES.clear()
        assert await reload_task_jobs_if_changed(ctx) is True
        assert "task_t_auto" in sched.jobs
        assert "crawl_daily_0" in sched.jobs
        assert "backfill" in sched.jobs
        assert "retention" in sched.jobs

        # 切换到个人单机模式：业务定时与 crawl/backfill/retention 全部拆除
        store.save_settings({KEY_RUN_MODE_PRESET: MODE_PERSONAL})
        assert await reload_task_jobs_if_changed(ctx) is True
        assert "task_t_auto" not in sched.jobs
        assert "crawl_daily_0" not in sched.jobs
        assert "backfill" not in sched.jobs
        assert "retention" not in sched.jobs

        # 切回公共值守模式：重新注册回来
        store.save_settings({KEY_RUN_MODE_PRESET: MODE_WORKSTATION})
        assert await reload_task_jobs_if_changed(ctx) is True
        assert "task_t_auto" in sched.jobs
    finally:
        store.close()


@pytest.mark.unit
def test_personal_mode_silences_workbench_wifi_multistation_and_alerts(tmp_path: Path) -> None:
    from spider_gd.app import (
        _has_configured_multi_stations,
        _prepare_real_wifi_connection,
        build_alert_gateway,
        build_workbench_client,
    )
    from spider_gd.config.settings import AppSettings

    store = TaskStateStore(tmp_path / "state.db")
    try:
        store.save_settings({
            KEY_RUN_MODE_PRESET: MODE_PERSONAL,
            "multiStationEnabled": "true",
            "stationProfiles": '[{"id":"st1","name":"场站一","wifiSsid":"ST01"}]',
            "workbenchEnabled": "true",
            "wifiAutoConnectEnabled": "true",
            "wifiSsid": "ST01",
            "deliveryServerchanEnabled": "true",
            "deliveryServerchanSendkey": "SCT_FAKE_KEY",
        })
        settings = AppSettings()
        settings.storage.data_dir = tmp_path
        ctx = SimpleNamespace(state_store=store, settings=settings)

        assert _has_configured_multi_stations(ctx) is False
        assert build_workbench_client(ctx) is None
        wifi_ok, wifi_msg, wifi_details = _prepare_real_wifi_connection(ctx)
        assert wifi_ok is True
        assert "个人单机" in wifi_msg
        assert wifi_details == []

        alert_gw = build_alert_gateway(settings, store)
        assert getattr(alert_gw, "_channels", []) == []
    finally:
        store.close()
