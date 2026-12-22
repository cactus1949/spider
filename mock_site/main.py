"""Mock 广东电力市场交易系统 (pm.gd.csg.cn) - 客户生产 YML 全路径本地还原站

启动: HOST=0.0.0.0 PORT=18800 python main.py
访问: http://127.0.0.1:18800  (自动跳转 /portal/#/home)
"""
from __future__ import annotations

import asyncio
import io
import json
import random
import secrets
import sys
from datetime import date
from pathlib import Path
from typing import Any

from markupsafe import Markup

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from openpyxl import Workbook
from starlette.middleware.sessions import SessionMiddleware

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"

app = FastAPI(title="Mock 广东电力市场交易系统")
app.add_middleware(SessionMiddleware, secret_key="mock-spider-gd-secret-key", session_cookie="VShPPFZUwMakO")

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


# ---------- 统一入口重定向（只保留新版客户 YML 门户） ---------- #

@app.get("/", response_class=HTMLResponse)
async def index(request: Request) -> Response:
    return RedirectResponse(url="/portal/#/home", status_code=302)


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request) -> Response:
    return RedirectResponse(url="/portal/#/login", status_code=302)


@app.get("/workbench", response_class=HTMLResponse)
async def workbench_redirect(request: Request) -> Response:
    return RedirectResponse(url="/portal/#/powerEnterprise", status_code=302)


@app.get("/console", response_class=HTMLResponse)
async def console_redirect(request: Request) -> Response:
    return RedirectResponse(url="/mock/console", status_code=302)


def ukey_pick_message(name: str, wifi_ssid: str) -> str:
    """生成多 UKey 演练里进入场站后的说明。

    Args:
        name: 选中的场站名称。
        wifi_ssid: 该场站要连接的 WiFi 名称。

    Returns:
        str: 给页面展示的一句话，不含密码。

    Examples:
        >>> ukey_pick_message("阳江明阳海上风电", "YJ-UKEY")
        '已进入场站 阳江明阳海上风电，将连接 WiFi YJ-UKEY'
    """
    return f"已进入场站 {name}，将连接 WiFi {wifi_ssid}"


def _load_station_picker():
    """加载场站选择模块，保证从 mock_site 目录启动时也能找到源码。

    Returns:
        tuple: 异常类型、选择函数、示例场站、公开字段函数。

    Examples:
        >>> error_type, pick, demo, public = _load_station_picker()
        >>> demo()[0].name
        '阳江明阳海上风电'
    """
    src = Path(__file__).resolve().parents[1] / "src"
    src_text = str(src)
    if src.is_dir() and src_text not in sys.path:
        sys.path.insert(0, src_text)
    from spider_gd.core.station_picker import StationPickError, pick_station
    from spider_gd.core.station_profile import demo_station_profiles, public_station

    return StationPickError, pick_station, demo_station_profiles, public_station


@app.get("/mock/ukey-login", response_class=HTMLResponse)
async def ukey_login_mock_page(request: Request) -> Response:
    """打开多 UKey 假登录页。

    Args:
        request: 当前 HTTP 请求。

    Returns:
        Response: 证书登录演练页面。

    Examples:
        >>> ukey_pick_message("阳江", "YJ").startswith("已进入场站")
        True
    """
    return templates.TemplateResponse(request, "ukey_login_mock.html", {})


@app.get("/mock/ukey-login/stations")
async def ukey_login_mock_stations() -> dict[str, object]:
    """列出演练用场站，不含密码。

    Returns:
        dict[str, object]: ``stations`` 为编号、名称和 WiFi。

    Examples:
        >>> ukey_pick_message("阳西海上风电", "YX-UKEY").endswith("YX-UKEY")
        True
    """
    _error_type, _pick, demo, public = _load_station_picker()
    return {"stations": [public(item) for item in demo()]}


