"""`/api/browser/status` 高频轮询不能被缺口扫描拖死事件循环。"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import httpx
import pytest

from spider_gd.app import assemble
from spider_gd.config.settings import load_config
from spider_gd.gateway.api.server import create_app
from spider_gd.gateway.control_service import ControlService


def _auto_fill_task() -> dict[str, object]:
    return {
        "id": "t_auto",
        "name": "自动补缺任务",
        "indicators": ["公有指标A"],
        "builtin_role": "public",
        "enabled": True,
        "auto_fill_gaps": True,
        "retention_days": 30,
        "repeat": "daily",
        "time": "08:00",
        "retry_times": ["10:00", "12:00"],
        "station_mode": "any_one",
        "path_template": "{indicator}/{date}",
        "backfill_days": 1,
        "cover_days": 0,
        "indicator_windows": {},
        "indicator_retry": 3,
    }


@pytest.mark.unit
@pytest.mark.asyncio
async def test_browser_status_does_not_block_event_loop_or_rescan_on_every_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """顶栏(2s)+悬浮胶囊(1s)轮询时，下一次计划不能同步扫描拖住 /api/runtime。"""
    settings = load_config("configs/mode_d_offline.yaml")
    settings.storage.sqlite_path = str(tmp_path / "state.db")
    settings.storage.data_dir = str(tmp_path / "dl")
    settings.log.file_dir = str(tmp_path / "logs")
    settings.log.persist_to_file = False
    ctx = assemble(settings)
    try:
        ctx.state_store.save_task_config(_auto_fill_task())

        import spider_gd.core.builtin_tasks as builtin_tasks

        real_plan = builtin_tasks.plan_task_gap_fill
        scans: list[float] = []

        def slow_scan(*args: object, **kwargs: object) -> dict[str, object]:
            # 模拟 Windows 上大下载目录的缺口全量扫描耗时。
            scans.append(time.perf_counter())
            time.sleep(0.4)
            return real_plan(*args, **kwargs)

        monkeypatch.setattr(builtin_tasks, "plan_task_gap_fill", slow_scan)

        app = create_app(ControlService(ctx))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            started = time.perf_counter()
            status_task = asyncio.create_task(client.get("/api/browser/status"))
            await asyncio.sleep(0.05)

            runtime = await client.get("/api/runtime")
            elapsed = time.perf_counter() - started

            # 修复前：scans 的 time.sleep 占住唯一事件循环，runtime 只能等 status 整个跑完。
            assert runtime.status_code == 200
            assert not status_task.done(), "status 计算期间其他接口也必须能立即响应"
            assert elapsed < 0.3, f"/api/runtime 被 /api/browser/status 阻塞了 {elapsed:.2f}s"

            status = await status_task
            assert status.status_code == 200
            assert len(scans) == 1

            # TTL 内的下一次轮询必须直接复用缓存，不能再触发一次全量扫描。
            cached = await client.get("/api/browser/status")
            assert cached.status_code == 200
            assert len(scans) == 1, "高频轮询重复触发缺口扫描（应命中短 TTL 缓存）"
    finally:
        ctx.state_store.close()
