"""一键灌入本地演练配置与数据总览示例文件（面向 macOS / Windows 本机全链路测试）。

用法：
    .venv/bin/python tools/seed_local_demo.py
    .venv/bin/python tools/seed_local_demo.py --port 8801 --mock-port 8000

效果：
1. 自动探测正在运行的 spider 后端端口（默认读取桌面端 backend-port.json），通过标准 HTTP API 写入：
   - 站点地址指向本地 mock_site（http://127.0.0.1:8000/mock/portal/login），自动启用纯软件虚拟硬件模式；
   - 6 座模拟场站（阳江明阳风电 / 阳西光伏 / 韶关浈江 / 蕴阳海风场 / 惠州平海 / 湛江徐闻，对应 PIN 111111–666666）；
   - 虚拟 WifiRack 工作台地址（http://127.0.0.1:8000/mock/workbench）；
   - 4 条即用演练工作流（多场站登录、公有市场披露 Excel、场站私有结算单 Excel、演练运行日报 PDF）；
   - 内置「公有 / 私有」任务自动绑定上述工作流与 6 座场站；
   - 本地上传配置（指向 http://127.0.0.1:8000/guangdong/data/upload）。
2. 在当前下载目录生成近 14 天的真实可预览 Excel / PDF 测试文件（包含完整到位、部分缺列、空表头、缺失、今日覆盖更新 5 种状态），让「数据总览」首页立即可视、可点击预览、可框选打包 ZIP。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from openpyxl import Workbook

ROOT = Path(__file__).resolve().parent.parent
MOCK_WORKFLOWS_DIR = ROOT / "mock_site" / "workflows"

DEMO_STATIONS: list[dict[str, str]] = [
    {
        "id": "st_a",
        "name": "阳江明阳风电",
        "orgName": "中广核阳江明阳风电有限公司",
        "deviceId": "VIRTUAL-UKEY-01",
        "wifiSsid": "MiFi-阳江明阳",
        "wifiPassword": "",
        "certPassword": "111111",
    },
    {
        "id": "st_b",
        "name": "阳西光伏",
        "orgName": "中广核阳西光伏发电有限公司",
        "deviceId": "VIRTUAL-UKEY-02",
        "wifiSsid": "MiFi-阳西光伏",
        "wifiPassword": "",
        "certPassword": "222222",
    },
    {
        "id": "st_c",
        "name": "韶关浈江",
        "orgName": "中广核韶关浈江新能源有限公司",
        "deviceId": "VIRTUAL-UKEY-03",
        "wifiSsid": "MiFi-韶关浈江",
        "wifiPassword": "",
        "certPassword": "333333",
    },
    {
        "id": "st_d",
        "name": "蕴阳海风场",
        "orgName": "中广核蕴阳海上风电有限公司",
        "deviceId": "VIRTUAL-UKEY-04",
        "wifiSsid": "MiFi-蕴阳海风",
        "wifiPassword": "",
        "certPassword": "444444",
    },
    {
        "id": "st_e",
        "name": "惠州平海",
        "orgName": "中广核惠州平海发电有限公司",
        "deviceId": "VIRTUAL-UKEY-05",
        "wifiSsid": "MiFi-惠州平海",
        "wifiPassword": "",
        "certPassword": "555555",
    },
    {
        "id": "st_f",
        "name": "湛江徐闻",
        "orgName": "中广核湛江徐闻风电有限公司",
        "deviceId": "VIRTUAL-UKEY-06",
        "wifiSsid": "MiFi-湛江徐闻",
        "wifiPassword": "",
        "certPassword": "666666",
    },
]

DEMO_WORKFLOWS = (
    "login_multi_station",
    "public_element_ui",
    "private_element_ui",
    "notice_pdf",
)


def discover_backend_port() -> int:
    candidates = [
        Path.home() / "Library/Application Support/spider-gd-desktop-beta/backend-port.json",
        Path.home() / "Library/Application Support/spider-gd-desktop/backend-port.json",
    ]
    for p in candidates:
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                port = int(data.get("port") or 0)
                if port > 0:
                    return port
            except Exception:
                continue
    return 8765


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_public_xlsx(path: Path, day_str: str, variant: str = "ok") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "日前出清电价"
    ws.append(["时段", "日前统一出清价(元/MWh)", "实时出清价(元/MWh)", "系统负荷预测(MW)", "新能源预测(MW)"])
    if variant != "empty":
        for h in range(1, 25):
            da_price = round(318.5 + (h % 6) * 14.2 + (hash(day_str) % 19), 2)
            rt_price = 0.0 if variant == "partial" else round(da_price + ((h % 3) - 1) * 9.5, 2)
            load_mw = round(58200 + h * 410.0, 1)
            re_mw = round(9400 + (h % 8) * 320.5, 1)
            ws.append([f"{h:02d}:00", da_price, rt_price, load_mw, re_mw])

    ws2 = wb.create_sheet("节点电价汇总")
    ws2.append(["区域", "平均节点电价(元/MWh)", "最高价(元/MWh)", "最低价(元/MWh)"])
    if variant == "ok":
        ws2.append(["珠三角", 362.4, 438.2, 285.1])
        ws2.append(["粤西风电片区", 329.8, 395.0, 241.6])
        ws2.append(["粤东片区", 351.2, 418.7, 269.3])
    wb.save(path)


def _write_private_xlsx(path: Path, station_name: str, day_str: str, variant: str = "ok") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "日清分结算单"
    ws.append(["时段", "场站名称", "实际发电量(MWh)", "中长期合约电量(MWh)", "现货偏差电费(元)"])
    if variant != "empty":
        seed = sum(ord(ch) for ch in station_name) % 37
        for h in range(1, 25):
            gen_mwh = round(42.0 + seed * 0.6 + (h % 7) * 3.8, 2)
            contract_mwh = round(gen_mwh * 0.78, 2)
            fee = 0.0 if variant == "partial" else round((gen_mwh - contract_mwh) * 345.0, 2)
            ws.append([f"{h:02d}:00", station_name, gen_mwh, contract_mwh, fee])
    wb.save(path)


def _write_sample_pdf(path: Path, day_str: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = (
        f"%PDF-1.4\n"
        f"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n"
        f"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n"
        f"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R >>endobj\n"
        f"4 0 obj<< /Length 68 >>stream\n"
        f"BT /F1 14 Tf 72 760 Td (Guangdong Power Market Notice {day_str}) Tj ET\n"
        f"endstream endobj\n"
        f"xref\n0 5\n0000000000 65535 f \n"
        f"trailer<< /Size 5 /Root 1 0 R >>\nstartxref\n280\n%%EOF\n"
    )
    path.write_bytes(body.encode("utf-8"))


def _record_today_overwrite(file_path: Path, today: date) -> None:
    manifest_path = file_path.parent / ".file_versions.json"
    data: dict[str, Any] = {"files": {}}
    if manifest_path.exists():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("files"), dict):
                data = loaded
        except Exception:
            pass
    cur_sha = _sha256_file(file_path)
    prev_sha = hashlib.sha256(f"prev-{file_path.name}-{today.isoformat()}".encode("utf-8")).hexdigest()
    data["files"][file_path.name] = {
        "current_sha256": cur_sha,
        "updated_at": f"{today.isoformat()}T09:15:00",
        "versions": [
            {
                "sha256": prev_sha,
                "saved_at": f"{(today - timedelta(days=1)).isoformat()}T21:30:00",
                "backup_name": f"{file_path.stem}.prev{file_path.suffix}",
            }
        ],
    }
    manifest_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def seed_sample_files(download_dir: Path, today: date) -> dict[str, int]:
    pub_dir = download_dir / "公有数据"
    counts = {"public_xlsx": 0, "public_pdf": 0, "private_xlsx": 0}

    # 近 14 天（D-14 到 D-1）
    for offset in range(1, 15):
        day_str = (today - timedelta(days=offset)).isoformat()
        # 公有市场披露数据：保留 1 天缺失、1 天残缺、1 天空表头、1 天今日覆盖更新，其余全部完整到位
        if offset != 4:
            variant = "partial" if offset == 3 else ("empty" if offset == 7 else "ok")
            pub_file = pub_dir / f"公有市场披露数据（ElementUI日历）_{day_str}.xlsx"
            _write_public_xlsx(pub_file, day_str, variant=variant)
            counts["public_xlsx"] += 1
            if offset == 1:
                _record_today_overwrite(pub_file, today)

        # 运行日报 PDF
        if offset not in (5, 11):
            pdf_file = pub_dir / f"演练运行日报PDF_{day_str}.pdf"
            _write_sample_pdf(pdf_file, day_str)
            counts["public_pdf"] += 1

        # 6 座场站私有结算单
        for st_idx, st in enumerate(DEMO_STATIONS):
            st_dir = download_dir / st["name"]
            # 刻意制造少量不同缺口，便于演示缺口识别与定向补采
            if (offset + st_idx) % 11 == 0:
                continue
            variant = "partial" if (offset == 2 and st_idx == 1) else (
                "empty" if (offset == 6 and st_idx == 2) else "ok"
            )
            pri_file = st_dir / f"场站私有结算单（ElementUI日历）_{day_str}.xlsx"
            _write_private_xlsx(pri_file, st["name"], day_str, variant=variant)
            counts["private_xlsx"] += 1
            if offset == 1 and st_idx == 0:
                _record_today_overwrite(pri_file, today)

    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description="灌入本地演练配置与数据总览示例数据")
    parser.add_argument("--port", type=int, default=0, help="spider 后端端口（默认自动读取桌面端）")
    parser.add_argument("--mock-port", type=int, default=8000, help="本地 mock_site 端口（默认 8000）")
    parser.add_argument("--files-only", action="store_true", help="仅生成本地测试 Excel/PDF 文件，不修改设置与任务")
    args = parser.parse_args()

    port = args.port or discover_backend_port()
    base = f"http://127.0.0.1:{port}"
    mock_base = f"http://127.0.0.1:{args.mock_port}"

    with httpx.Client(base_url=base, timeout=15.0, trust_env=False) as cli:
        # 1. 读取当前设置与下载目录
        cur_settings = cli.get("/api/settings").json().get("settings") or {}
        download_dir = Path(str(cur_settings.get("downloadDir") or (ROOT / "data")))
        download_dir.mkdir(parents=True, exist_ok=True)
        print(f"[1/5] 已连接后端 {base}，下载目录：{download_dir}")

        if not args.files_only:
            # 2. 导入 4 条演练工作流
            imported_wfs: list[str] = []
            for wf_name in DEMO_WORKFLOWS:
                wf_path = MOCK_WORKFLOWS_DIR / f"{wf_name}.yml"
                if not wf_path.exists():
                    continue
                yaml_text = wf_path.read_text(encoding="utf-8").replace(
                    "http://127.0.0.1:8000", mock_base
                )
                r = cli.put(f"/api/workflows/{wf_name}", json={"name": wf_name, "yaml_text": yaml_text})
                r.raise_for_status()
                imported_wfs.append(wf_name)
            print(f"[2/5] 已导入演练工作流：{', '.join(imported_wfs)}")

            # 3. 写入本地模拟站 + 6 座虚拟场站 + 虚拟工作台设置
            new_settings = {
                "siteUrl": f"{mock_base}/mock/portal/login",
                "hardwareMode": "auto",
                "loginMode": "cert",
                "workbenchEnabled": "true",
                "workbenchUrl": f"{mock_base}/mock/workbench",
                "stationProfiles": json.dumps(DEMO_STATIONS, ensure_ascii=False),
                "downloadDir": str(download_dir),
            }
            r = cli.put("/api/settings", json={"settings": new_settings})
            r.raise_for_status()
            print(f"[3/5] 已写入本地演练环境与 {len(DEMO_STATIONS)} 座虚拟场站（PIN 111111–666666）")

            # 4. 绑定内置「公有 / 私有」任务与本地上传配置
            existing_tasks = {t["id"]: t for t in cli.get("/api/task-configs").json() if isinstance(t, dict)}
            pub_task = dict(existing_tasks.get("builtin_public") or {"id": "builtin_public", "name": "公有"})
            pub_task.update({
                "id": "builtin_public",
                "name": pub_task.get("name") or "公有",
                "builtin_role": "public",
                "indicators": ["public_element_ui", "notice_pdf"],
                "station_mode": "any_one",
                "ukey_ids": [st["id"] for st in DEMO_STATIONS],
                "retention_days": 30,
                "enabled": True,
            })
            cli.put("/api/task-configs/builtin_public", json=pub_task).raise_for_status()

            pri_task = dict(existing_tasks.get("builtin_private") or {"id": "builtin_private", "name": "私有"})
            pri_task.update({
                "id": "builtin_private",
                "name": pri_task.get("name") or "私有",
                "builtin_role": "private",
                "indicators": ["private_element_ui"],
                "station_mode": "all",
                "ukey_ids": [st["id"] for st in DEMO_STATIONS],
                "retention_days": 60,
                "enabled": True,
            })
            cli.put("/api/task-configs/builtin_private", json=pri_task).raise_for_status()

            # 若暂无上传配置，顺带补一条本地演练上传目标
            cur_profiles = cli.get("/api/upload-profiles").json().get("profiles") or []
            if not cur_profiles:
                cli.put(
                    "/api/upload-profiles",
                    json={
                        "profiles": [
                            {
                                "id": "local_mock_upload",
                                "name": "本地演练上传接收端",
                                "url": f"{mock_base}/guangdong/data/upload",
                                "fileFieldName": "file",
                                "headers": [],
                                "params": [],
                                "wifiSsid": "",
                                "wifiPassword": "",
                                "wifiPasswordSaved": False,
                                "wifiInterface": "",
                            }
                        ]
                    },
                ).raise_for_status()
            print("[4/5] 已配置内置「公有 / 私有」全量任务与本地上传配置")

        # 5. 生成近 14 天真实 Excel / PDF 文件
        today = date.today()
        counts = seed_sample_files(download_dir, today)
        print(
            f"[5/5] 已生成本地测试数据文件：公有 Excel {counts['public_xlsx']} 份、"
            f"运行日报 PDF {counts['public_pdf']} 份、场站私有 Excel {counts['private_xlsx']} 份"
        )

        # 验证总览矩阵与健康状态
        matrix = cli.get("/api/overview/matrix").json()
        health = cli.get("/api/health").json()
        print(
            f"✓ 数据总览校验：scopes={len(matrix.get('scopes') or [])} "
            f"({', '.join(s['name'] for s in (matrix.get('scopes') or []))})"
        )
        print(
            f"✓ 健康状态校验：overall={health.get('overall')} "
            f"checks={[(c.get('module'), c.get('status') or c.get('level'), c.get('message')) for c in (health.get('checks') or [])]}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