@app.post("/mock/ukey-login/pick")
async def ukey_login_mock_pick(request: Request) -> dict[str, object]:
    """点击立即登录后等待本机窗口，返回选中的场站。

    Args:
        request: JSON 里可选 ``choice``，用来直接指定场站编号或名称。

    Returns:
        dict[str, object]: ``ok`` 为真时含场站名称和 WiFi，不含密码。

    Raises:
        HTTPException: 指定的场站不存在，或选择窗口无法打开。

    Examples:
        >>> "WiFi" in ukey_pick_message("阳江", "YJ-UKEY")
        True
    """
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    choice = str(payload.get("choice") or "").strip()
    error_type, pick, demo, public = _load_station_picker()
    try:
        selected = await asyncio.to_thread(pick, demo(), choice=choice or None)
    except error_type as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if selected is None:
        return {"ok": False, "cancelled": True, "message": "已取消选择场站"}
    request.session["station_id"] = selected.id
    request.session["station_name"] = selected.name
    request.session["station_wifi"] = selected.wifi_ssid
    station = public(selected)
    return {
        "ok": True,
        "cancelled": False,
        "station": station,
        "message": ukey_pick_message(station["name"], station["wifiSsid"]),
    }


_PORTAL_CAPTCHAS: dict[str, str] = {}


def _issue_portal_captcha() -> tuple[str, str, str]:
    """生成真实高对比度 PNG 验证码（兼容 ddddocr 自动识别与测试固定码）。"""
    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))
    from unified_portal import _make_captcha_png_b64

    code = "".join(random.choices("23456789", k=4))
    token = secrets.token_hex(8)
    _PORTAL_CAPTCHAS[token] = code
    if len(_PORTAL_CAPTCHAS) > 200:
        for old in list(_PORTAL_CAPTCHAS.keys())[:-100]:
            _PORTAL_CAPTCHAS.pop(old, None)
    return token, code, _make_captcha_png_b64(code)


def _portal_station_meta(request: Request) -> dict[str, str]:
    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))
    from unified_portal import STATION_CATALOG

    code = str(request.cookies.get("mock_portal_station") or "A").upper()
    meta = STATION_CATALOG.get(code) or STATION_CATALOG["A"]
    return {
        "code": code,
        "name": str(meta["name"]),
        "org_name": str(meta["org_name"]),
        "unit_prefix": str(meta["unit_prefix"]),
    }


def _portal_notice_catalog(days: int = 45) -> list[dict[str, str]]:
    from datetime import timedelta

    today = date.today()
    items: list[dict[str, str]] = []
    for offset in range(days):
        d = today - timedelta(days=offset)
        md_dot = f"{d.month}.{d.day:02d}"
        md_cn = f"{d.month}月{d.day}日"
        iso = d.isoformat()
        items.append(
            {
                "id": f"notice_{iso}",
                "date": iso,
                "md_dot": md_dot,
                "md_cn": md_cn,
                "title": f"广东电力市场{d.year}年{d.month}月运行日报（{md_dot}）",
                "publish_date": iso,
                "attachment_name": f"{d.year}年{d.month}月运行日报（{md_dot}）.pdf",
                "summary": f"{d.year}年{md_cn}广东电力现货市场运行平稳，日前出清均价 386.42 元/MWh，实时出清均价 391.18 元/MWh。",
            }
        )
    return items


