"""Hash-based local file overwrite & downgrade guard for downloaded data artifacts.

重采覆盖策略：
- 哈希一致：跳过覆盖、保留原文件 mtime 与内容，仅刷新 ``.file_versions.json`` 中的 ``updated_at``（供上传重确认）；
- 哈希变化：先做防降级检查（已确认 ``ok`` 的本地文件不允许被空表/全 0/损坏文件覆盖），通过后直接原地覆盖，
  不再创建 ``_versions/`` 归档副本，仅在 ``.file_versions.json`` 记录轻量元数据（``prev_sha256`` / ``overwritten_at``）。
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from spider_gd.config.user_home import validate_write_path

_GUARDED_DATA_EXTS = frozenset({".xlsx", ".xls", ".csv", ".pdf", ".zip"})


@dataclass(frozen=True)
class VersionedSaveResult:
    path: Path
    sha256: str
    changed: bool
    reused_existing: bool = False
    archived_path: Path | None = None
    overwritten: bool = False
    downgrade_blocked: bool = False
    downgrade_reason: str = ""


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _check_downgrade(
    existing_path: Path,
    incoming_path: Path,
    *,
    completeness_rule: dict[str, Any] | None = None,
) -> str:
    """检查新下载文件是否会把本地已完整（ok）的文件降级为空表/损坏文件。

    安全返回空字符串；触发防降级拦截时返回中文原因说明。
    """
    ext = existing_path.suffix.lower()
    if ext not in _GUARDED_DATA_EXTS:
        return ""
    try:
        from spider_gd.core.overview_matrix import inspect_file_completeness

        existing_res = inspect_file_completeness(
            existing_path,
            rule=completeness_rule,
            use_cache=False,
        )
        existing_status = existing_res.get("status")
        if existing_status not in ("ok", "partial"):
            return ""
        incoming_res = inspect_file_completeness(
            incoming_path,
            rule=completeness_rule,
            ext_override=ext,
            use_cache=False,
        )
        incoming_status = incoming_res.get("status")
        if incoming_status == "empty" or (existing_status == "ok" and incoming_status == "partial"):
            reason = str(incoming_res.get("summary") or "空表头、全 0 或文件不完整").strip()
            return f"防降级拦截：本地已有更完整的数据文件，新下载文件异常（{reason}），已保留原文件"
    except Exception:
        return ""
    return ""


def save_versioned_bytes(
    dest: str | Path,
    data: bytes,
    *,
    guard_downgrade: bool = True,
    completeness_rule: dict[str, Any] | None = None,
) -> VersionedSaveResult:
    dest_path = validate_write_path(dest, "版本文件输出")
    validate_write_path(dest_path.parent, "版本文件输出目录")
    tmp_path = validate_write_path(
        dest_path.parent / f".{dest_path.name}.{datetime.now().strftime('%Y%m%d%H%M%S%f')}.tmp",
        "版本文件临时输出",
    )
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path.write_bytes(data)
    return save_versioned_file(
        tmp_path,
        dest_path,
        guard_downgrade=guard_downgrade,
        completeness_rule=completeness_rule,
    )


def save_versioned_file(
    source: str | Path,
    dest: str | Path,
    *,
    guard_downgrade: bool = True,
    completeness_rule: dict[str, Any] | None = None,
) -> VersionedSaveResult:
    source_path = validate_write_path(source, "版本文件临时来源")
    dest_path = validate_write_path(dest, "版本文件输出")
    # move/unlink 会修改父目录中的条目，不能消费目录外指向目录内的符号链接。
    validate_write_path(source_path.parent, "版本文件临时来源目录")
    validate_write_path(dest_path.parent, "版本文件输出目录")
    # 已知的清单目标必须先检查，避免拒绝时已经消费临时文件或替换旧输出。
    manifest_path = validate_write_path(dest_path.parent / ".file_versions.json", "版本文件清单")
    validate_write_path(manifest_path.with_suffix(".json.tmp"), "版本文件临时清单")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    new_hash = file_sha256(source_path)

    if dest_path.exists():
        old_hash = file_sha256(dest_path)
        if old_hash == new_hash:
            source_path.unlink(missing_ok=True)
            _record_manifest(dest_path, old_hash)
            return VersionedSaveResult(
                path=dest_path,
                sha256=old_hash,
                changed=False,
                reused_existing=True,
            )

        if guard_downgrade:
            block_reason = _check_downgrade(
                dest_path,
                source_path,
                completeness_rule=completeness_rule,
            )
            if block_reason:
                source_path.unlink(missing_ok=True)
                return VersionedSaveResult(
                    path=dest_path,
                    sha256=old_hash,
                    changed=False,
                    reused_existing=True,
                    downgrade_blocked=True,
                    downgrade_reason=block_reason,
                )

        # 直接原地覆盖，不再保留 _versions/ 历史文件副本
        shutil.move(str(source_path), str(dest_path))
        _record_manifest(dest_path, new_hash, prev_sha256=old_hash, overwritten=True)
        return VersionedSaveResult(
            path=dest_path,
            sha256=new_hash,
            changed=True,
            overwritten=True,
        )

    shutil.move(str(source_path), str(dest_path))
    _record_manifest(dest_path, new_hash)
    return VersionedSaveResult(path=dest_path, sha256=new_hash, changed=True)


def _record_manifest(
    path: Path,
    current_sha256: str,
    *,
    prev_sha256: str = "",
    overwritten: bool = False,
) -> None:
    manifest_path = validate_write_path(path.parent / ".file_versions.json", "版本文件清单")
    tmp = validate_write_path(manifest_path.with_suffix(".json.tmp"), "版本文件临时清单")
    now = datetime.now().isoformat(timespec="seconds")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        manifest = {}
    files = manifest.setdefault("files", {})
    rel_name = path.name
    item = files.setdefault(rel_name, {"versions": []})
    item["current_sha256"] = current_sha256
    item["updated_at"] = now
    if overwritten:
        item["prev_sha256"] = prev_sha256
        item["overwritten_at"] = now
        item["overwrite_count"] = int(item.get("overwrite_count") or 0) + 1
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(manifest_path)
