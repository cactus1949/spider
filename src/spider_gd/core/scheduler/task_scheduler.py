"""任务调度器：APScheduler(AsyncIOScheduler) 封装。

实现 :class:`spider_gd.interfaces.scheduler.IScheduler`。
- cron 定时（CronTrigger）+ 手动立即触发（trigger_now 直接 await handler）。
- 维护 job_id → (spec, handler) 注册表，便于 list / trigger。
"""

from __future__ import annotations

from loguru import logger

from spider_gd.interfaces.scheduler import JobHandler, JobSpec


_POSIX_DOW_NAMES = {
    "0": "sun",
    "1": "mon",
    "2": "tue",
    "3": "wed",
    "4": "thu",
    "5": "fri",
    "6": "sat",
    "7": "sun",
}


def _posix_cron_for_apscheduler(cron_expr: str) -> str:
    """将标准 POSIX crontab（0/7=周日, 1=周一…6=周六）转为 APScheduler 安全的星期名。

    APScheduler 的 ``CronTrigger.from_crontab`` 把数字 0 当作周一，直接传 ``1,3,5`` 会错排到
    周二/周四/周六；将第 5 段数字替换为 ``sun/mon/.../sat`` 后两端完全一致。
    """
    import re

    parts = cron_expr.strip().split()
    if len(parts) != 5 or parts[4] == "*":
        return cron_expr
    dow = re.sub(r"\b([0-7])\b", lambda m: _POSIX_DOW_NAMES[m.group(1)], parts[4])
    parts[4] = dow
    return " ".join(parts)


class TaskScheduler:
    def __init__(self) -> None:
        from apscheduler.schedulers.asyncio import AsyncIOScheduler

        self._scheduler = AsyncIOScheduler()
        self._registry: dict[str, tuple[JobSpec, JobHandler]] = {}

    async def add_job(self, spec: JobSpec, handler: JobHandler) -> str:
        from apscheduler.triggers.cron import CronTrigger

        self._registry[spec.job_id] = (spec, handler)
        if spec.enabled:
            self._scheduler.add_job(
                handler,
                trigger=CronTrigger.from_crontab(_posix_cron_for_apscheduler(spec.cron)),
                args=[spec.payload],
                id=spec.job_id,
                replace_existing=True,
                coalesce=True,
                max_instances=1,
                misfire_grace_time=300,
            )
        logger.info("注册任务 {} cron={} enabled={}", spec.job_id, spec.cron, spec.enabled)
        return spec.job_id

    async def remove_job(self, job_id: str) -> bool:
        if job_id not in self._registry:
            return False
        self._registry.pop(job_id)
        if self._scheduler.get_job(job_id):
            self._scheduler.remove_job(job_id)
        logger.info("移除任务 {}", job_id)
        return True

    async def list_jobs(self) -> list[JobSpec]:
        return [spec for spec, _ in self._registry.values()]

    async def trigger_now(self, job_id: str) -> bool:
        entry = self._registry.get(job_id)
        if entry is None:
            logger.warning("手动触发失败：未知任务 {}", job_id)
            return False
        spec, handler = entry
        logger.info("手动触发任务 {}", job_id)
        await handler(spec.payload)
        return True

    async def start(self) -> None:
        from spider_gd.infrastructure.windows.keep_awake import acquire_process_keep_awake

        self._scheduler.start()
        acquire_process_keep_awake()
        logger.info("调度器已启动")

    async def shutdown(self) -> None:
        from spider_gd.infrastructure.windows.keep_awake import release_process_keep_awake

        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)
        release_process_keep_awake()
        logger.info("调度器已关闭")