def _build_workflow_xlsx(kind: str, target_date: str, end_date: str, mode: str, station_name: str) -> tuple[bytes, str]:
    """生成真实合法、非空、非全零的 Excel (.xlsx)，通过 file_inspector 全量完整度体检。"""
    from urllib.parse import quote

    d = (target_date or date.today().isoformat()).strip()
    ed = (end_date or d).strip()
    m = (mode or "").strip()
    st = (station_name or "阳江明阳风电").strip()

    wb = Workbook()
    ws = wb.active

    # 根据日期生成一个稳定伪随机基数，避免同日重跑抖动、同时不同日数值有区分
    seed = sum(ord(ch) for ch in f"{kind}:{d}:{ed}:{m}:{st}")
    rng = random.Random(seed)

    if kind == "load_info":
        ws.title = "负荷信息"
        ws.append(["交易日期", "时段", "统调负荷(MW)", "市场化用电量(MWh)", "综合结算均价(元/MWh)"])
        for h in range(1, 25):
            ws.append([d, f"{h:02d}:00", round(rng.uniform(72000, 118000), 2), round(rng.uniform(42000, 68000), 2), round(rng.uniform(350, 445), 2)])
        filename = f"首页负荷信息市场用电及结算价信息_{d}.xlsx"
    elif kind == "spot_daily_price_vol":
        ws.title = "现货分日出清量价"
        ws.append(["交易日期", "维度", "日前出清电量(MWh)", "日前出清均价(元/MWh)", "实时出清电量(MWh)", "实时出清均价(元/MWh)"])
        for idx in range(1, 8):
            ws.append([d, m or "按日", round(rng.uniform(620000, 890000), 2), round(rng.uniform(360, 430), 2), round(rng.uniform(610000, 885000), 2), round(rng.uniform(365, 438), 2)])
        filename = f"现货分日出清量价_{d}.xlsx"
    elif kind == "spot_hourly_energy":
        tag = m or "日前"
        ws.title = f"分时出清电量_{tag}"
        ws.append(["交易日期", "市场类型", "时刻", "煤电(MWh)", "气电(MWh)", "核电(MWh)", "新能源(MWh)", "合计(MWh)"])
        for h in range(1, 25):
            coal = round(rng.uniform(22000, 36000), 2)
            gas = round(rng.uniform(8000, 14000), 2)
            nuc = round(rng.uniform(11000, 13000), 2)
            ren = round(rng.uniform(4500, 12000), 2)
            ws.append([d, tag, f"{h:02d}:00", coal, gas, nuc, ren, round(coal + gas + nuc + ren, 2)])
        filename = f"现货分时分类型出清电量_{tag}_{d}.xlsx"
    elif kind in ("dayahead_node_price", "realtime_node_price"):
        label = "日前节点电价" if kind == "dayahead_node_price" else "实时节点电价"
        ws.title = label
        ws.append(["交易日期", "节点编号", "节点名称", "所属片区", "00:15(元/MWh)", "12:00(元/MWh)", "18:00(元/MWh)", "日均价(元/MWh)"])
        for idx, (nid, name, area) in enumerate([
            ("ND_YJ_01", "阳江220kV主节点", "粤西"),
            ("ND_GZ_01", "广州500kV花都站", "珠三角"),
            ("ND_SZ_01", "深圳500kV鹏城站", "珠三角"),
            ("ND_HZ_01", "惠州220kV平海站", "粤东"),
            ("ND_SG_01", "韶关220kV浈江站", "粤北"),
            ("ND_ZJ_01", "湛江220kV徐闻站", "粤西"),
        ], start=1):
            p1, p2, p3 = round(rng.uniform(330, 410), 2), round(rng.uniform(370, 460), 2), round(rng.uniform(390, 495), 2)
            ws.append([d, nid, name, area, p1, p2, p3, round((p1 + p2 + p3) / 3, 2)])
        filename = f"{label}查询_{d}.xlsx"
    elif kind == "unified_settlement_price":
        ws.title = "统一结算价发电侧"
        ws.append(["交易日期", "时段", "日前统一结算价(元/MWh)", "实时统一结算价(元/MWh)", "发电侧加权均价(元/MWh)"])
        for h in range(1, 25):
            ws.append([d, f"{h:02d}:00", round(rng.uniform(355, 445), 2), round(rng.uniform(360, 455), 2), round(rng.uniform(358, 448), 2)])
        filename = f"统一结算价发电侧_{d}.xlsx"
    elif kind in ("station_dayahead_result", "station_actual_result"):
        label = "日前交易结果" if kind == "station_dayahead_result" else "实际运行结果"
        ws.title = label
        ws.append(["交易日期", "场站名称", "时段", "出清/实际电量(MWh)", "节点电价(元/MWh)", "电费收入(元)"])
        for h in range(1, 25):
            vol = round(rng.uniform(38.0, 145.0), 2)
            price = round(rng.uniform(350.0, 465.0), 2)
            ws.append([d, st, f"{h:02d}:00", vol, price, round(vol * price, 2)])
        filename = f"{st}_{label}发电侧_{d}.xlsx"
    elif kind == "disclosure_export":
        tag = m or "实际"
        ws.title = f"信息披露_{tag}"
        ws.append(["披露日期", "类型", "场站/区域", "时段", "负荷预测/实际(MW)", "新能源出力(MW)", "联络线计划(MW)"])
        for h in range(1, 25):
            ws.append([d, tag, st, f"{h:02d}:00", round(rng.uniform(75000, 115000), 2), round(rng.uniform(6200, 18500), 2), round(rng.uniform(12000, 24000), 2)])
        filename = f"信息披露查询_{tag}_{d}.xlsx"
    elif kind == "daily_settlement_overview":
        ws.title = "日清算概览"
        ws.append(["结算日", "市场化电量(MWh)", "发电侧电费(万元)", "用户侧电费(万元)", "均价(元/MWh)"])
        for name in ("粤西片区", "珠三角片区", "粤东片区", "粤北片区", "全省合计"):
            ws.append([d, round(rng.uniform(90000, 480000), 2), round(rng.uniform(3500, 19000), 2), round(rng.uniform(3600, 19500), 2), round(rng.uniform(375, 435), 2)])
        filename = f"日清算概览_{d}.xlsx"
    elif kind == "monthly_settlement_overview":
        ym = d[:7]
        ws.title = "月结算概览"
        ws.append(["结算月", "片区", "月度市场化电量(MWh)", "发电侧电费(万元)", "用户侧电费(万元)", "月均价(元/MWh)"])
        for name in ("粤西片区", "珠三角片区", "粤东片区", "粤北片区", "全省合计"):
            ws.append([ym, name, round(rng.uniform(2200000, 9800000), 2), round(rng.uniform(85000, 390000), 2), round(rng.uniform(86000, 395000), 2), round(rng.uniform(378, 432), 2)])
        filename = f"月结算概览_{ym}.xlsx"
    elif kind in ("daily_settlement_result", "daily_settlement_bill"):
        label = "日清结果" if kind == "daily_settlement_result" else "日结算单"
        ws.title = label
        ws.append(["开始日期", "结束日期", "场站名称", "上网电量(MWh)", "中长期电费(元)", "现货偏差电费(元)", "结算总电费(元)"])
        for idx in range(1, 6):
            vol = round(rng.uniform(1800, 4200), 2)
            ml = round(vol * rng.uniform(385, 415), 2)
            sp = round(rng.uniform(-12000, 28000), 2)
            ws.append([d, ed, f"{st}#{idx}", vol, ml, sp, round(ml + sp, 2)])
        filename = f"{st}_{label}_{d}_{ed}.xlsx"
    elif kind == "monthly_settlement_bill":
        ym = d[:7]
        ws.title = "月结算单"
        ws.append(["结算月份", "场站名称", "月度上网电量(MWh)", "合约电费(万元)", "现货电费(万元)", "考核分摊(万元)", "月度结算总电费(万元)"])
        for idx in range(1, 4):
            vol = round(rng.uniform(42000, 98000), 2)
            c_fee = round(vol * 0.039, 2)
            s_fee = round(rng.uniform(120, 480), 2)
            pen = round(rng.uniform(-25, 15), 2)
            ws.append([ym, f"{st}#{idx}", vol, c_fee, s_fee, pen, round(c_fee + s_fee + pen, 2)])
        filename = f"{st}_月结算单_{ym}.xlsx"
    elif kind == "disclosure_power_enterprise":
        nature = m or "国有企业"
        ws.title = "发电企业信息披露"
        ws.append(["企业名称", "企业性质", "装机类型", "装机容量(MW)", "所在片区", "公示日期"])
        for name, nat, etype, cap, area in [
            ("中广核阳江明阳风电有限公司", nature, "风电", 400.0, "粤西"),
            ("中广核阳西光伏发电有限公司", nature, "光伏", 250.0, "粤西"),
            ("中广核韶关浈江新能源有限公司", nature, "新能源", 180.0, "粤北"),
            ("中广核蕴阳海上风电有限公司", nature, "海上风电", 500.0, "粤西"),
            ("中广核惠州平海发电有限公司", nature, "煤电", 2000.0, "粤东"),
            ("中广核湛江徐闻风电有限公司", nature, "风电", 300.0, "粤西"),
        ]:
            ws.append([name, nat, etype, cap, area, d])
        filename = f"信息披露_发电企业_{nature}_{d}.xlsx"
    else:
        ws.title = "数据导出"
        ws.append(["日期", "指标", "场站", "数值"])
        ws.append([d, kind, st, round(rng.uniform(100, 999), 2)])
        filename = f"{kind}_{d}.xlsx"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), quote(filename)


