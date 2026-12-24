"""数据总览热力矩阵构建、文件完整度体检与按需打包。

为「数据总览」首页提供：
1. 通用 Excel / CSV / PDF / ZIP 文件内容完整度体检（带 mtime/size 内存缓存）：
   - 识别多 Sheet 中部分 Sheet 仅含表头（0 数据行）；
   - 识别单 Sheet 内多指标列中部分数值列全空或全 0；
   - 读取同目录 ``.file_versions.json`` 获取当前 SHA256 与今日是否发生覆盖更新。
2. 基于已配置任务（公有 / 私有场站）与本地下载目录构建指定日期区间 ``[start, end]``
   的矩阵视图（支持负偏移 ``D-5``、当天 ``D`` 与正偏移 ``D+1`` / ``D+2``）。
3. 把框选的本地最新文件按指定目录结构打包成 ZIP 或复制到目标文件夹。
"""

from __future__ import annotations

import csv
import json
import re
import shutil
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from spider_gd.core.dates import normalize_indicator_windows, read_date_profile
from spider_gd.core.excel_completeness import (
    analyze_xlsx_workbook,
    load_completeness_rules,
    resolve_indicator_rule,
    rule_signature,
)
from spider_gd.core.output_paths import sanitize_segment
from spider_gd.core.station_profile import parse_station_profiles
from spider_gd.core.ukey_plan import configured_station_mode, configured_ukey_ids
from spider_gd.core.workflow_outputs import OutputSpec, workflow_outputs

