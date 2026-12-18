"""无人值守采集期间防休眠保护（Windows SetThreadExecutionState / macOS caffeinate）。

在定时任务运行期间阻止系统进入自动睡眠（不影响屏幕省电），任务结束立即释放；
其他平台为安全空操作。
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001

_MACOS_LOCK = threading.Lock()
_MACOS_REFCOUNT = 0
_MACOS_PROC: subprocess.Popen[bytes] | None = None


def _start_macos_caffeinate() -> subprocess.Popen[bytes] | None:
    bin_path = shutil.which("caffeinate")
    if not bin_path:
        return None
    try:
        return subprocess.Popen(
            [bin_path, "-i", "-w", str(os.getpid())],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return None


def _stop_proc(proc: subprocess.Popen[bytes] | None) -> None:
    if proc is None:
        return
    with contextlib.suppress(Exception):
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=2.0)


def acquire_process_keep_awake() -> bool:
    """进程存活期间保持系统不自动进入睡眠（避免任务间隙睡着漏跑定时任务）。"""
    global _MACOS_REFCOUNT, _MACOS_PROC
    if sys.platform == "win32":
        try:
            import ctypes

            return bool(
                ctypes.windll.kernel32.SetThreadExecutionState(  # type: ignore[attr-defined]
                    ES_CONTINUOUS | ES_SYSTEM_REQUIRED
                )
            )
        except Exception:
            return False
    if sys.platform == "darwin":
        with _MACOS_LOCK:
            if _MACOS_PROC is not None and _MACOS_PROC.poll() is None:
                _MACOS_REFCOUNT += 1
                return True
            proc = _start_macos_caffeinate()
            if proc is None:
                return False
            _MACOS_PROC = proc
            _MACOS_REFCOUNT = 1
            return True
    return False


def release_process_keep_awake() -> None:
    """释放进程级防休眠请求。"""
    global _MACOS_REFCOUNT, _MACOS_PROC
    if sys.platform == "win32":
        with contextlib.suppress(Exception):
            import ctypes

            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)  # type: ignore[attr-defined]
        return
    if sys.platform == "darwin":
        proc_to_stop: subprocess.Popen[bytes] | None = None
        with _MACOS_LOCK:
            if _MACOS_REFCOUNT > 0:
                _MACOS_REFCOUNT -= 1
            if _MACOS_REFCOUNT == 0 and _MACOS_PROC is not None:
                proc_to_stop = _MACOS_PROC
                _MACOS_PROC = None
        _stop_proc(proc_to_stop)


@contextlib.contextmanager
def keep_system_awake() -> Iterator[bool]:
    """在上下文期间保持系统不进入休眠（Windows / macOS）。"""
    if sys.platform == "win32":
        acquired = False
        try:
            import ctypes

            res = ctypes.windll.kernel32.SetThreadExecutionState(  # type: ignore[attr-defined]
                ES_CONTINUOUS | ES_SYSTEM_REQUIRED
            )
            acquired = bool(res)
        except Exception:
            acquired = False
        try:
            yield acquired
        finally:
            if acquired:
                with contextlib.suppress(Exception):
                    import ctypes

                    ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)  # type: ignore[attr-defined]
        return

    if sys.platform == "darwin":
        proc = _start_macos_caffeinate()
        try:
            yield proc is not None
        finally:
            _stop_proc(proc)
        return

    yield False