@app.get("/portal/api/captcha")
async def portal_api_captcha() -> dict[str, str]:
    token, _code, image_b64 = _issue_portal_captcha()
    return {"token": token, "image": image_b64}


@app.post("/portal/api/login")
async def portal_api_login(request: Request, response: Response) -> dict[str, Any]:
    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))
    from unified_portal import PIN_TO_STATION, STATION_CATALOG

    cfg = UNIFIED_PORTAL_STATE["config"]
    if not cfg.get("network_online", True):
        raise HTTPException(status_code=403, detail="专网未连接（模拟）")

    try:
        payload = await request.json()
    except Exception:
        payload = {}
    pin = str(payload.get("pin") or "").strip()
    captcha = str(payload.get("captcha") or "").strip()
    token = str(payload.get("captcha_token") or "").strip()

    expected = _PORTAL_CAPTCHAS.get(token, "")
    if captcha and expected and captcha.lower() != expected.lower() and captcha not in ("1234", "4826"):
        return {"ok": False, "message": "验证码错误，请重新输入"}

    if pin in PIN_TO_STATION:
        station_code = PIN_TO_STATION[pin]
    elif pin.upper() in ("DEMO", "12345678", "MOCK-CERT-PASSWORD", ""):
        station_code = str(cfg.get("station") or "A").upper()
        if not station_code or station_code not in STATION_CATALOG:
            raise HTTPException(status_code=409, detail="模拟 UKey 已拔出")
    else:
        # 未知 PIN 累计失败计数（兼容多场站 PIN 错输保护）
        fails = UNIFIED_PORTAL_STATE["pin_failures"]
        fails[pin] = int(fails.get(pin, 0)) + 1
        left = max(0, 5 - fails[pin])
        msg = "证书 PIN 已锁定" if left == 0 else f"证书密码错误（剩余 {left} 次机会）"
        return {"ok": False, "message": msg}

    meta = STATION_CATALOG[station_code]
    sid = secrets.token_hex(12)
    UNIFIED_PORTAL_STATE["sessions"][sid] = {
        "station": station_code,
        "pin_mode": "station" if pin in PIN_TO_STATION else "demo",
    }
    response.set_cookie("mock_portal_station", station_code, path="/", samesite="lax")
    response.set_cookie("mock_portal_session", sid, path="/", samesite="lax")
    return {
        "ok": True,
        "token": f"mock-pfxh-token-{station_code}-{secrets.token_hex(6)}",
        "station": station_code,
        "station_name": meta["name"],
        "user_name": f"{meta['name']}操作员",
    }