_DATE_RE = re.compile(r"(20\d{2})[-_.]?(\d{2})[-_.]?(\d{2})")
_CN_FULL_DATE_RE = re.compile(r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_CN_YEAR_MONTH_RE = re.compile(r"(20\d{2})\s*年\s*(\d{1,2})\s*月")
_CN_TAIL_MD_RE = re.compile(r"(?<!\d)(\d{1,2})\s*(?:[.．]\s*(\d{1,2})|月\s*(\d{1,2})\s*日)(?!\d)")
_MONTH_RE = re.compile(r"(20\d{2})[-_.]?(\d{2})(?!\d)")
_PRIVATE_TOP_DIRS = frozenset({"私有", "私有数据"})
_PUBLIC_TOP_DIRS = frozenset({"公有", "公有数据"})
_ZERO_TOKENS = {"", "0", "0.0", "0.00", "0.000", "0.0000", "-", "--", "—", "none", "null", "nan"}
_IGNORED_DIRS = {"_versions", "_failures", "_stable_delivery", ".git", "__pycache__"}
_ALLOWED_EXTS = {".xlsx", ".xls", ".csv", ".pdf", ".zip"}

# (path_str, mtime_ns, size, rule_sig) -> inspection dict
_INSPECT_CACHE: dict[tuple[str, int, int, str], dict[str, Any]] = {}
_MAX_CACHE_ENTRIES = 2048


@dataclass(frozen=True)
class IndexedFile:
    path: Path
    date_str: str
    month_str: str
    name_norm: str
    rel_norm: str
    size: int
    mtime: float


def _is_meaningful_cell(val: Any) -> bool:
    """单元格是否存在非空且非 0 的有效值。"""
    if val is None:
        return False
    if isinstance(val, bool):
        return True
    if isinstance(val, (int, float)):
        return val != 0
    text = str(val).strip().lower()
    if text in _ZERO_TOKENS:
        return False
    try:
        return float(text.replace(",", "")) != 0.0
    except ValueError:
        return True


def _is_non_empty_cell(val: Any) -> bool:
    if val is None:
        return False
    return str(val).strip() != ""


def _read_version_meta(file_path: Path, today: date) -> dict[str, Any]:
    manifest_path = file_path.parent / ".file_versions.json"
    if not manifest_path.exists():
        return {"hash": "", "updated_today": False, "versions_count": 0, "prev_hash": ""}
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        item = (manifest.get("files") or {}).get(file_path.name) or {}
    except Exception:
        return {"hash": "", "updated_today": False, "versions_count": 0, "prev_hash": ""}

    cur_hash = str(item.get("current_sha256") or "")[:12]
    updated_at = str(item.get("updated_at") or "")
    overwritten_at = str(item.get("overwritten_at") or "")
    versions = item.get("versions") if isinstance(item.get("versions"), list) else []
    prev_hash = str(item.get("prev_sha256") or "")[:12]
    if not prev_hash and versions and isinstance(versions[-1], dict):
        prev_hash = str(versions[-1].get("sha256") or "")[:12]
    today_iso = today.isoformat()
    updated_today = (
        overwritten_at.startswith(today_iso)
        or (bool(versions) and updated_at.startswith(today_iso))
    )
    overwrite_count = int(item.get("overwrite_count") or len(versions) or 0)
    return {
        "hash": cur_hash,
        "updated_today": updated_today,
        "versions_count": overwrite_count,
        "prev_hash": prev_hash,
    }


def _inspect_xlsx(path: Path, *, rule: dict[str, Any] | None = None) -> dict[str, Any]:
    return analyze_xlsx_workbook(path, rule=rule, include_details=False)


def _inspect_csv(path: Path) -> dict[str, Any]:
    raw_text = ""
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            raw_text = path.read_text(encoding=enc)
            break
        except UnicodeDecodeError:
            continue
    if not raw_text.strip():
        return {
            "status": "empty",
            "summary": "CSV 文件内容为空",
            "inspect": [{"sheet": path.name, "status": "empty", "detail": "0 行数据"}],
        }
    rows = list(csv.reader(raw_text.splitlines()[:600]))
    if len(rows) <= 1:
        return {
            "status": "empty",
            "summary": "仅含表头（0 行数据）",
            "inspect": [{"sheet": path.name, "status": "empty", "detail": "仅表头"}],
        }
    headers = [c.strip() or f"列{i + 1}" for i, c in enumerate(rows[0])]
    data_rows = [r for r in rows[1:] if any(c.strip() for c in r)]
    if not data_rows:
        return {
            "status": "empty",
            "summary": "仅含表头（0 行数据）",
            "inspect": [{"sheet": path.name, "status": "empty", "detail": "0 行数据"}],
        }
    if len(headers) > 1:
        empty_cols = []
        for idx in range(1, len(headers)):
            if not any(idx < len(r) and _is_meaningful_cell(r[idx]) for r in data_rows):
                empty_cols.append(headers[idx])
        if len(empty_cols) == len(headers) - 1:
            return {
                "status": "empty",
                "summary": "数值列全空或全 0",
                "inspect": [{"sheet": path.name, "status": "empty", "detail": f"{len(data_rows)} 行但数值列全空"}],
            }
        if empty_cols:
            shown = "、".join(empty_cols[:4])
            return {
                "status": "partial",
                "summary": f"存在空指标列：{shown}",
                "inspect": [{"sheet": path.name, "status": "empty", "detail": f"空/全0列：{shown}"}],
            }
    return {
        "status": "ok",
        "summary": "",
        "inspect": [{"sheet": path.name, "status": "ok", "detail": f"{len(data_rows)} 行有效数据"}],
    }


def clear_inspect_memory_cache() -> None:
    """清空内存级文件完整度体检缓存。"""
    _INSPECT_CACHE.clear()


def _inspect_xls(path: Path, file_size: int, *, rule: dict[str, Any] | None = None) -> dict[str, Any]:
    """校验传统 .xls 文件头魔数并识别被错误 HTML/JSON 覆盖的坏文件。"""
    head = path.read_bytes()[:512]
    head_l = head.lstrip().lower()
    if head_l.startswith((b"<html", b"<!doc", b"<?xml", b"{", b"[")) and b"workbook" not in head_l[:256]:
        return {
            "status": "empty",
            "summary": "XLS 损坏（疑似错误 HTML/JSON 响应）",
            "inspect": [{"sheet": path.name, "status": "empty", "detail": "文件头为 HTML/JSON 报错内容"}],
        }
    is_ole2 = head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    is_zip = head.startswith(b"PK\x03\x04")
    if is_zip:
        try:
            return _inspect_xlsx(path, rule=rule)
        except Exception:
            pass
    if not is_ole2 and not is_zip:
        return {
            "status": "empty",
            "summary": "XLS 损坏（非有效 Excel 二进制文件头）",
            "inspect": [{"sheet": path.name, "status": "empty", "detail": "缺少 OLE2/Excel 魔数头"}],
        }
    if file_size < 512:
        return {
            "status": "empty",
            "summary": f"XLS 体积异常过小（{file_size} 字节）",
            "inspect": [{"sheet": path.name, "status": "empty", "detail": f"仅 {file_size} 字节"}],
        }
    return {
        "status": "ok",
        "summary": "",
        "inspect": [{"sheet": path.name, "status": "ok", "detail": f"有效 XLS · {file_size} 字节"}],
    }


def inspect_file_completeness(
    path: str | Path,
    *,
    today: date | None = None,
    state_store: Any = None,
    rule: dict[str, Any] | None = None,
    ext_override: str = "",
    use_cache: bool = True,
) -> dict[str, Any]:
    """对单个本地数据文件做轻量完整度体检，结果按 (path, mtime_ns, size, rule_sig) 做内存+SQLite 双层缓存。"""
    p = Path(path)
    today = today or date.today()
    if not p.exists() or not p.is_file():
        return {"status": "miss", "summary": "本地无文件", "inspect": [], "size": 0, "hash": "", "updated_today": False}

    st = p.stat()
    ext = (ext_override or p.suffix).lower()
    r_sig = rule_signature(rule) if ext in (".xlsx", ".xls") else ""
    cache_key = (str(p), st.st_mtime_ns, st.st_size, r_sig)
    db_path_key = str(p) if not r_sig else f"{p}::rule={r_sig}"

    cached = _INSPECT_CACHE.get(cache_key) if (use_cache and not ext_override) else None
    if cached is None and use_cache and not ext_override and state_store is not None and hasattr(state_store, "get_file_inspect_cache"):
        try:
            db_hit = state_store.get_file_inspect_cache(db_path_key, st.st_mtime_ns, st.st_size)
            if db_hit and db_hit.get("status"):
                cached = db_hit
                if len(_INSPECT_CACHE) >= _MAX_CACHE_ENTRIES:
                    _INSPECT_CACHE.clear()
                _INSPECT_CACHE[cache_key] = cached
        except Exception:
            cached = None
    if cached is None:
        if st.st_size == 0:
            res: dict[str, Any] = {
                "status": "empty",
                "summary": "0 字节空文件",
                "inspect": [{"sheet": p.name, "status": "empty", "detail": "文件大小为 0 B"}],
            }
        elif ext == ".xlsx":
            try:
                res = _inspect_xlsx(p, rule=rule)
            except Exception as exc:
                res = {
                    "status": "empty",
                    "summary": f"表格损坏或解析失败：{exc}",
                    "inspect": [{"sheet": p.name, "status": "empty", "detail": str(exc)}],
                }
        elif ext == ".xls":
            try:
                res = _inspect_xls(p, st.st_size, rule=rule)
            except Exception as exc:
                res = {
                    "status": "empty",
                    "summary": f"XLS 损坏或读取失败：{exc}",
                    "inspect": [{"sheet": p.name, "status": "empty", "detail": str(exc)}],
                }
        elif ext == ".csv":
            try:
                res = _inspect_csv(p)
            except Exception as exc:
                res = {
                    "status": "empty",
                    "summary": f"CSV 解析失败：{exc}",
                    "inspect": [{"sheet": p.name, "status": "empty", "detail": str(exc)}],
                }
        elif ext == ".pdf":
            try:
                head = p.read_bytes()[:256]
                head_lower = head.lstrip().lower()
                if b"%PDF-" not in head[:32] or st.st_size < 64:
                    hint = "疑似错误 HTML 页面" if (head_lower.startswith((b"<html", b"<!doc", b"{"))) else "缺少 PDF 文件头"
                    res = {
                        "status": "empty",
                        "summary": f"PDF 损坏（{hint}）",
                        "inspect": [{"sheet": p.name, "status": "empty", "detail": hint}],
                    }
                else:
                    res = {
                        "status": "ok",
                        "summary": "",
                        "inspect": [{"sheet": p.name, "status": "ok", "detail": f"有效 PDF · {st.st_size} 字节"}],
                    }
            except Exception as exc:
                res = {
                    "status": "empty",
                    "summary": f"PDF 读取失败：{exc}",
                    "inspect": [{"sheet": p.name, "status": "empty", "detail": str(exc)}],
                }
        elif ext == ".zip":
            try:
                if not zipfile.is_zipfile(p):
                    res = {
                        "status": "empty",
                        "summary": "ZIP 压缩包损坏",
                        "inspect": [{"sheet": p.name, "status": "empty", "detail": "非有效 ZIP 文件"}],
                    }
                else:
                    with zipfile.ZipFile(p, "r") as zf:
                        non_empty = [info for info in zf.infolist() if not info.is_dir() and info.file_size > 0]
                    if not non_empty:
                        res = {
                            "status": "empty",
                            "summary": "ZIP 压缩包内无有效文件",
                            "inspect": [{"sheet": p.name, "status": "empty", "detail": "空压缩包"}],
                        }
                    else:
                        res = {
                            "status": "ok",
                            "summary": "",
                            "inspect": [{"sheet": p.name, "status": "ok", "detail": f"{len(non_empty)} 个文件 · {st.st_size} 字节"}],
                        }
            except Exception as exc:
                res = {
                    "status": "empty",
                    "summary": f"ZIP 解析失败：{exc}",
                    "inspect": [{"sheet": p.name, "status": "empty", "detail": str(exc)}],
                }
        else:
            res = {
                "status": "ok",
                "summary": "",
                "inspect": [{"sheet": p.name, "status": "ok", "detail": f"{st.st_size} 字节"}],
            }
        if use_cache and not ext_override:
            if len(_INSPECT_CACHE) >= _MAX_CACHE_ENTRIES:
                _INSPECT_CACHE.clear()
            _INSPECT_CACHE[cache_key] = res
            if state_store is not None and hasattr(state_store, "upsert_file_inspect_cache"):
                try:
                    state_store.upsert_file_inspect_cache(
                        db_path_key, st.st_mtime_ns, st.st_size,
                        res["status"], res.get("summary", ""), res.get("inspect", []),
                    )
                except Exception:
                    pass
        cached = res

    ver = _read_version_meta(p, today)
    return {
        **cached,
        "size": st.st_size,
        "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
        "hash": ver["hash"],
        "prev_hash": ver["prev_hash"],
        "updated_today": ver["updated_today"],
        "versions_count": ver["versions_count"],
        "file_path": str(p),
        "file_name": p.name,
    }


def _safe_iso_date(year: int, month: int, day: int) -> tuple[str, str]:
    try:
        d = date(year, month, day)
        return d.isoformat(), f"{d.year:04d}-{d.month:02d}"
    except ValueError:
        return "", ""


def _extract_date_from_text(text: str) -> tuple[str, str]:
    """从文件名或路径提取 YYYY-MM-DD 与 YYYY-MM（兼容 ISO、紧凑 8 位及中文运行日报命名）。"""
    raw = str(text or "")
    m = _DATE_RE.search(raw)
    if m:
        iso, ym = _safe_iso_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if iso:
            return iso, ym

    # 中文完整年月日：如 2026年12月22日运行日报.pdf
    cn_full = _CN_FULL_DATE_RE.search(raw)
    if cn_full:
        iso, ym = _safe_iso_date(int(cn_full.group(1)), int(cn_full.group(2)), int(cn_full.group(3)))
        if iso:
            return iso, ym

    # 中文年月 + 尾随括号月.日：如 2026年12月运行日报（12.22）.pdf / 广东电力现货市场2026年11月运行日报（11.05）.pdf
    cn_ym = _CN_YEAR_MONTH_RE.search(raw)
    if cn_ym:
        y, mo = int(cn_ym.group(1)), int(cn_ym.group(2))
        tail = raw[cn_ym.end() : cn_ym.end() + 32]
        md = _CN_TAIL_MD_RE.search(tail)
        if md:
            m_val = int(md.group(1))
            d_val = int(md.group(2) if md.group(2) is not None else md.group(3))
            iso, ym = _safe_iso_date(y, m_val, d_val)
            if iso:
                return iso, ym
        if 1 <= mo <= 12:
            return "", f"{y:04d}-{mo:02d}"

    mm = _MONTH_RE.search(raw)
    if mm:
        y, mo = int(mm.group(1)), int(mm.group(2))
        if 1 <= mo <= 12:
            return "", f"{y:04d}-{mo:02d}"
    return "", ""


def _scan_download_roots(roots: list[Path]) -> list[IndexedFile]:
    files: list[IndexedFile] = []
    seen: set[Path] = set()
    for root in roots:
        if not root or not root.exists():
            continue
        for p in root.rglob("*"):
            if not p.is_file():
                continue
            low_name = p.name.lower()
            if (
                p.name.startswith(".")
                or p.name.startswith("~$")
                or low_name.endswith((".crdownload", ".part", ".tmp"))
                or p.suffix.lower() not in _ALLOWED_EXTS
            ):
                continue
            if any(part in _IGNORED_DIRS for part in p.parts):
                continue
            resolved = p.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            rel = str(p.relative_to(root))
            d_str, m_str = _extract_date_from_text(p.name)
            if not d_str:
                d_str, m_str2 = _extract_date_from_text(rel)
                m_str = m_str or m_str2
            try:
                st = p.stat()
            except OSError:
                continue
            files.append(
                IndexedFile(
                    path=p,
                    date_str=d_str,
                    month_str=m_str,
                    name_norm=p.name.lower(),
                    rel_norm=rel.lower(),
                    size=st.st_size,
                    mtime=st.st_mtime,
                )
            )
    files.sort(key=lambda item: item.mtime, reverse=True)
    return files


_GENERIC_INDICATOR_TOKENS = frozenset({
    "公有", "私有", "公有数据", "私有数据", "场站", "平台", "平台公有数据",
    "数据", "报表", "文件", "演练", "public", "private", "station",
    "d-1", "d-2", "d-3", "d+1", "pdf", "xlsx", "xls", "csv",
})


def _indicator_keywords(indicator_name: str, extra_aliases: list[str] | None = None) -> list[str]:
    """把指标名拆成用于匹配本地文件名的关键词（支持运维自定义别名）。

    去除「公有/私有/场站/D-2」等通用范围词与格式后缀，避免同日不同指标因共享通用前缀而误匹配。
    """
    cleaned = re.sub(
        r"^(场站|平台公有数据|公有数据|私有数据|公有|私有|现货交易|结算管理)[-/_\s]*",
        "",
        indicator_name.strip(),
    )
    cleaned = re.sub(r"(查询导出|发电侧导出|数据导出|导出|下载|查询)$", "", cleaned).strip()
    raw_tokens = [t for t in re.split(r"[-/_\s（）()·]+", cleaned) if len(t) >= 2]
    tokens = [t for t in raw_tokens if t.lower() not in _GENERIC_INDICATOR_TOKENS]
    if cleaned and cleaned.lower() not in _GENERIC_INDICATOR_TOKENS and cleaned not in tokens:
        tokens.insert(0, cleaned)
    if not tokens and cleaned:
        tokens.append(cleaned)
    for alias in extra_aliases or []:
        al = str(alias or "").strip()
        if al and al not in tokens:
            tokens.append(al)
    return [t.lower() for t in tokens]


def _file_scope_allowed(
    f: IndexedFile,
    scope_kind: str,
    private_station_dirs: frozenset[str] = frozenset(),
) -> bool:
    """避免公有指标误匹配私有场站目录下同名文件，也避免私有场站误匹配公有目录。"""
    if not scope_kind:
        return True
    parts = [p for p in re.split(r"[\\/]+", f.rel_norm) if p]
    if not parts:
        return True
    top = parts[0]
    if scope_kind == "public":
        if top in _PRIVATE_TOP_DIRS:
            return False
        # 兼容历史私有场站直挂根目录（如 场站二/信息披露实际数据导出/...），只看目录段不看文件名
        if private_station_dirs and any(part in private_station_dirs for part in parts[:-1]):
            return False
    if scope_kind == "private" and top in _PUBLIC_TOP_DIRS:
        return False
    return True


def _sanitize_output_folder_norm(name: str) -> str:
    """与 builtin_tasks._sanitize_structure_folder 保持一致，用于精确匹配拆分子目录名。"""
    text = str(name or "").strip()
    text = text.replace("/", "-").replace("\\", "-").replace("[", "（").replace("]", "）")
    text = re.sub(r'[<>:"|?*]', "_", text).strip(" .")
    return (text or "未命名").lower()


def _output_spec_tokens(spec: OutputSpec) -> tuple[str, list[str]]:
    """提取多输出子项的精确目录名与必需关键词组（区分日前/实时、预测/实际等）。"""
    raw = str(spec.label or spec.key or "").strip()
    folder_norm = _sanitize_output_folder_norm(raw)
    # 去掉占位符与扩展名（如 现货价格地区分布_{date}.xlsx -> 现货价格地区分布）
    stem = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", raw)
    stem = re.sub(r"\{[^}]*\}", " ", stem).strip(" _-/.")
    raw_parts = [p.strip() for p in re.split(r"[-/_\s（）()·]+|查询", stem) if p.strip()]
    tokens: list[str] = []
    for part in raw_parts:
        cleaned = re.sub(r"(数据导出|发电侧导出|导出|下载|信息|数据)$", "", part).strip()
        cand = cleaned if len(cleaned) >= 2 else part
        low = cand.lower()
        if len(low) >= 2 and low not in _GENERIC_INDICATOR_TOKENS and low not in tokens:
            tokens.append(low)
    if not tokens and stem:
        tokens.append(stem.lower())
    return folder_norm, tokens


def _match_output_file(
    indexed: list[IndexedFile],
    *,
    spec: OutputSpec,
    target_date: str,
    date_kind: str,
    station_tokens: list[str],
    scope_kind: str = "",
    private_station_dirs: frozenset[str] = frozenset(),
) -> IndexedFile | None:
    """在本地索引中精准匹配多输出工作流的单个子输出文件。"""
    folder_norm, req_tokens = _output_spec_tokens(spec)
    target_month = target_date[:7]
    best: tuple[int, IndexedFile] | None = None

    for f in indexed:
        if date_kind == "month":
            if f.month_str != target_month:
                continue
        else:
            if f.date_str != target_date:
                continue

        if not _file_scope_allowed(f, scope_kind, private_station_dirs):
            continue

        if station_tokens and not any(tok in f.rel_norm for tok in station_tokens):
            continue

        rel_parts = [p for p in re.split(r"[\\/]+", f.rel_norm) if p]
        dir_parts = rel_parts[:-1]
        score = 0
        # 1. 精确命中拆分后的专属子目录名（如 公有/信息披露查询实际信息/202612/...）
        if folder_norm and folder_norm in dir_parts:
            score += 100 + len(folder_norm)
        # 2. 文件名或相对路径同时命中该子输出的所有区分关键词（如 同时含「日前」和「现货分时分类型出清电量」）
        if req_tokens:
            if all(tok in f.name_norm for tok in req_tokens):
                score += 20 + sum(len(t) for t in req_tokens)
            elif all(tok in f.rel_norm for tok in req_tokens):
                score += 8 + sum(len(t) for t in req_tokens)
        if score <= 0:
            continue
        if best is None or score > best[0]:
            best = (score, f)
    return best[1] if best else None


def _match_file(
    indexed: list[IndexedFile],
    *,
    indicator: str,
    target_date: str,
    date_kind: str,
    station_tokens: list[str],
    extra_aliases: list[str] | None = None,
    scope_kind: str = "",
    private_station_dirs: frozenset[str] = frozenset(),
) -> IndexedFile | None:
    kws = _indicator_keywords(indicator, extra_aliases=extra_aliases)
    target_month = target_date[:7]
    best: tuple[int, IndexedFile] | None = None

    for f in indexed:
        if date_kind == "month":
            if f.month_str != target_month:
                continue
        else:
            if f.date_str != target_date:
                continue

        if not _file_scope_allowed(f, scope_kind, private_station_dirs):
            continue

        if station_tokens and not any(tok in f.rel_norm for tok in station_tokens):
            continue

        score = 0
        for kw in kws:
            if kw in f.name_norm:
                score += 10 + len(kw)
            elif kw in f.rel_norm:
                score += 4 + len(kw)
        if score <= 0:
            continue
        if best is None or score > best[0]:
            best = (score, f)
    return best[1] if best else None


def _evaluate_multi_output_cell(
    indexed: list[IndexedFile],
    *,
    ind: dict[str, Any],
    specs: list[OutputSpec],
    target_date: str,
    date_kind: str,
    station_tokens: list[str],
    scope_kind: str,
    private_station_dirs: frozenset[str],
    today: date,
    state_store: Any,
    completeness_rules: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    """对多输出工作流逐子输出匹配并汇总完整度；全部未命中时返回 None 交由旧单文件逻辑兜底。"""
    matched_entries: list[tuple[OutputSpec, IndexedFile | None]] = []
    any_found = False
    for spec in specs:
        hit = _match_output_file(
            indexed,
            spec=spec,
            target_date=target_date,
            date_kind=date_kind,
            station_tokens=station_tokens,
            scope_kind=scope_kind,
            private_station_dirs=private_station_dirs,
        )
        if hit is not None:
            any_found = True
        matched_entries.append((spec, hit))

    if not any_found:
        return None

    missing_labels: list[str] = []
    bad_outputs: list[str] = []
    ok_count = 0
    empty_count = 0
    matched_files: list[str] = []
    bad_inspect: list[dict[str, str]] = []
    ok_inspect: list[dict[str, str]] = []
    primary_meta: dict[str, Any] | None = None
    first_bad_meta: dict[str, Any] | None = None
    total_size = 0
    any_updated_today = False
    max_versions = 0
    latest_mtime = ""

    for spec, hit in matched_entries:
        label = str(spec.label or spec.key or ind["name"]).strip()
        if hit is None:
            missing_labels.append(label)
            bad_inspect.append({
                "sheet": label,
                "status": "miss",
                "detail": "本地未找到该子输出文件",
            })
            continue
        matched_files.append(str(hit.path))
        spec_rule = resolve_indicator_rule(
            completeness_rules,
            f"{ind['id']}::{spec.key}",
            f"{ind['name']}::{spec.key}",
            label,
            ind["id"],
            ind["name"],
        )
        meta = inspect_file_completeness(
            hit.path,
            today=today,
            state_store=state_store,
            rule=spec_rule,
        )
        if primary_meta is None:
            primary_meta = meta
        total_size += int(meta.get("size") or 0)
        if meta.get("updated_today"):
            any_updated_today = True
        max_versions = max(max_versions, int(meta.get("versions_count") or 0))
        m_str = str(meta.get("mtime") or "")
        if m_str > latest_mtime:
            latest_mtime = m_str

        st = str(meta.get("status") or "ok")
        if st == "ok":
            ok_count += 1
            ok_inspect.append({
                "sheet": label,
                "status": "ok",
                "detail": f"完整 · {hit.path.name}",
            })
        else:
            if st == "empty":
                empty_count += 1
            if first_bad_meta is None:
                first_bad_meta = meta
            detail = str(meta.get("summary") or "内容不完整")
            bad_outputs.append(f"{label}（{detail}）")
            bad_inspect.append({
                "sheet": label,
                "status": "empty",
                "detail": detail,
            })

    total_specs = len(specs)
    chosen_meta = first_bad_meta or primary_meta or {}
    if not missing_labels and not bad_outputs:
        overall_status = "ok"
        overall_summary = ""
    elif ok_count == 0 and empty_count == total_specs and not missing_labels:
        overall_status = "empty"
        overall_summary = f"全部 {total_specs} 项子输出为空或损坏"
    else:
        overall_status = "partial"
        parts: list[str] = []
        if missing_labels:
            shown_miss = "、".join(missing_labels[:3]) + (" 等" if len(missing_labels) > 3 else "")
            parts.append(f"缺 {len(missing_labels)}/{total_specs} 项：{shown_miss}")
        if bad_outputs:
            shown_bad = "；".join(bad_outputs[:2]) + (" 等" if len(bad_outputs) > 2 else "")
            parts.append(f"异常 {len(bad_outputs)} 项：{shown_bad}")
        overall_summary = "；".join(parts)

    return {
        "status": overall_status,
        "summary": overall_summary,
        "inspect": (bad_inspect + ok_inspect)[:16],
        "size": total_size,
        "mtime": latest_mtime or chosen_meta.get("mtime", ""),
        "hash": chosen_meta.get("hash", ""),
        "prev_hash": chosen_meta.get("prev_hash", ""),
        "updated_today": any_updated_today,
        "versions_count": max_versions,
        "file_path": chosen_meta.get("file_path", ""),
        "file_name": chosen_meta.get("file_name", ""),
        "files": matched_files,
        "output_count": total_specs,
        "matched_output_count": len(matched_files),
    }


def _shift_month(d: date, delta_months: int) -> tuple[int, int]:
    total = d.year * 12 + (d.month - 1) + delta_months
    return total // 12, (total % 12) + 1


def _format_preview_cell(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M")
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        return f"{val:.4f}".rstrip("0").rstrip(".")
    return str(val).strip()


def preview_overview_file(
    path: str | Path,
    *,
    sheet: str = "",
    max_rows: int = 80,
    max_cols: int = 24,
) -> dict[str, Any]:
    """轻量读取本地 Excel / CSV 文件前 N 行，用于数据总览抽屉快速预览。"""
    p = Path(path)
    if not p.exists() or not p.is_file():
        return {"ok": False, "kind": "missing", "error": "本地文件不存在", "sheets": [], "headers": [], "rows": []}

    ext = p.suffix.lower()
    if ext not in _ALLOWED_EXTS:
        return {"ok": False, "kind": "unsupported", "error": f"暂不支持预览 {ext or '未知'} 格式", "sheets": [], "headers": [], "rows": []}

    max_rows = max(1, min(int(max_rows), 200))
    max_cols = max(1, min(int(max_cols), 40))

    if ext == ".xlsx":
        import openpyxl

        wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
        try:
            names = list(wb.sheetnames)
            if not names:
                return {"ok": True, "kind": "table", "file_name": p.name, "active_sheet": "", "sheets": [], "headers": [], "rows": [], "empty_col_indices": [], "total_rows": 0, "truncated": False}

            active_name = sheet if sheet in names else names[0]
            sheets_meta: list[dict[str, Any]] = []
            active_headers: list[str] = []
            active_rows: list[list[str]] = []
            active_empty_cols: list[int] = []
            active_total_rows = 0
            active_truncated = False

            for sname in names:
                ws = wb[sname]
                ws.reset_dimensions()
                headers: list[str] = []
                col_meaningful: list[int] = []
                preview_rows: list[list[str]] = []
                data_rows = 0
                is_active = sname == active_name
                scan_limit = 600

                for r_idx, row in enumerate(ws.iter_rows(values_only=True)):
                    if r_idx > scan_limit:
                        if is_active:
                            active_truncated = True
                        break
                    vals = list(row)[:max_cols]
                    while vals and not _is_non_empty_cell(vals[-1]):
                        vals.pop()
                    if not vals:
                        continue
                    if not headers:
                        headers = [str(v).strip() if v is not None and str(v).strip() else f"列{i + 1}" for i, v in enumerate(vals)]
                        col_meaningful = [0] * len(headers)
                        continue

                    data_rows += 1
                    if len(vals) > len(headers):
                        extra = len(vals) - len(headers)
                        headers.extend([f"列{len(headers) + i + 1}" for i in range(extra)])
                        col_meaningful.extend([0] * extra)
                    for c_idx, cell_val in enumerate(vals):
                        if _is_meaningful_cell(cell_val):
                            col_meaningful[c_idx] += 1
                    if is_active:
                        if len(preview_rows) < max_rows:
                            padded = [_format_preview_cell(v) for v in vals]
                            if len(padded) < len(headers):
                                padded.extend([""] * (len(headers) - len(padded)))
                            preview_rows.append(padded)
                        else:
                            active_truncated = True

                data_col_indices = list(range(1, len(headers))) if len(headers) > 1 else [0]
                empty_indices = [i for i in data_col_indices if i < len(col_meaningful) and col_meaningful[i] == 0]
                meaningful_count = len(data_col_indices) - len(empty_indices)
                if data_rows == 0 or meaningful_count <= 0:
                    st_status = "empty"
                elif empty_indices:
                    st_status = "partial"
                else:
                    st_status = "ok"

                sheets_meta.append({
                    "name": sname,
                    "status": st_status,
                    "rows": data_rows,
                    "empty_cols": [headers[i] for i in empty_indices if i < len(headers)],
                })
                if is_active:
                    active_headers = headers
                    active_rows = preview_rows
                    active_empty_cols = empty_indices
                    active_total_rows = data_rows

            return {
                "ok": True,
                "kind": "table",
                "file_name": p.name,
                "active_sheet": active_name,
                "sheets": sheets_meta,
                "headers": active_headers,
                "rows": active_rows,
                "empty_col_indices": active_empty_cols,
                "total_rows": active_total_rows,
                "truncated": active_truncated,
            }
        finally:
            wb.close()

    if ext == ".csv":
        raw_text = ""
        for enc in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                raw_text = p.read_text(encoding=enc)
                break
            except UnicodeDecodeError:
                continue
        lines = raw_text.splitlines()
        parsed = list(csv.reader(lines[: max_rows + 50]))
        if not parsed:
            return {"ok": True, "kind": "table", "file_name": p.name, "active_sheet": p.name, "sheets": [{"name": p.name, "status": "empty", "rows": 0, "empty_cols": []}], "headers": [], "rows": [], "empty_col_indices": [], "total_rows": 0, "truncated": False}
        headers = [(c.strip() or f"列{i + 1}") for i, c in enumerate(parsed[0][:max_cols])]
        data_rows = [[c.strip() for c in r[:max_cols]] for r in parsed[1:] if any(c.strip() for c in r)]
        data_col_indices = list(range(1, len(headers))) if len(headers) > 1 else [0]
        empty_indices = [
            i for i in data_col_indices
            if not any(i < len(r) and _is_meaningful_cell(r[i]) for r in data_rows)
        ]
        st_status = "empty" if (not data_rows or len(empty_indices) == len(data_col_indices)) else ("partial" if empty_indices else "ok")
        padded_rows = [r + [""] * max(0, len(headers) - len(r)) for r in data_rows[:max_rows]]
        return {
            "ok": True,
            "kind": "table",
            "file_name": p.name,
            "active_sheet": p.name,
            "sheets": [{"name": p.name, "status": st_status, "rows": len(data_rows), "empty_cols": [headers[i] for i in empty_indices]}],
            "headers": headers,
            "rows": padded_rows,
            "empty_col_indices": empty_indices,
            "total_rows": max(len(data_rows), max(0, len(lines) - 1)),
            "truncated": len(lines) - 1 > max_rows,
        }

    return {
        "ok": True,
        "kind": "binary",
        "file_name": p.name,
        "active_sheet": "",
        "sheets": [],
        "headers": [],
        "rows": [],
        "empty_col_indices": [],
        "total_rows": 0,
        "truncated": False,
        "note": f"{ext.upper().lstrip('.')} 文件请点击下方「用本机软件打开」直接查看",
    }


MIN_OVERVIEW_DATE = date(2000, 1, 1)
MIN_OVERVIEW_MONTH = "2000-01"


def _build_month_list(start_ym: str, end_ym: str) -> list[str]:
    sy, sm = int(start_ym[:4]), int(start_ym[5:7])
    ey, em = int(end_ym[:4]), int(end_ym[5:7])
    if (ey, em) < (sy, sm):
        sy, sm, ey, em = ey, em, sy, sm
    if (sy, sm) < (2000, 1):
        sy, sm = 2000, 1
    if (ey, em) < (2000, 1):
        ey, em = 2000, 1
    out: list[str] = []
    y, m = sy, sm
    guard = 0
    while (y, m) <= (ey, em) and guard < 600:
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1
        guard += 1
    return out


def build_overview_matrix(
    state_store: Any,
    *,
    default_download_dir: str = "",
    start_date: date,
    end_date: date,
    month_start: str = "",
    month_end: str = "",
    today: date | None = None,
) -> dict[str, Any]:
    """构建数据总览热力矩阵（日度支持 D+1/D+2 与横向无感懒加载，月度按年/月方格返回）。"""
    today = today or date.today()
    if end_date < start_date:
        start_date, end_date = end_date, start_date
    if start_date < MIN_OVERVIEW_DATE:
        start_date = MIN_OVERVIEW_DATE
    if end_date < MIN_OVERVIEW_DATE:
        end_date = MIN_OVERVIEW_DATE
    total_days = min(400, (end_date - start_date).days + 1)
    dates = [(start_date + timedelta(days=i)).isoformat() for i in range(total_days)]

    start_ym = start_date.strftime("%Y-%m")
    end_ym = end_date.strftime("%Y-%m")
    default_m_start = min(f"{today.year - 1:04d}-01", start_ym)
    default_m_end = max(f"{today.year + 1:04d}-12", end_ym)
    m_start = max(MIN_OVERVIEW_MONTH, month_start or default_m_start)
    m_end = max(m_start, month_end or default_m_end)
    months = _build_month_list(m_start, m_end)

    # 读取场站配置、任务配置、工作流默认窗口
    raw_stations = ""
    getter = getattr(state_store, "get_setting", None)
    if callable(getter):
        raw_stations = str(getter("stationProfiles") or "")
        configured_dl = str(getter("downloadDir") or "").strip()
    else:
        configured_dl = ""
    dl_root = configured_dl or default_download_dir

    try:
        stations = parse_station_profiles(raw_stations)
    except Exception:
        stations = []

    task_configs = state_store.list_task_configs() if hasattr(state_store, "list_task_configs") else []
    wf_rows = state_store.list_workflow_configs() if hasattr(state_store, "list_workflow_configs") else []
    wf_map: dict[str, dict[str, Any]] = {}
    import yaml

    wf_labels: dict[str, str] = {}
    wf_outputs: dict[str, list[OutputSpec]] = {}
    for row in wf_rows:
        wid = str(row.get("id") or "").strip()
        name = str(row.get("name") or "").strip()
        if not wid and not name:
            continue
        try:
            cfg = yaml.safe_load(row.get("yaml_text") or "") or {}
        except Exception:
            cfg = {}
        prof = read_date_profile(cfg)
        specs = workflow_outputs(cfg, wid or name) if isinstance(cfg, dict) and cfg else []
        if wid:
            wf_map[wid] = prof
            wf_labels[wid] = name or wid
            if specs:
                wf_outputs[wid] = specs
        if name:
            wf_map[name] = prof
            wf_labels.setdefault(name, name)
            if specs:
                wf_outputs.setdefault(name, specs)

    # 汇总公有指标与私有指标（分别记录各指标的水位偏移 window_end）
    pub_indicators: dict[str, dict[str, Any]] = {}
    pri_indicators: dict[str, dict[str, Any]] = {}
    roots: list[Path] = []
    if dl_root:
        roots.append(Path(dl_root))

    pub_retention_days = 30
    pri_retention_days = 60
    # 只要存在系统内置「公有 / 私有」任务，数据总览严格以这两条内置任务为唯一真相源，
    # 避免停用或历史自定义任务把公有指标（如运行日报、交易日历）串到各场站下展示。
    # 个人单机模式下用户自建手动任务可能指定了自定义下载目录，额外把这些目录纳入本地文件扫描，
    # 保证个人手动下载的产物同样能在总览里显示（但不污染公共/私有指标归属）。
    from spider_gd.core.capabilities import is_personal_mode

    if is_personal_mode(state_store):
        for t in task_configs:
            t_dir = str(t.get("download_dir") or "").strip()
            if t_dir:
                roots.append(Path(t_dir))

    builtin_tasks = [
        t for t in task_configs
        if str(t.get("builtin_role") or "").strip().lower() in ("public", "private")
        or str(t.get("id") or "").strip() in ("builtin_public", "builtin_private")
    ]
    if builtin_tasks:
        effective_tasks = builtin_tasks
    else:
        enabled_tasks = [t for t in task_configs if t.get("enabled", True)]
        effective_tasks = enabled_tasks or list(task_configs)

    for task in effective_tasks:
        custom_dir = str(task.get("download_dir") or "").strip()
        if custom_dir:
            roots.append(Path(custom_dir))
        mode = configured_station_mode(task)
        ukey_ids = configured_ukey_ids(task)
        builtin_role = str(task.get("builtin_role") or "").strip().lower()
        task_id_str = str(task.get("id") or "").strip()
        if builtin_role == "public" or task_id_str == "builtin_public":
            is_public = True
            if int(task.get("retention_days") or 0) > 0:
                pub_retention_days = int(task["retention_days"])
        elif builtin_role == "private" or task_id_str == "builtin_private":
            is_public = False
            if int(task.get("retention_days") or 0) > 0:
                pri_retention_days = int(task["retention_days"])
        else:
            is_public = mode == "any_one" or ("公有" in str(task.get("name") or "")) or (not ukey_ids and not stations)
        windows = normalize_indicator_windows(task.get("indicator_windows"))
        target_bucket = pub_indicators if is_public else pri_indicators

        for ind in task.get("indicators") or []:
            ind_name = str(ind).strip()
            if not ind_name:
                continue
            prof = wf_map.get(ind_name) or {"kind": "day", "start": -1, "end": -1}
            win = windows.get(ind_name)
            lag_end = int(win[1]) if win else int(prof.get("end", -1))
            date_kind = str(prof.get("kind") or "day")
            display_name = wf_labels.get(ind_name) or ind_name
            target_bucket[ind_name] = {
                "id": ind_name,
                "name": display_name,
                "lag": lag_end,
                "date_kind": date_kind,
                "task_id": str(task.get("id") or ""),
                "task_name": str(task.get("name") or ""),
            }

    indexed = _scan_download_roots(roots)

    from spider_gd.core.runtime_ops import load_runtime_ops_config

    ops_cfg = load_runtime_ops_config(state_store)
    alias_map = ops_cfg.indicator_file_aliases
    completeness_rules = load_completeness_rules(state_store)

    cooldown_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    if state_store is not None and hasattr(state_store, "list_gap_cooldowns"):
        try:
            for cd in state_store.list_gap_cooldowns():
                cooldown_map[(cd["scope_id"], cd["indicator_id"], cd["period"])] = cd
        except Exception:
            cooldown_map = {}
    now_iso = datetime.now().isoformat(timespec="seconds")

    def _aliases_for(ind_obj: dict[str, Any]) -> list[str]:
        out: list[str] = []
        for k in (ind_obj.get("id", ""), ind_obj.get("name", "")):
            if k and k in alias_map:
                out.extend(alias_map[k])
        return out

    def _apply_cooldown(sid_key: str, ind_obj: dict[str, Any], period_key: str, cell: dict[str, Any]) -> dict[str, Any]:
        cd = (
            cooldown_map.get((sid_key, ind_obj["id"], period_key))
            or cooldown_map.get((sid_key, ind_obj["name"], period_key))
        )
        if cell.get("status") == "ok":
            # 磁盘为唯一真相源：手工拷入或补采到有效文件后自动清除过期冷却
            if cd is not None and state_store is not None and hasattr(state_store, "clear_gap_cooldown"):
                try:
                    state_store.clear_gap_cooldown(cd["scope_id"], cd["indicator_id"], period_key)
                except Exception:
                    pass
            return cell
        if cd is None:
            return cell
        cd_until = str(cd.get("cooldown_until") or "")
        in_cooldown = bool(cd_until and cd_until > now_iso)
        cd_meta = {
            "scope_id": cd["scope_id"],
            "indicator_id": cd["indicator_id"],
            "period": period_key,
            "kind": cd.get("kind", "no_data"),
            "attempts": cd.get("attempts", 1),
            "confirmed": bool(cd.get("confirmed")),
            "cooldown_until": cd_until,
            "active": in_cooldown,
            "reason": cd.get("reason", ""),
        }
        if cd.get("confirmed") and cell.get("status") in ("miss", "empty"):
            return {
                **cell,
                "status": "no_data",
                "summary": f"已确认无数据（连续 {cd.get('attempts', 1)} 次无数据/空表，已停止自动重试）",
                "cooldown": cd_meta,
            }
        return {**cell, "cooldown": cd_meta}

    scopes: list[dict[str, Any]] = []
    if pub_indicators:
        scopes.append({"id": "public", "name": "公有数据", "kind": "public", "retention_days": pub_retention_days})
    if pri_indicators:
        if stations:
            for idx, st in enumerate(stations, start=1):
                scopes.append({
                    "id": st.id,
                    "name": st.name,
                    "ssid": st.wifi_ssid,
                    "slot": idx,
                    "kind": "private",
                    "retention_days": pri_retention_days,
                })
        else:
            scopes.append({"id": "private_default", "name": "私有数据", "kind": "private", "retention_days": pri_retention_days})

    private_station_dirs: frozenset[str] = frozenset(
        tok
        for st in stations
        for tok in (
            str(getattr(st, "name", "") or "").strip().lower(),
            str(getattr(st, "wifi_ssid", "") or "").strip().lower(),
        )
        if tok
    )

    matrix_scopes: dict[str, dict[str, Any]] = {}
    for sc in scopes:
        sid = sc["id"]
        is_pub = sc["kind"] == "public"
        ind_list = list((pub_indicators if is_pub else pri_indicators).values())
        st_tokens: list[str] = []
        if not is_pub and sid != "private_default":
            st_tokens = [t.lower() for t in (sc.get("name", ""), sc.get("ssid", "")) if t]

        rows_out: list[dict[str, Any]] = []
        for ind in ind_list:
            lag = int(ind["lag"])
            date_kind = str(ind["date_kind"])
            ind_aliases = _aliases_for(ind)
            ind_rule = resolve_indicator_rule(completeness_rules, ind["id"], ind["name"])
            ind_specs = wf_outputs.get(ind["id"]) or wf_outputs.get(ind["name"]) or []
            is_multi_output = len(ind_specs) > 1
            scope_kind = str(sc.get("kind") or "")
            cells: dict[str, dict[str, Any]] = {}
            if date_kind == "month":
                cutoff_ym = _shift_month(today, lag)
                for mk in months:
                    ym = (int(mk[:4]), int(mk[5:7]))
                    if ym > cutoff_ym:
                        cells[mk] = {"status": "future"}
                        continue
                    cell_val: dict[str, Any] | None = None
                    if is_multi_output:
                        cell_val = _evaluate_multi_output_cell(
                            indexed,
                            ind=ind,
                            specs=ind_specs,
                            target_date=f"{mk}-01",
                            date_kind="month",
                            station_tokens=st_tokens,
                            scope_kind=scope_kind,
                            private_station_dirs=private_station_dirs,
                            today=today,
                            state_store=state_store,
                            completeness_rules=completeness_rules,
                        )
                    if cell_val is None:
                        matched = _match_file(
                            indexed,
                            indicator=ind["name"],
                            target_date=f"{mk}-01",
                            date_kind="month",
                            station_tokens=st_tokens,
                            extra_aliases=ind_aliases,
                            scope_kind=scope_kind,
                            private_station_dirs=private_station_dirs,
                        )
                        if matched is None and ind["id"] != ind["name"]:
                            matched = _match_file(
                                indexed,
                                indicator=ind["id"],
                                target_date=f"{mk}-01",
                                date_kind="month",
                                station_tokens=st_tokens,
                                extra_aliases=ind_aliases,
                                scope_kind=scope_kind,
                                private_station_dirs=private_station_dirs,
                            )
                        if matched is None:
                            cell_val = {
                                "status": "miss",
                                "summary": "已过月度水位截止，本地无该月文件",
                                "inspect": [{"sheet": ind["name"], "status": "miss", "detail": f"本地未找到 {mk} 月度文件"}],
                            }
                        else:
                            cell_val = inspect_file_completeness(
                                matched.path,
                                today=today,
                                state_store=state_store,
                                rule=ind_rule,
                            )
                    cells[mk] = _apply_cooldown(sid, ind, mk, cell_val)
            else:
                cutoff_date = today + timedelta(days=lag)
                for d_str in dates:
                    cur_d = date.fromisoformat(d_str)
                    if cur_d > cutoff_date:
                        cells[d_str] = {"status": "future"}
                        continue
                    cell_val = None
                    if is_multi_output:
                        cell_val = _evaluate_multi_output_cell(
                            indexed,
                            ind=ind,
                            specs=ind_specs,
                            target_date=d_str,
                            date_kind=date_kind,
                            station_tokens=st_tokens,
                            scope_kind=scope_kind,
                            private_station_dirs=private_station_dirs,
                            today=today,
                            state_store=state_store,
                            completeness_rules=completeness_rules,
                        )
                    if cell_val is None:
                        matched = _match_file(
                            indexed,
                            indicator=ind["name"],
                            target_date=d_str,
                            date_kind=date_kind,
                            station_tokens=st_tokens,
                            extra_aliases=ind_aliases,
                            scope_kind=scope_kind,
                            private_station_dirs=private_station_dirs,
                        )
                        if matched is None and ind["id"] != ind["name"]:
                            matched = _match_file(
                                indexed,
                                indicator=ind["id"],
                                target_date=d_str,
                                date_kind=date_kind,
                                station_tokens=st_tokens,
                                extra_aliases=ind_aliases,
                                scope_kind=scope_kind,
                                private_station_dirs=private_station_dirs,
                            )
                        if matched is None:
                            cell_val = {
                                "status": "miss",
                                "summary": "已过水位截止，本地无该日文件",
                                "inspect": [{"sheet": ind["name"], "status": "miss", "detail": "本地未找到对应日期文件"}],
                            }
                        else:
                            cell_val = inspect_file_completeness(
                                matched.path,
                                today=today,
                                state_store=state_store,
                                rule=ind_rule,
                            )
                    cells[d_str] = _apply_cooldown(sid, ind, d_str, cell_val)
            rows_out.append({
                "id": ind["id"],
                "name": ind["name"],
                "lag": lag,
                "date_kind": date_kind,
                "task_id": ind["task_id"],
                "has_completeness_rule": bool(ind_rule),
                "cells": cells,
            })
        # 首页矩阵按维度顺序排列：日 → 周 → 月 → 年（同维度保持原配置顺序）
        _dim_order = {"day": 0, "week": 1, "month": 2, "year": 3}
        rows_out.sort(key=lambda item: _dim_order.get(str(item.get("date_kind") or "day").lower(), 4))
        matrix_scopes[sid] = {"rows": rows_out}

    return {
        "today": today.isoformat(),
        "start": dates[0],
        "end": dates[-1],
        "dates": dates,
        "months": months,
        "has_real_config": bool(scopes),
        "download_dir": dl_root,
        "scopes": scopes,
        "data": matrix_scopes,
    }


def preview_stock_scan(
    state_store: Any,
    *,
    default_download_dir: str = "",
    days: int = 90,
    today: date | None = None,
) -> dict[str, Any]:
    """存量历史数据预检：扫描本地下载目录，报告已匹配完整/待重采损坏/未识别命名文件。"""
    today = today or date.today()
    days = max(7, min(365, int(days or 90)))
    start_d = today - timedelta(days=days - 1)
    end_d = today + timedelta(days=2)
    matrix = build_overview_matrix(
        state_store,
        default_download_dir=default_download_dir,
        start_date=start_d,
        end_date=end_d,
        today=today,
    )
    dl_root = matrix.get("download_dir") or default_download_dir
    roots = [Path(dl_root)] if dl_root else []
    indexed = _scan_download_roots(roots)

    matched_paths: dict[str, dict[str, Any]] = {}
    for sc in matrix.get("scopes") or []:
        sid = sc["id"]
        sname = sc["name"]
        for row in (matrix.get("data") or {}).get(sid, {}).get("rows") or []:
            for period, cell in (row.get("cells") or {}).items():
                raw_paths: list[str] = []
                if isinstance(cell.get("files"), list):
                    raw_paths.extend(str(p or "").strip() for p in cell["files"] if str(p or "").strip())
                fp = str(cell.get("file_path") or "").strip()
                if fp and fp not in raw_paths:
                    raw_paths.append(fp)
                for p_str in raw_paths:
                    matched_paths[str(Path(p_str).resolve())] = {
                        "scope": sname,
                        "indicator": row["name"],
                        "period": period,
                        "status": cell.get("status", ""),
                        "summary": cell.get("summary", ""),
                        "file_name": Path(p_str).name,
                        "file_path": p_str,
                    }

    matched_ok: list[dict[str, Any]] = []
    matched_bad: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []
    for f in indexed:
        resolved = str(f.path.resolve())
        info = matched_paths.get(resolved)
        if info:
            if info["status"] == "ok":
                matched_ok.append(info)
            else:
                matched_bad.append(info)
        else:
            reason = "文件名/路径缺少 YYYY-MM-DD 或 YYYY-MM 日期" if (not f.date_str and not f.month_str) else "未命中任何已配置指标名称或别名（或私有文件缺少场站目录名）"
            unmatched.append({
                "file_name": f.path.name,
                "rel_path": f.rel_norm,
                "date": f.date_str or f.month_str,
                "size": f.size,
                "reason": reason,
            })

    return {
        "download_dir": dl_root,
        "scan_days": days,
        "total_files": len(indexed),
        "matched_ok_count": len(matched_ok),
        "matched_bad_count": len(matched_bad),
        "unmatched_count": len(unmatched),
        "matched_bad_sample": matched_bad[:50],
        "unmatched_sample": unmatched[:50],
    }


def _parse_pack_item_date(raw_date: str) -> date:
    text = str(raw_date or "").strip()
    if len(text) >= 10:
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            pass
    if len(text) == 7 and text[4] == "-":
        try:
            return date.fromisoformat(f"{text}-01")
        except ValueError:
            pass
    return date.today()


def _resolve_pack_entries(
    items: list[dict[str, Any]],
    *,
    layout: str = "station_indicator",
    download_root: str | Path = "",
    custom_structure: str = "",
) -> tuple[list[tuple[Path, str]], list[str], str]:
    """把总览框选项展开为去重且无重名冲突的 ``(源文件, 归档相对路径)`` 列表。

    支持多产物格子（``files`` 列表），以及多种内置导出目录结构与自定义 YAML 结构树。
    """
    dl_root_resolved: Path | None = None
    if str(download_root or "").strip():
        try:
            dl_root_resolved = Path(download_root).resolve()
        except OSError:
            dl_root_resolved = None

    layout_key = str(layout or "station_indicator").strip() or "station_indicator"
    struct_text = str(custom_structure or "").strip()
    struct_cache: dict[tuple[str, date], dict[str, list[str]]] = {}
    known_inds: list[str] = []
    if layout_key == "custom_structure":
        if not struct_text:
            return [], [], "自定义结构为空，请先编排导出目录结构"
        seen_ind: set[str] = set()
        for row in items:
            for cand in (row.get("indicator_id"), row.get("indicator")):
                c = str(cand or "").strip()
                if c and c not in seen_ind:
                    seen_ind.add(c)
                    known_inds.append(c)

    def _custom_folder_segments(row: dict[str, Any], src: Path, owner: str, day_raw: str) -> tuple[list[str] | None, str]:
        from spider_gd.core.path_structure import resolve_structure

        when_d = _parse_pack_item_date(day_raw)
        cache_key = (owner, when_d)
        if cache_key not in struct_cache:
            try:
                res = resolve_structure(
                    struct_text,
                    known_inds or [str(row.get("indicator") or "指标").strip() or "指标"],
                    when=when_d,
                    station=owner,
                )
            except ValueError as exc:
                return None, str(exc)
            struct_cache[cache_key] = res.assignments
        assigns = struct_cache[cache_key]
        ind_candidates = [
            str(row.get("indicator_id") or "").strip(),
            str(row.get("indicator") or "").strip(),
        ]
        for ind_k in ind_candidates:
            if not ind_k:
                continue
            exact = assigns.get(f"{ind_k}::")
            if exact:
                return list(exact), ""
            # 多产物：按源文件父目录或文件名优先匹配对应子输出标签，否则取该指标第一项
            prefix = f"{ind_k}::"
            sub_matches = [(k[len(prefix):], segs) for k, segs in assigns.items() if k.startswith(prefix)]
            if sub_matches:
                src_norm = str(src).lower()
                for out_k, segs in sub_matches:
                    if out_k and _sanitize_output_folder_norm(out_k) in src_norm:
                        return list(segs), ""
                return list(sub_matches[0][1]), ""
        return None, ""

    raw_valid: list[tuple[Path, str]] = []
    missing: list[str] = []
    seen_src_keys: set[tuple[str, str]] = set()

    for row in items:
        cand_paths: list[str] = []
        raw_files = row.get("files")
        if isinstance(raw_files, list):
            for fp in raw_files:
                s = str(fp or "").strip()
                if s and s not in cand_paths:
                    cand_paths.append(s)
        fp_single = str(row.get("file_path") or "").strip()
        if fp_single and fp_single not in cand_paths:
            cand_paths.append(fp_single)

        if not cand_paths:
            missing.append(f"{row.get('owner', '')} {row.get('indicator', '')} {row.get('date', '')}".strip())
            continue

        owner = sanitize_segment(str(row.get("owner") or "公有数据"), "数据")
        indicator = sanitize_segment(str(row.get("indicator") or "指标"), "指标")
        day_raw = str(row.get("date") or "").strip()
        day_str = sanitize_segment(day_raw, "未分类")
        ym_compact = (
            day_raw[:7].replace("-", "")
            if len(day_raw) >= 7 and day_raw[:4].isdigit() and day_raw[4] == "-"
            else ""
        )
        is_month_item = len(day_raw) == 7

        for raw_path in cand_paths:
            src = Path(raw_path)
            if not src.exists() or not src.is_file():
                missing.append(src.name or raw_path)
                continue
            try:
                src_res = src.resolve()
            except OSError:
                src_res = src
            dedup_key = (str(src_res), owner)
            if dedup_key in seen_src_keys:
                continue
            seen_src_keys.add(dedup_key)

            if layout_key == "original":
                arc = ""
                if dl_root_resolved is not None:
                    try:
                        arc = src_res.relative_to(dl_root_resolved).as_posix()
                    except ValueError:
                        arc = ""
                if not arc:
                    arc = f"{owner}/{indicator}/{src.name}"
            elif layout_key == "station_date":
                arc = f"{owner}/{day_str}/{src.name}"
            elif layout_key == "date_station":
                arc = f"{day_str}/{owner}/{src.name}"
            elif layout_key == "indicator_station":
                arc = f"{indicator}/{owner}/{src.name}"
            elif layout_key == "station_indicator_month":
                arc = (
                    f"{owner}/{indicator}/{ym_compact}/{src.name}"
                    if (ym_compact and not is_month_item)
                    else f"{owner}/{indicator}/{src.name}"
                )
            elif layout_key == "flat":
                arc = src.name
            elif layout_key == "custom_structure":
                segs, err = _custom_folder_segments(row, src, owner, day_raw)
                if err:
                    return [], missing, err
                if segs:
                    arc = "/".join([*segs, src.name])
                else:
                    arc = f"{owner}/{indicator}/{src.name}"
            else:
                arc = f"{owner}/{indicator}/{src.name}"
            raw_valid.append((src, arc.replace("\\", "/").lstrip("/")))

    used_names: set[str] = set()
    final_valid: list[tuple[Path, str]] = []
    for src, arc in raw_valid:
        arc_name = arc
        suffix_n = 1
        while arc_name in used_names:
            p = Path(arc)
            arc_name = str(p.with_name(f"{p.stem}_{suffix_n}{p.suffix}")).replace("\\", "/")
            suffix_n += 1
        used_names.add(arc_name)
        final_valid.append((src, arc_name))

    return final_valid, missing, ""


def preview_pack_overview_layout(
    items: list[dict[str, Any]],
    *,
    layout: str = "original",
    download_root: str | Path = "",
    custom_structure: str = "",
) -> dict[str, Any]:
    """预览打包/导出目录树（与实际导出共用同一路径计算，保证所见即所得）。"""
    valid, missing, error = _resolve_pack_entries(
        items,
        layout=layout,
        download_root=download_root,
        custom_structure=custom_structure,
    )
    if error:
        return {
            "ok": False,
            "error": error,
            "layout": layout,
            "total_files": 0,
            "total_size": 0,
            "missing_count": len(missing),
            "tree": [],
            "sample_paths": [],
        }

    root_node: dict[str, Any] = {"dirs": {}, "files": []}
    total_size = 0
    for src, arc in valid:
        try:
            sz = src.stat().st_size
        except OSError:
            sz = 0
        total_size += sz
        parts = [p for p in arc.split("/") if p]
        cur = root_node
        for seg in parts[:-1]:
            cur = cur["dirs"].setdefault(seg, {"dirs": {}, "files": []})
        cur["files"].append({"name": parts[-1] if parts else src.name, "path": arc, "size": sz})

    def _to_tree(node: dict[str, Any], prefix: str = "") -> tuple[list[dict[str, Any]], int]:
        children: list[dict[str, Any]] = []
        count = 0
        for dname in sorted(node["dirs"].keys()):
            sub_prefix = f"{prefix}/{dname}" if prefix else dname
            sub_children, sub_count = _to_tree(node["dirs"][dname], sub_prefix)
            count += sub_count
            children.append({
                "name": dname,
                "path": sub_prefix,
                "kind": "dir",
                "file_count": sub_count,
                "children": sub_children,
            })
        for fitem in sorted(node["files"], key=lambda x: x["name"]):
            count += 1
            children.append({
                "name": fitem["name"],
                "path": fitem["path"],
                "kind": "file",
                "size": fitem["size"],
            })
        return children, count

    tree, _ = _to_tree(root_node)
    return {
        "ok": True,
        "error": "",
        "layout": layout,
        "total_files": len(valid),
        "total_size": total_size,
        "missing_count": len(missing),
        "tree": tree,
        "sample_paths": [arc for _, arc in valid[:80]],
    }


def iter_pack_overview_files(
    items: list[dict[str, Any]],
    *,
    target_path: str | Path,
    mode: str = "zip",
    layout: str = "station_indicator",
    filename: str = "",
    download_root: str | Path = "",
    custom_structure: str = "",
):
    """按文件逐个产出打包/复制进度事件，最终产出 done 汇总结果。"""
    dest = Path(target_path)
    valid, missing, err = _resolve_pack_entries(
        items,
        layout=layout,
        download_root=download_root,
        custom_structure=custom_structure,
    )
    if err:
        yield {
            "event": "done",
            "ok": False,
            "count": 0,
            "missing": missing,
            "output": "",
            "error": err,
        }
        return

    if not valid:
        yield {
            "event": "done",
            "ok": False,
            "count": 0,
            "missing": missing,
            "output": "",
            "error": "所选格子里没有可导出的本地文件",
        }
        return

    total = len(valid)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    yield {"event": "start", "total": total}

    if mode == "folder":
        out_dir = dest / sanitize_segment(filename, f"电力数据取数包_{ts}") if filename else dest
        out_dir.mkdir(parents=True, exist_ok=True)
        for idx, (src, arc) in enumerate(valid, start=1):
            out_file = out_dir / arc
            out_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out_file)
            yield {
                "event": "progress",
                "done": idx,
                "total": total,
                "percent": round(idx * 100 / total),
                "current_file": src.name,
            }
        yield {
            "event": "done",
            "ok": True,
            "count": total,
            "missing": missing,
            "output": str(out_dir),
            "error": "",
        }
        return

    if dest.suffix.lower() != ".zip":
        zip_name = filename or f"电力数据取数包_{ts}.zip"
        if not zip_name.lower().endswith(".zip"):
            zip_name = f"{zip_name}.zip"
        dest.mkdir(parents=True, exist_ok=True)
        zip_path = dest / zip_name
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        zip_path = dest

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, (src, arc) in enumerate(valid, start=1):
            zf.write(src, arcname=arc)
            yield {
                "event": "progress",
                "done": idx,
                "total": total,
                "percent": round(idx * 100 / total),
                "current_file": src.name,
            }

    yield {
        "event": "done",
        "ok": True,
        "count": total,
        "missing": missing,
        "output": str(zip_path),
        "error": "",
    }


def find_latest_indicator_excel(
    state_store: Any,
    indicator_id: str,
    indicator_name: str = "",
    *,
    default_download_dir: str = "",
) -> Path | None:
    """在本地下载目录中查找指定指标最新的一份 .xlsx 文件，用于体检规则弹窗一键自动加载样本。"""
    from spider_gd.core.runtime_ops import load_runtime_ops_config

    roots: list[Path] = []
    getter = getattr(state_store, "get_setting", None)
    configured_dl = str(getter("downloadDir") or "").strip() if callable(getter) else ""
    dl_root = configured_dl or default_download_dir
    if dl_root:
        roots.append(Path(dl_root))
    task_configs = state_store.list_task_configs() if hasattr(state_store, "list_task_configs") else []
    for task in task_configs:
        custom_dir = str(task.get("download_dir") or "").strip()
        if custom_dir:
            roots.append(Path(custom_dir))

    indexed = [f for f in _scan_download_roots(roots) if f.path.suffix.lower() == ".xlsx"]
    if not indexed:
        return None

    ops_cfg = load_runtime_ops_config(state_store)
    alias_map = ops_cfg.indicator_file_aliases
    extra_aliases: list[str] = []
    for k in (indicator_id, indicator_name):
        if k and k in alias_map:
            extra_aliases.extend(alias_map[k])

    kws: list[str] = []
    output_folders: set[str] = set()
    for cand in (indicator_name, indicator_id):
        if cand:
            for kw in _indicator_keywords(cand, extra_aliases=extra_aliases):
                if kw not in kws:
                    kws.append(kw)
    # 兼容多输出拆分后的独立子目录（如 现货交易-完整采集 -> 市场用电信息 / 信息披露查询实际信息）
    if state_store is not None and hasattr(state_store, "get_workflow_config"):
        import yaml

        wf_row = state_store.get_workflow_config(indicator_id) or (
            state_store.get_workflow_config(indicator_name) if indicator_name else None
        )
        if wf_row and wf_row.get("yaml_text"):
            try:
                wf_cfg = yaml.safe_load(wf_row["yaml_text"]) or {}
            except Exception:
                wf_cfg = {}
            for spec in workflow_outputs(wf_cfg, indicator_id or indicator_name):
                folder_norm, tokens = _output_spec_tokens(spec)
                if folder_norm:
                    output_folders.add(folder_norm)
                for tok in tokens:
                    if tok not in kws:
                        kws.append(tok)
    if not kws and not output_folders:
        return None

    best: tuple[int, float, Path] | None = None
    for f in indexed:
        score = 0
        rel_parts = [p for p in re.split(r"[\\/]+", f.rel_norm) if p]
        for folder in output_folders:
            if folder in rel_parts[:-1]:
                score += 50 + len(folder)
        for kw in kws:
            if kw in f.name_norm:
                score += 10 + len(kw)
            elif kw in f.rel_norm:
                score += 4 + len(kw)
        if score <= 0:
            continue
        rank = (score, f.mtime, f.path)
        if best is None or (rank[0], rank[1]) > (best[0], best[1]):
            best = rank
    return best[2] if best else None


def pack_overview_files(
    items: list[dict[str, Any]],
    *,
    target_path: str | Path,
    mode: str = "zip",
    layout: str = "station_indicator",
    filename: str = "",
    download_root: str | Path = "",
    custom_structure: str = "",
) -> dict[str, Any]:
    """将框选的本地最新文件打包为 ZIP 或导出到目标文件夹。"""
    last: dict[str, Any] = {"ok": False, "count": 0, "missing": [], "output": "", "error": "打包未产出结果"}
    for ev in iter_pack_overview_files(
        items,
        target_path=target_path,
        mode=mode,
        layout=layout,
        filename=filename,
        download_root=download_root,
        custom_structure=custom_structure,
    ):
        if ev.get("event") == "done":
            last = {k: v for k, v in ev.items() if k != "event"}
    return last