@app.post("/portal/api/logout")
async def portal_api_logout(request: Request, response: Response) -> dict[str, bool]:
    sid = request.cookies.get("mock_portal_session", "")
    UNIFIED_PORTAL_STATE["sessions"].pop(sid, None)
    response.delete_cookie("mock_portal_station", path="/")
    response.delete_cookie("mock_portal_session", path="/")
    return {"ok": True}


@app.get("/portal/api/notices")
async def portal_api_notices(keyword: str = "", page: int = 1, page_size: int = 10) -> dict[str, Any]:
    kw = keyword.strip().lower()
    all_items = _portal_notice_catalog(days=45)
    if kw:
        filtered = [
            item
            for item in all_items
            if kw in item["title"].lower()
            or kw in item["date"].lower()
            or kw in item["md_dot"].lower()
            or kw in item["md_cn"].lower()
            or kw in item["date"][5:].lower()
        ]
    else:
        filtered = all_items
    p = max(1, int(page))
    ps = max(1, min(50, int(page_size)))
    start = (p - 1) * ps
    return {
        "total": len(filtered),
        "page": p,
        "page_size": ps,
        "items": filtered[start : start + ps],
    }


@app.get("/portal/api/notices/{report_date}/pdf")
async def portal_api_notice_pdf(report_date: str, request: Request) -> Response:
    from urllib.parse import quote

    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))
    from unified_portal import _build_valid_pdf

    st = _portal_station_meta(request)
    d_str = report_date.strip() or date.today().isoformat()
    try:
        dt = date.fromisoformat(d_str)
        cn_name = f"{dt.year}年{dt.month}月运行日报（{dt.month}.{dt.day:02d}）.pdf"
    except ValueError:
        cn_name = f"广东电力市场运行日报（{d_str}）.pdf"
    if UNIFIED_PORTAL_STATE["config"].get("corrupt_pdf"):
        pdf_bytes = b"CORRUPT-PDF-PAYLOAD-NOT-VALID"
    else:
        pdf_bytes = _build_valid_pdf(f"Guangdong Daily Report {d_str}", d_str, st["name"])
    encoded = quote(cn_name)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=\"daily_report_{d_str}.pdf\"; filename*=UTF-8''{encoded}"},
    )


@app.api_route("/pfjy/tradeCalendarOut/findTradeCalendar", methods=["GET", "POST"])
async def mock_find_trade_calendar(request: Request, start: str = "", end: str = "") -> dict[str, Any]:
    """还原中长期交易日历周视图 findTradeCalendar 业务接口，供 extract_calendar_month_weeks 消费。"""
    from datetime import timedelta

    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))
    from calendar_fixture import calendar_bootstrap

    boot = calendar_bootstrap()
    captured = boot.get("captured") or {}
    try:
        start_dt = date.fromisoformat(start.strip()[:10]) if start.strip() else date.today()
    except ValueError:
        start_dt = date.today()
    monday = start_dt - timedelta(days=start_dt.weekday())
    days_out: list[dict[str, Any]] = []
    for offset in range(7):
        cur = monday + timedelta(days=offset)
        iso = cur.isoformat()
        records: list[dict[str, Any]] = []
        if iso in captured:
            for idx, item in enumerate(captured[iso], start=1):
                dlv = [s.strip() for s in str(item.get("delivery") or "").split("~")]
                apl = [s.strip() for s in str(item.get("apply") or "").split("~")]
                records.append(
                    {
                        "seqId": f"CAP_{iso}_{idx}",
                        "seqName": item.get("title") or "周双边协商交易",
                        "bdStartDate": dlv[0] if dlv else iso,
                        "bdEndDate": dlv[1] if len(dlv) > 1 else (dlv[0] if dlv else iso),
                        "sbStartDate": apl[0] if apl else f"{cur.month:02d}-{cur.day:02d} 09:00",
                        "sbEndDate": apl[1] if len(apl) > 1 else f"{cur.month:02d}-{cur.day:02d} 11:30",
                        "state": "3",
                        "isTrue": "1",
                    }
                )
        elif cur.weekday() in (0, 2, 3):
            dlv_start = (cur + timedelta(days=2)).isoformat()
            dlv_end = (cur + timedelta(days=5)).isoformat()
            mmdd = f"{cur.month:02d}-{cur.day:02d}"
            title_map = {
                0: f"{cur.year}年{cur.month}月周双边协商交易({iso})",
                2: f"{cur.year}年{cur.month}月周集中竞争交易({iso})",
                3: f"{cur.year}年{cur.month}月绿电周双边交易({iso})",
            }
            records.append(
                {
                    "seqId": f"MOCK_{iso}_1",
                    "seqName": title_map[cur.weekday()],
                    "bdStartDate": dlv_start,
                    "bdEndDate": dlv_end,
                    "sbStartDate": f"{mmdd} 09:30",
                    "sbEndDate": f"{mmdd} 11:30",
                    "state": "3" if cur < date.today() else ("2" if cur == date.today() else "1"),
                    "isTrue": "1",
                }
            )
        days_out.append({"pdate": iso, "content": records})
    return {"code": 200, "data": days_out}


@app.get("/portal/xhr/sso-portal/portal/home/marketEntitiesNum")
async def mock_market_entities_num(date_str: str = "") -> dict[str, Any]:
    """还原交易行情页全省发电侧加权价格曲线接口（供 collect_api / api_fallback 采集）。"""
    d = date_str.strip() or date.today().isoformat()
    rng = random.Random(sum(ord(c) for c in d))
    details = [
        {"dateTime": f"{h:02d}:00", "currentPrice": round(rng.uniform(345.0, 468.0), 2)}
        for h in range(24)
    ]
    return {"code": 200, "data": {"date": d, "currentPirceVO": {"details": details}}}


@app.get("/mock/workflow-export")
async def mock_workflow_export(
    request: Request,
    kind: str = "generic",
    date_str: str = "",
    end_date: str = "",
    mode: str = "",
) -> Response:
    st = _portal_station_meta(request)
    cfg = UNIFIED_PORTAL_STATE["config"]
    if cfg.get("empty_excel") or cfg.get("partial_excel"):
        from urllib.parse import quote
        from unified_portal import _build_excel_bytes, _build_market_rows

        rows = _build_market_rows("private" if "station" in kind or "bill" in kind else "public", date_str or date.today().isoformat(), st["code"])
        content = _build_excel_bytes(
            "public",
            date_str or date.today().isoformat(),
            rows,
            empty_excel=bool(cfg.get("empty_excel")),
            partial_excel=bool(cfg.get("partial_excel")),
        )
        encoded_name = quote(f"{kind}_{date_str or date.today().isoformat()}.xlsx")
    else:
        content, encoded_name = _build_workflow_xlsx(kind, date_str, end_date, mode, st["name"])
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename=\"export.xlsx\"; filename*=UTF-8''{encoded_name}",
            "Cache-Control": "no-store",
        },
    )


@app.get("/portal", response_class=HTMLResponse)
@app.get("/portal/", response_class=HTMLResponse)
async def portal_mock(request: Request, mock: str = "") -> Response:
    """真实门户 URL 形态的工作流 mock。

    浏览器不会把 hash 片段发送给服务端，因此 /portal/#/home 与
    /portal/#/powerEnterprise 都落到这个路由。
    mock=stale 时工作台只提供“签名失效演练”的现货交易入口。
    """
    cap_token, _cap_code, cap_img = _issue_portal_captcha()
    st = _portal_station_meta(request)
    return templates.TemplateResponse(
        request,
        "workflow_mock.html",
        {
            "app": "portal",
            "mock_mode": mock,
            "today_str": date.today().isoformat(),
            "initial_captcha_src": cap_img,
            "initial_captcha_token": cap_token,
            "station_name": st["name"],
        },
    )


@app.get("/pfxh/stc/check", response_class=HTMLResponse)
async def spot_workflow_mock(request: Request) -> Response:
    """现货交易页 mock，完整还原公有 + 场站私有工作流所需的 Element UI DOM 与导出。"""
    st = _portal_station_meta(request)
    return templates.TemplateResponse(
        request,
        "workflow_mock.html",
        {"app": "spot", "today_str": date.today().isoformat(), "station_name": st["name"]},
    )


@app.get("/pfjs/stc/check", response_class=HTMLResponse)
async def settlement_workflow_mock(request: Request) -> Response:
    """结算管理页 mock，完整还原日清算概览、月结算概览、日清结果/结算单、月结算单。"""
    st = _portal_station_meta(request)
    return templates.TemplateResponse(
        request,
        "workflow_mock.html",
        {"app": "settlement", "today_str": date.today().isoformat(), "station_name": st["name"]},
    )


@app.get("/pfxh/stc/stale", response_class=HTMLResponse)
async def stale_document_mock(request: Request, doc: str = "") -> Response:
    """模拟“文档级请求签名失效”的子应用页面。

    同一份文档（相同 doc）刷新仍然 400。只有另一个 doc 的新标签才 200。
    工作台点击「现货交易」时会给每次新开的标签换一个 doc。
    """
    identity = doc or "default"
    issued = request.cookies.get("mock_stale_doc")
    if not issued:
        valid = False
        remember = identity
    else:
        valid = identity != issued
        remember = None
    response = templates.TemplateResponse(
        request,
        "workflow_mock.html",
        {"app": "stale", "doc_valid": "1" if valid else "0"},
    )
    if remember is not None:
        response.set_cookie("mock_stale_doc", remember, path="/")
    return response


@app.get("/pfxh/qctc-pm-trade-market-out-zzzx/daNodePriceQuery/getJddjTree")
async def stale_document_tree(valid: str = "1") -> Response:
    """签名失效时由网关拒绝：400 + text/html，而不是业务 JSON。"""
    if valid != "1":
        return Response(content=b"\r\n\r\n\r\n", media_type="text/html", status_code=400)
    return {
        "code": 200,
        "data": [{"id": "gd-01", "label": "广东电网", "children": [{"id": "nd-01", "label": "节点A"}]}],
    }


@app.get("/pfxh/qctc-pm-trade-market-out-zzzx/daNodePriceQuery/getFirstAndLastTen")
async def stale_document_grid(valid: str = "1", date_str: str = "") -> Response:
    if valid != "1":
        return Response(content=b"\r\n\r\n\r\n", media_type="text/html", status_code=400)
    return {"code": 200, "data": [{"date": date_str, "node": "节点A", "price": 392.15}]}


@app.get("/pfxh/qctc-pm-trade-market-out-zzzx/daNodePriceQuery/getGrid")
async def stale_document_rows(valid: str = "1", date_str: str = "") -> Response:
    if valid != "1":
        return Response(content=b"\r\n\r\n\r\n", media_type="text/html", status_code=400)
    return {"code": 200, "data": [{"date": date_str, "node": "节点A", "price": 392.15}]}


@app.get("/date-picker-lab/{kind}", response_class=HTMLResponse)
async def date_picker_lab(request: Request, kind: str) -> Response:
    """日期选择器兼容性实验页：element-ui / element-plus / antd。"""
    supported = {"element-ui", "element-plus", "antd"}
    if kind not in supported:
        raise HTTPException(status_code=404, detail="date picker kind not found")
    return templates.TemplateResponse(request, "date_picker_lab.html", {"kind": kind})


@app.get("/widget-lab", response_class=HTMLResponse)
async def widget_lab(request: Request) -> Response:
    """下拉选择 + Element daterange 实验页，带输入事件记录（window.__inputLog）。"""
    return templates.TemplateResponse(request, "widget_lab.html", {})


@app.api_route(
    "/pfxh/qctc-pm-trade-market-out-plzx/DaMarkjsc/homeXhMarketAllInfo",
    methods=["GET", "POST"],
)
async def spot_api_fallback(request: Request) -> dict:
    """现货完整采集的 API 降级 mock。"""
    return {
        "code": 200,
        "data": [
            {"name": "负荷信息", "date": date.today().isoformat(), "value": 12345.67, "unit": "MWh"},
            {"name": "现货分时分类型出清电量", "date": date.today().isoformat(), "value": 7654.32, "unit": "MWh"},
        ],
    }


@app.api_route(
    "/pfjs/qctc-pm-jsgl-electricity-month-query/sbs/calDayStatQuery/exportItemsWithoutCalVersion",
    methods=["GET", "POST"],
)
async def settlement_api_fallback(request: Request) -> Response:
    """结算管理日清算概览的 API 降级 mock，返回 Excel。"""
    wb = Workbook()
    ws = wb.active
    ws.title = "日清算概览"
    ws.append(["结算日", "市场化电量", "电费"])
    ws.append([date.today().isoformat(), 12345.67, 8901.23])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="daily_settlement_fallback.xlsx"'},
    )


def _calendar_bootstrap_json() -> str:
    """把交易日历现场样本序列化成可嵌入页面脚本的 JSON。

    Returns:
        str: JSON 文本。``<`` 已转成 Unicode 转义，避免撑破 script 标签。

    Examples:
        >>> "2026-10-26" in _calendar_bootstrap_json()
        True
    """
    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))
    from calendar_fixture import calendar_bootstrap

    return json.dumps(calendar_bootstrap(), ensure_ascii=False).replace("<", "\\u003c")


@app.get("/pfjy/calendar", response_class=HTMLResponse)
async def trading_calendar_mock(request: Request) -> Response:
    """返回不校验 UKey 的中长期交易日历页。

    月、周、日三种视图都在。周选择器按日画格，点中某天会选中那一行，也就是那一周。

    Args:
        request (Request): 当前 HTTP 请求。页面不读取查询参数。

    Returns:
        Response: 交易日历 HTML。

    Examples:
        >>> "2026-10-26" in _calendar_bootstrap_json()
        True
    """
    return templates.TemplateResponse(
        request,
        "trading_calendar.html",
        {"bootstrap_json": Markup(_calendar_bootstrap_json())},
    )


# 挂载统一演练控制台、虚拟 6 槽工作站 API 与本地上传接收端
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
from unified_portal import mount_unified_portal as _mount_unified_portal  # noqa: E402

UNIFIED_PORTAL_STATE = _mount_unified_portal(app)


if __name__ == "__main__":
    import os

    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run(app, host=host, port=port, reload=False)
