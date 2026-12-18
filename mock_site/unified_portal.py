"""统一本地演练门户、虚拟工作台与上传接收端（挂载在 spider/mock_site 上）。

完整模拟广东电力市场交易系统 (pm.gd.csg.cn) 与 WifiRack 六槽工作台，
无实体 UKey / 随身 WiFi 时只需通过不同「证书密码 (PIN)」即可区分 6 座场站：

- A · 阳江明阳风电：PIN = ``111111``（或 ``PIN_A``），随身 WiFi = ``MiFi-阳江明阳``
- B · 阳西光伏：    PIN = ``222222``（或 ``PIN_B``），随身 WiFi = ``MiFi-阳西光伏``
- C · 韶关浈江：    PIN = ``333333``（或 ``PIN_C``），随身 WiFi = ``MiFi-韶关浈江``
- D · 蕴阳海风场：  PIN = ``444444``（或 ``PIN_D``），随身 WiFi = ``MiFi-蕴阳海风``
- E · 惠州平海：    PIN = ``555555``（或 ``PIN_E``），随身 WiFi = ``MiFi-惠州平海``
- F · 湛江徐闻：    PIN = ``666666``（或 ``PIN_F``），随身 WiFi = ``MiFi-湛江徐闻``
（另保留 ``DEMO`` 兼容旧回归测试，映射到控制台当前选中的场站）

页面采用与真实广东交易平台一致的 Element UI + AntD DOM 结构：
- ``.el-menu`` / ``.el-submenu`` / ``.el-menu-item``
- ``.el-date-editor`` + 完整交互式 ``.el-picker-panel.el-date-picker``（年/月/日视图）
- ``.el-input__inner``、``.el-button``、``.exportBtnColor``、``.ant-btn``、``.el-table``
- 内置虚拟 WifiRack 工作台 API（``/mock/workbench/api/*``），支持把任一槽位设为休眠，
  真实演练「搜不到 WiFi → 调用工作台唤醒 → 信号回传 → 连网 → 补下私有数据」全链路。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import secrets
import tempfile
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFont

DEMO_STATIONS = ("A", "B", "C", "D", "E", "F")
DEFAULT_PIN = "DEMO"

STATION_CATALOG: dict[str, dict[str, Any]] = {
    "A": {
        "code": "A",
        "slot": 1,
        "id": "st_a",
        "name": "阳江明阳风电",
        "org_name": "中广核阳江明阳风电有限公司",
        "pin": "111111",
        "aliases": ("111111", "PIN_A"),
        "wifi_ssid": "MiFi-阳江明阳",
        "unit_prefix": "阳江明阳#1风机",
    },
    "B": {
        "code": "B",
        "slot": 2,
        "id": "st_b",
        "name": "阳西光伏",
        "org_name": "中广核阳西光伏发电有限公司",
        "pin": "222222",
        "aliases": ("222222", "PIN_B"),
        "wifi_ssid": "MiFi-阳西光伏",
        "unit_prefix": "阳西光伏#2阵列",
    },
    "C": {
        "code": "C",
        "slot": 3,
        "id": "st_c",
        "name": "韶关浈江",
        "org_name": "中广核韶关浈江新能源有限公司",
        "pin": "333333",
        "aliases": ("333333", "PIN_C"),
        "wifi_ssid": "MiFi-韶关浈江",
        "unit_prefix": "韶关浈江#3机组",
    },
    "D": {
        "code": "D",
        "slot": 4,
        "id": "st_d",
        "name": "蕴阳海风场",
        "org_name": "中广核蕴阳海上风电有限公司",
        "pin": "444444",
        "aliases": ("444444", "PIN_D"),
        "wifi_ssid": "MiFi-蕴阳海风",
        "unit_prefix": "蕴阳海风#4升压站",
    },
    "E": {
        "code": "E",
        "slot": 5,
        "id": "st_e",
        "name": "惠州平海",
        "org_name": "中广核惠州平海发电有限公司",
        "pin": "555555",
        "aliases": ("555555", "PIN_E"),
        "wifi_ssid": "MiFi-惠州平海",
        "unit_prefix": "惠州平海#5机组",
    },
    "F": {
        "code": "F",
        "slot": 6,
        "id": "st_f",
        "name": "湛江徐闻",
        "org_name": "中广核湛江徐闻风电有限公司",
        "pin": "666666",
        "aliases": ("666666", "PIN_F"),
        "wifi_ssid": "MiFi-湛江徐闻",
        "unit_prefix": "湛江徐闻#6风机",
    },
}

PIN_TO_STATION: dict[str, str] = {}
for _code, _meta in STATION_CATALOG.items():
    for _alias in _meta["aliases"]:
        PIN_TO_STATION[_alias] = _code


def _default_config() -> dict[str, Any]:
    return {
        "station": "A",  # "A".."F" 或 ""（模拟拔出 UKey）
        "network_online": True,
        "captcha_500": False,
        "query_500": False,
        "gateway_400_once": False,
        "empty_excel": False,
        "partial_excel": False,
        "corrupt_pdf": False,
        "workbench_popup": False,
        "query_delay_ms": 0,
        "wake_delay_ms": 600,
    }


def _default_workbench_slots() -> list[dict[str, Any]]:
    return [
        {
            "slot": meta["slot"],
            "station": code,
            "name": meta["name"],
            "ssid": meta["wifi_ssid"],
            "present": True,
            "wifiOnline": True,
            "rssi": -42 - idx * 2,
            "lastWakeAt": "",
        }
        for idx, (code, meta) in enumerate(STATION_CATALOG.items())
    ]


def _make_captcha_png_b64(code: str) -> str:
    width, height = 120, 40
    img = Image.new("RGB", (width, height), color=(246, 248, 252))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("Arial.ttf", 24)
    except OSError:
        font = ImageFont.load_default()
    for idx, ch in enumerate(code):
        draw.text((14 + idx * 24, 7), ch, fill=(32, 64, 148), font=font)
    draw.line([(8, 20), (112, 18)], fill=(150, 170, 210), width=1)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _build_valid_pdf(title: str, target_date: str, station: str) -> bytes:
    """生成最小合法 PDF 1.4 字节流（以 %PDF-1.4 开头，无外部依赖）。"""
    text = f"Guangdong Power Daily Notice | {title} | Date={target_date} | Station={station}".encode("ascii", "ignore")
    stream = b"BT /F1 12 Tf 40 720 Td (" + text + b") Tj ET\n"
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        b"4 0 obj << /Length " + str(len(stream)).encode("ascii") + b" >> stream\n" + stream + b"endstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def _build_market_rows(scope: str, target_date: str, station: str) -> list[dict[str, Any]]:
    meta = STATION_CATALOG.get(station) or STATION_CATALOG["A"]
    owner = station if scope == "private" else "公有"
    owner_name = meta["name"] if scope == "private" else "广东电力市场（公有）"
    unit_name = meta["unit_prefix"] if scope == "private" else "全省统调口径"
    offset = 10 * (DEMO_STATIONS.index(station) + 1) if station in DEMO_STATIONS and scope == "private" else 0
    seed = int(target_date[-2:]) if target_date[-2:].isdigit() else 1
    rows: list[dict[str, Any]] = []
    for idx in range(6):
        amount = round(50.0 + seed + offset + idx * 3.5, 2)
        price = round(310.0 + seed * 1.2 + idx * 4.0 + (offset * 0.5 if scope == "private" else 0.0), 2)
        rows.append({
            "owner": owner,
            "owner_name": owner_name,
            "unit": unit_name,
            "date": target_date,
            "hour": f"{idx * 4:02d}:00",
            "amount": amount,
            "price": price,
            "fee": round(amount * price, 2),
        })
    return rows


def _build_excel_bytes(
    scope: str,
    target_date: str,
    rows: list[dict[str, Any]],
    *,
    empty_excel: bool = False,
    partial_excel: bool = False,
) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "查询结果"
    ws.append(["归属", "场站名称", "机组", "业务日期", "时刻", "电量(MWh)", "电价(元/MWh)", "预估电费(元)"])
    if not empty_excel:
        for row in rows:
            ws.append([
                row["owner"],
                row.get("owner_name", row["owner"]),
                row.get("unit", ""),
                row["date"],
                row["hour"],
                row["amount"],
                0 if partial_excel else row["price"],
                0 if partial_excel else row.get("fee", 0),
            ])
    if partial_excel:
        ws2 = wb.create_sheet("备用Sheet")
        ws2.append(["归属", "业务日期", "时刻", "电量(MWh)"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


_ELEMENT_PICKER_JS = """
<script>
(function initElementDatePicker() {
  const monthLabels = ['一月','二月','三月','四月','五月','六月','七月','八月','九月','十月','十一月','十二月'];
  let activeInput = null;
  let viewMode = 'date';
  let curYear = new Date().getFullYear();
  let curMonth = new Date().getMonth() + 1;

  function pad2(n) { return String(n).padStart(2, '0'); }
  function parseVal(v) {
    const m = /^(\\d{4})-(\\d{1,2})(?:-(\\d{1,2}))?$/.exec((v || '').trim());
    if (!m) return null;
    return { y: Number(m[1]), m: Number(m[2]), d: Number(m[3] || 1) };
  }
  function getPanel() {
    let p = document.querySelector('.el-picker-panel.el-date-picker');
    if (!p) {
      p = document.createElement('div');
      p.className = 'el-picker-panel el-date-picker el-popper';
      p.style.display = 'none';
      document.body.appendChild(p);
    }
    return p;
  }
  function closePanel() {
    const p = document.querySelector('.el-picker-panel.el-date-picker');
    if (p) p.style.display = 'none';
  }
  function applyDate(y, m, d) {
    if (!activeInput) return;
    const isMonth = activeInput.dataset.pickerType === 'month';
    activeInput.value = isMonth ? `${y}-${pad2(m)}` : `${y}-${pad2(m)}-${pad2(d)}`;
    activeInput.dispatchEvent(new Event('input', { bubbles: true }));
    activeInput.dispatchEvent(new Event('change', { bubbles: true }));
    closePanel();
  }
  function render() {
    const panel = getPanel();
    if (!activeInput) return;
    const rect = activeInput.getBoundingClientRect();
    panel.style.left = (rect.left + window.scrollX) + 'px';
    panel.style.top = (rect.bottom + window.scrollY + 6) + 'px';
    panel.style.display = 'block';

    const selected = parseVal(activeInput.value);
    const header = `
      <div class="el-date-picker__header">
        <button type="button" class="el-picker-panel__icon-btn el-date-picker__prev-btn el-icon-d-arrow-left" data-act="prev-year">«</button>
        <button type="button" class="el-picker-panel__icon-btn el-date-picker__prev-btn el-icon-arrow-left" data-act="prev-month">‹</button>
        <span role="button" class="el-date-picker__header-label" data-act="mode-year">${curYear} 年</span>
        ${viewMode === 'date' ? `<span role="button" class="el-date-picker__header-label" data-act="mode-month">${curMonth} 月</span>` : ''}
        <button type="button" class="el-picker-panel__icon-btn el-date-picker__next-btn el-icon-arrow-right" data-act="next-month">›</button>
        <button type="button" class="el-picker-panel__icon-btn el-date-picker__next-btn el-icon-d-arrow-right" data-act="next-year">»</button>
      </div>`;

    let body = '';
    if (viewMode === 'year') {
      const startY = Math.floor(curYear / 10) * 10;
      body = '<table class="el-year-table"><tbody>';
      for (let r = 0; r < 3; r++) {
        body += '<tr>';
        for (let c = 0; c < 4; c++) {
          const y = startY + r * 4 + c;
          const cls = y === curYear ? 'available current' : 'available';
          body += `<td class="${cls}"><a class="cell" data-year="${y}">${y}</a></td>`;
        }
        body += '</tr>';
      }
      body += '</tbody></table>';
    } else if (viewMode === 'month') {
      body = '<table class="el-month-table"><tbody>';
      for (let r = 0; r < 3; r++) {
        body += '<tr>';
        for (let c = 0; c < 4; c++) {
          const m = r * 4 + c + 1;
          const cls = m === curMonth ? 'current' : '';
          body += `<td class="${cls}"><div><a class="cell" data-month="${m}">${monthLabels[m - 1]}</a></div></td>`;
        }
        body += '</tr>';
      }
      body += '</tbody></table>';
    } else {
      const firstDow = new Date(curYear, curMonth - 1, 1).getDay();
      const daysInMonth = new Date(curYear, curMonth, 0).getDate();
      const prevDays = new Date(curYear, curMonth - 1, 0).getDate();
      body = '<table class="el-date-table"><thead><tr><th>日</th><th>一</th><th>二</th><th>三</th><th>四</th><th>五</th><th>六</th></tr></thead><tbody>';
      let dayNum = 1;
      let nextDay = 1;
      for (let r = 0; r < 6; r++) {
        body += '<tr class="el-date-table__row">';
        for (let c = 0; c < 7; c++) {
          const idx = r * 7 + c;
          if (idx < firstDow) {
            const pd = prevDays - firstDow + idx + 1;
            body += `<td class="prev-month"><div><span>${pd}</span></div></td>`;
          } else if (dayNum <= daysInMonth) {
            const isCur = selected && selected.y === curYear && selected.m === curMonth && selected.d === dayNum;
            body += `<td class="available${isCur ? ' current' : ''}"><div><span data-day="${dayNum}">${dayNum}</span></div></td>`;
            dayNum++;
          } else {
            body += `<td class="next-month"><div><span>${nextDay}</span></div></td>`;
            nextDay++;
          }
        }
        body += '</tr>';
      }
      body += '</tbody></table>';
    }
    panel.innerHTML = `<div class="el-picker-panel__body">${header}<div class="el-picker-panel__content">${body}</div></div>`;
  }

  document.addEventListener('click', (e) => {
    const t = e.target;
    const editorInput = t.closest && t.closest('.el-date-editor') ? t.closest('.el-date-editor').querySelector('input.el-input__inner') : null;
    if (editorInput) {
      activeInput = editorInput;
      const p = parseVal(editorInput.value) || { y: new Date().getFullYear(), m: new Date().getMonth() + 1, d: new Date().getDate() };
      curYear = p.y;
      curMonth = p.m;
      viewMode = editorInput.dataset.pickerType === 'month' ? 'month' : 'date';
      render();
      return;
    }
    const panel = document.querySelector('.el-picker-panel.el-date-picker');
    if (!panel || panel.style.display === 'none') return;
    if (!panel.contains(t)) {
      closePanel();
      return;
    }
    const act = t.dataset && t.dataset.act;
    if (act === 'prev-year') { curYear -= (viewMode === 'year' ? 10 : 1); render(); return; }
    if (act === 'next-year') { curYear += (viewMode === 'year' ? 10 : 1); render(); return; }
    if (act === 'prev-month') { curMonth -= 1; if (curMonth < 1) { curMonth = 12; curYear -= 1; } render(); return; }
    if (act === 'next-month') { curMonth += 1; if (curMonth > 12) { curMonth = 1; curYear += 1; } render(); return; }
    if (act === 'mode-year') { viewMode = 'year'; render(); return; }
    if (act === 'mode-month') { viewMode = 'month'; render(); return; }
    if (t.dataset && t.dataset.year) {
      curYear = Number(t.dataset.year);
      viewMode = activeInput && activeInput.dataset.pickerType === 'month' ? 'month' : 'date';
      render();
      return;
    }
    if (t.dataset && t.dataset.month) {
      curMonth = Number(t.dataset.month);
      if (activeInput && activeInput.dataset.pickerType === 'month') {
        applyDate(curYear, curMonth, 1);
      } else {
        viewMode = 'date';
        render();
      }
      return;
    }
    if (t.dataset && t.dataset.day) {
      applyDate(curYear, curMonth, Number(t.dataset.day));
    }
  });
})();
</script>
"""


def _portal_html(page_kind: str, station_info: dict[str, Any] | None = None, *, show_popup: bool = False) -> str:
    """与真实广东电力交易平台一致的 Element UI + AntD 演练门户页面（无外部 CDN）。"""
    title_map = {
        "login": "广东电力市场交易系统 - 统一演练登录",
        "public": "广东电力市场交易系统 - 公有市场数据",
        "private": "广东电力市场交易系统 - 场站私有数据",
        "notice": "广东电力市场交易系统 - 运行日报(PDF)",
    }
    page_title = title_map.get(page_kind, "广东电力市场交易系统 - 统一演练站")
    user_greeting = (
        f"{station_info['org_name']}（{station_info['name']}），您好"
        if station_info
        else "未登录"
    )
    pin_table_rows = "".join(
        f"<tr><td><b>{meta['name']}</b> ({code})</td>"
        f"<td><code>{meta['pin']}</code></td>"
        f"<td><code>{meta['wifi_ssid']}</code></td>"
        f"<td><button type='button' class='el-button el-button--mini' onclick=\"document.getElementById('mock-pin').value='{meta['pin']}'\">填入</button></td></tr>"
        for code, meta in STATION_CATALOG.items()
    )

    if page_kind == "login":
        return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>{page_title}</title>
<style>
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:"Microsoft YaHei",-apple-system,BlinkMacSystemFont,sans-serif; background:linear-gradient(135deg,#071346,#1d4ed8); min-height:100vh; color:#17233d; display:flex; align-items:center; justify-content:center; padding:24px; }}
  .login-wrap {{ display:grid; grid-template-columns:410px 440px; gap:20px; align-items:start; max-width:900px; width:100%; }}
  @media (max-width: 880px) {{ .login-wrap {{ grid-template-columns:1fr; }} }}
  .login-box, .pin-card {{ background:#fff; border-radius:8px; padding:26px 28px; box-shadow:0 18px 42px rgba(7,19,70,.24); }}
  .login-box h2 {{ margin:0 0 6px; font-size:20px; color:#071346; }}
  .sub {{ font-size:12.5px; color:#64748b; margin-bottom:18px; }}
  .cert-tab {{ display:inline-block; padding:6px 14px; border-radius:4px; background:#eff6ff; color:#1d6fff; font-size:13px; font-weight:600; margin-bottom:14px; }}
  .el-form-item {{ margin-bottom:14px; }}
  .el-form-item__label {{ display:block; font-size:13px; color:#475569; margin-bottom:6px; }}
  .el-input__inner {{ width:100%; height:36px; padding:0 12px; border:1px solid #dcdfe6; border-radius:4px; font-size:13.5px; outline:none; transition:border-color .15s; }}
  .el-input__inner:focus {{ border-color:#409eff; }}
  .captcha-row {{ display:flex; gap:8px; align-items:center; }}
  .captcha img {{ height:36px; border:1px solid #dcdfe6; border-radius:4px; cursor:pointer; }}
  .ant-btn {{ width:100%; height:38px; border:1px solid #1d6fff; border-radius:4px; background:#1d6fff; color:#fff; font-size:14.5px; font-weight:500; cursor:pointer; }}
  .ant-btn:hover {{ background:#1554d6; }}
  .el-button {{ height:34px; padding:0 12px; border:1px solid #dcdfe6; border-radius:4px; background:#fff; color:#334155; cursor:pointer; font-size:12.5px; }}
  .el-button--mini {{ height:24px; padding:0 8px; font-size:11.5px; color:#1d6fff; border-color:#bfdbfe; background:#eff6ff; }}
  .msg {{ min-height:20px; margin:8px 0 10px; font-size:13px; color:#dc2626; }}
  .pin-card h3 {{ margin:0 0 8px; font-size:15px; color:#071346; }}
  .pin-card p {{ margin:0 0 12px; font-size:12.5px; color:#64748b; line-height:1.5; }}
  table {{ width:100%; border-collapse:collapse; font-size:12.5px; }}
  th, td {{ padding:6px 6px; border-bottom:1px solid #eef2f7; text-align:left; }}
  th {{ color:#64748b; font-weight:500; background:#f8fafc; }}
  code {{ background:#f1f5f9; padding:1px 5px; border-radius:4px; font-size:12px; color:#0f172a; }}
  .foot-links {{ margin-top:14px; display:flex; gap:14px; font-size:12.5px; }}
  .foot-links a {{ color:#1d6fff; text-decoration:none; }}
</style></head>
<body>
  <div class="login-wrap">
    <div class="login-box">
      <h2>广东电力市场交易系统</h2>
      <div class="sub">本地统一演练门户 · Element UI / AntD 真实组件结构</div>
      <div class="cert-tab">U-Key 证书登录（按证书密码区分场站）</div>
      <div class="el-form-item">
        <label class="el-form-item__label">证书密码 / PIN</label>
        <input id="mock-pin" class="el-input__inner" type="password" placeholder="输入场站证书密码（如 111111）" />
      </div>
      <div class="el-form-item captcha">
        <label class="el-form-item__label">图形验证码</label>
        <div class="captcha-row">
          <input id="mock-code" name="verifyCode" class="el-input__inner" style="flex:1;" placeholder="输入 4 位验证码" />
          <img id="captcha-img" alt="captcha" title="点击刷新验证码" />
          <button id="refresh-captcha" class="el-button" type="button">换一张</button>
        </div>
      </div>
      <div id="login-msg" class="msg"></div>
      <button id="mock-login" class="ant-btn" type="button">立即登录</button>
      <div class="foot-links">
        <a href="/mock/console">打开演练控制台 & 虚拟工作台</a>
        <a href="/portal/">旧版 /portal/ 演练页</a>
      </div>
    </div>

    <div class="pin-card">
      <h3>多场站证书密码对照表（无需实体 UKey）</h3>
      <p>用不同证书密码登录即可自动切入对应场站会话：所有场站都能导出公有数据，私有数据按登录场站严格隔离。</p>
      <table>
        <thead><tr><th>场站</th><th>证书密码</th><th>随身 WiFi</th><th></th></tr></thead>
        <tbody>{pin_table_rows}</tbody>
      </table>
    </div>
  </div>
  <script>
    let challengeId = '';
    const params = new URLSearchParams(location.search);
    const fixture = params.get('fixture') || '';
    async function loadCaptcha(prev) {{
      const q = new URLSearchParams();
      if (fixture) q.set('fixture', fixture);
      if (prev) q.set('previous', prev);
      const r = await fetch('/mock/api/captcha?' + q.toString());
      const d = await r.json();
      if (!r.ok) {{ document.getElementById('login-msg').textContent = d.detail || '验证码加载失败'; return; }}
      challengeId = d.id;
      document.getElementById('captcha-img').src = d.image;
    }}
    document.getElementById('captcha-img').onclick = () => loadCaptcha(challengeId);
    document.getElementById('refresh-captcha').onclick = () => loadCaptcha(challengeId);
    document.getElementById('mock-login').onclick = async () => {{
      const pin = document.getElementById('mock-pin').value;
      const code = document.getElementById('mock-code').value;
      const r = await fetch('/mock/api/login', {{
        method: 'POST',
        headers: {{'Content-Type': 'application/json'}},
        body: JSON.stringify({{pin, code, challengeId}})
      }});
      const d = await r.json();
      if (!r.ok) {{
        document.getElementById('login-msg').textContent = d.detail || '登录失败';
        if (r.status === 401) loadCaptcha(challengeId);
        return;
      }}
      localStorage.setItem('pfxh-token', d.token || 'mock-token');
      localStorage.setItem('pfxh-userInfo', JSON.stringify({{
        screenName: d.org_name || d.station_name || d.station,
        station: d.station,
        stationName: d.station_name || ''
      }}));
      location.href = '/mock/portal/public';
    }};
    loadCaptcha('');
  </script>
</body></html>"""

    popup_html = ""
    if show_popup:
        popup_html = """
        <div class="el-dialog__wrapper" id="mock-notice-dialog" style="position:fixed;inset:0;background:rgba(0,0,0,.38);display:flex;align-items:center;justify-content:center;z-index:2000;">
          <div class="el-dialog" style="width:420px;background:#fff;border-radius:6px;padding:18px 20px;box-shadow:0 12px 32px rgba(0,0,0,.2);">
            <div class="el-dialog__header" style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
              <span class="el-dialog__title" style="font-weight:600;font-size:15px;">系统重要公告</span>
              <button type="button" class="el-dialog__headerbtn" onclick="document.getElementById('mock-notice-dialog').remove()" style="border:0;background:transparent;cursor:pointer;font-size:18px;">×</button>
            </div>
            <div class="el-dialog__body" style="font-size:13px;color:#475569;line-height:1.6;">
              广东电力交易平台提醒：请各发电企业在规定窗口内完成日前申报及结算单核对。
            </div>
            <div class="el-dialog__footer" style="margin-top:14px;text-align:right;">
              <button type="button" class="el-button" onclick="document.getElementById('mock-notice-dialog').remove()">我知道了</button>
            </div>
          </div>
        </div>
        """

    if page_kind == "notice":
        main_content = """
        <section class="style-box">
          <div class="style-box-head">
            <div class="title"><span>信息披露 · 运行日报（PDF 附件）</span></div>
          </div>
          <div class="box-body">
            <div class="overview-fuc-box">
              <div class="overview-fuc-item">
                <span>业务日期</span>
                <div class="el-date-editor el-input el-input--small el-date-editor--date">
                  <input id="notice-date" class="el-input__inner" type="text" placeholder="选择日期 YYYY-MM-DD" />
                </div>
              </div>
              <div class="overview-fuc-item">
                <button id="notice-download" class="el-button exportBtnColor" type="button">下载日报 PDF</button>
              </div>
            </div>
            <div id="notice-msg" class="msg"></div>
          </div>
        </section>
        <script>
          const d0 = new Date(Date.now() - 86400000).toISOString().slice(0, 10);
          document.getElementById('notice-date').value = d0;
          document.getElementById('notice-download').onclick = () => {
            const day = document.getElementById('notice-date').value.trim() || d0;
            location.href = '/mock/api/notice/pdf?date=' + encodeURIComponent(day);
          };
        </script>
        """
    else:
        scope = "private" if page_kind == "private" else "public"
        heading = "结算管理 · 场站私有结算与现货数据" if scope == "private" else "现货交易 · 公有市场披露数据"
        main_content = f"""
        <section class="style-box">
          <div class="style-box-head">
            <div class="title"><span>{heading}</span></div>
            <div class="rightBut">
              <button id="market-export" class="el-button exportBtnColor" type="button" disabled>导出</button>
            </div>
          </div>
          <div class="box-body">
            <div class="dateBox overview-fuc-box">
              <div class="overview-fuc-item">
                <span>交易日期</span>
                <div class="el-date-editor el-input el-input--small el-date-editor--date">
                  <input id="market-date" class="el-input__inner" type="text" placeholder="选择交易日期" />
                </div>
              </div>
              <div class="overview-fuc-item">
                <button id="market-query" class="el-button" type="button">查询</button>
              </div>
            </div>
            <div id="market-msg" class="msg"></div>
            <table id="market-table" class="el-table">
              <thead><tr><th>场站代号</th><th>场站归属</th><th>机组</th><th>业务日期</th><th>时刻</th><th>电量(MWh)</th><th>电价(元/MWh)</th><th>预估电费(元)</th></tr></thead>
              <tbody class="el-table__body"></tbody>
            </table>
          </div>
        </section>
        <script>
          let currentTicket = '';
          const d0 = new Date(Date.now() - 86400000).toISOString().slice(0, 10);
          const dateEl = document.getElementById('market-date');
          dateEl.value = d0;
          document.getElementById('market-query').onclick = async () => {{
            currentTicket = '';
            document.getElementById('market-export').disabled = true;
            document.getElementById('market-msg').textContent = '查询中...';
            const r = await fetch('/mock/api/query', {{
              method: 'POST',
              headers: {{'Content-Type': 'application/json'}},
              body: JSON.stringify({{scope: '{scope}', date: dateEl.value.trim() || d0}})
            }});
            const d = await r.json();
            if (!r.ok) {{
              document.getElementById('market-msg').textContent = '错误 ' + r.status + ': ' + (d.detail || '查询失败');
              document.querySelector('#market-table tbody').innerHTML = '';
              return;
            }}
            currentTicket = d.ticket;
            document.getElementById('market-export').disabled = false;
            document.getElementById('market-msg').textContent = '共 ' + (d.rows || []).length + ' 条（归属：' + (d.owner_name || d.owner) + '）';
            document.querySelector('#market-table tbody').innerHTML = (d.rows || [])
              .map(x => `<tr><td>${{x.owner}}</td><td>${{x.owner_name || x.owner}}</td><td>${{x.unit || '-'}}</td><td>${{x.date}}</td><td>${{x.hour}}</td><td>${{x.amount}}</td><td>${{x.price}}</td><td>${{x.fee ?? '-'}}</td></tr>`)
              .join('');
          }};
          document.getElementById('market-export').onclick = () => {{
            if (!currentTicket) return;
            location.href = '/mock/api/export/' + encodeURIComponent(currentTicket);
          }};
        </script>
        """

    active_cls = lambda k: " is-active" if page_kind == k else ""
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>{page_title}</title>
<style>
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:"Microsoft YaHei",-apple-system,BlinkMacSystemFont,sans-serif; color:#17233d; background:#f5f7fb; }}
  .topbar {{ height:52px; display:flex; align-items:center; justify-content:space-between; padding:0 22px; color:#fff; background:#071346; }}
  .topbar-right {{ display:flex; align-items:center; gap:14px; font-size:13px; }}
  .topbar a {{ color:#93c5fd; text-decoration:none; font-size:12.5px; }}
  .layout {{ display:flex; min-height:calc(100vh - 52px); }}
  .el-menu {{ width:220px; margin:0; padding:12px 0; list-style:none; background:#fff; border-right:1px solid #e6e8ef; flex-shrink:0; }}
  .el-submenu__title {{ height:40px; line-height:40px; padding:0 18px; font-size:13px; font-weight:600; color:#475569; }}
  .el-menu-item {{ height:40px; line-height:40px; padding:0 18px 0 32px; cursor:pointer; font-size:13.5px; }}
  .el-menu-item a {{ display:block; color:#334155; text-decoration:none; }}
  .el-menu-item:hover, .el-menu-item.is-active {{ background:#eef4ff; }}
  .el-menu-item.is-active a {{ color:#1d6fff; font-weight:600; }}
  .main {{ flex:1; min-width:0; padding:18px 22px; }}
  .style-box {{ background:#fff; border-radius:6px; box-shadow:0 1px 6px rgba(7,19,70,.06); border:1px solid #eaecf0; }}
  .style-box-head {{ height:48px; padding:0 16px; display:flex; align-items:center; justify-content:space-between; border-bottom:1px solid #edf0f6; }}
  .style-box-head .title {{ font-size:15px; font-weight:600; color:#071346; }}
  .box-body {{ padding:16px; }}
  .overview-fuc-box {{ display:flex; align-items:center; gap:12px; flex-wrap:wrap; margin-bottom:12px; }}
  .overview-fuc-item {{ display:flex; align-items:center; gap:8px; font-size:13px; }}
  .el-input__inner {{ height:32px; width:190px; padding:0 10px; border:1px solid #dcdfe6; border-radius:4px; background:#fff; font-size:13px; }}
  .el-button {{ height:32px; padding:0 16px; border:1px solid #1d6fff; border-radius:4px; color:#fff; background:#1d6fff; cursor:pointer; font-size:13px; }}
  .el-button.exportBtnColor {{ background:#15c287; border-color:#15c287; }}
  .el-button:disabled {{ opacity:.45; cursor:not-allowed; }}
  .msg {{ min-height:20px; margin:8px 0 12px; font-size:13px; color:#475569; }}
  .el-table {{ width:100%; border-collapse:collapse; background:#fff; font-size:13px; }}
  .el-table th, .el-table td {{ border-bottom:1px solid #edf0f6; padding:9px 10px; text-align:left; }}
  .el-table th {{ background:#f8fafc; color:#475569; font-weight:600; }}
  .el-picker-panel.el-date-picker {{ position:absolute; z-index:999; width:310px; padding:12px; background:#fff; border:1px solid #dcdfe6; border-radius:4px; box-shadow:0 4px 16px rgba(0,0,0,.12); }}
  .el-date-picker__header {{ display:flex; align-items:center; justify-content:center; gap:8px; margin-bottom:8px; }}
  .el-date-picker__header-label {{ cursor:pointer; font-weight:600; font-size:14px; color:#303133; padding:0 4px; }}
  .el-picker-panel__icon-btn {{ border:0; background:transparent; cursor:pointer; color:#606266; font-size:14px; padding:2px 6px; }}
  .el-date-table, .el-year-table, .el-month-table {{ width:100%; border-collapse:collapse; }}
  .el-date-table th {{ color:#909399; font-weight:400; font-size:12px; padding:4px 0; text-align:center; }}
  .el-date-table td, .el-year-table td, .el-month-table td {{ text-align:center; padding:4px 2px; cursor:pointer; }}
  .el-date-table td.prev-month, .el-date-table td.next-month {{ color:#c0c4cc; }}
  .el-date-table span, .cell {{ display:inline-flex; align-items:center; justify-content:center; min-width:28px; height:28px; border-radius:14px; font-size:12.5px; color:inherit; text-decoration:none; }}
  td.available:hover span, .cell:hover {{ background:#ecf5ff; color:#409eff; }}
  td.current span, td.current .cell {{ color:#fff; background:#409eff; }}
</style></head>
<body>
  <div class="topbar">
    <b>广东电力市场交易系统 · 统一演练门户</b>
    <div class="topbar-right">
      <span id="portal-user-greeting">{user_greeting}</span>
      <a href="/mock/console">演练控制台</a>
      <a href="/mock/portal/login" onclick="fetch('/mock/api/logout',{{method:'POST'}})">切换场站/退出</a>
    </div>
  </div>
  <div class="layout">
    <ul class="el-menu">
      <li class="el-submenu">
        <div class="el-submenu__title">现货交易</div>
        <ul class="el-menu" style="width:auto;border:0;padding:0;">
          <li class="el-menu-item{active_cls('public')}"><a href="/mock/portal/public">公有市场数据</a></li>
          <li class="el-menu-item{active_cls('notice')}"><a href="/mock/portal/notice">运行日报（PDF）</a></li>
        </ul>
      </li>
      <li class="el-submenu">
        <div class="el-submenu__title">结算管理</div>
        <ul class="el-menu" style="width:auto;border:0;padding:0;">
          <li class="el-menu-item{active_cls('private')}"><a href="/mock/portal/private">场站私有数据</a></li>
        </ul>
      </li>
      <li class="el-submenu">
        <div class="el-submenu__title">演练工具</div>
        <ul class="el-menu" style="width:auto;border:0;padding:0;">
          <li class="el-menu-item"><a href="/mock/console">控制台 & 虚拟工作台</a></li>
          <li class="el-menu-item"><a href="/portal/">旧版 /portal/ 门户</a></li>
        </ul>
      </li>
    </ul>
    <main class="main">{main_content}</main>
  </div>
  {popup_html}
  {_ELEMENT_PICKER_JS}
</body></html>"""


def _console_html() -> str:
    return """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>Spider 统一演练控制台 & 虚拟工作台</title>
<style>
  * { box-sizing:border-box; }
  body { font-family:-apple-system,BlinkMacSystemFont,"Microsoft YaHei",sans-serif; background:#f5f6f4; margin:0; padding:24px; color:#1a1d21; }
  .wrap { max-width:980px; margin:0 auto; display:flex; flex-direction:column; gap:14px; }
  .card { background:#fff; border:1px solid #e7e8e3; border-radius:10px; padding:16px 20px; }
  .head { display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap; }
  .grid { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:10px 16px; margin-top:12px; }
  .slot-grid { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:10px; margin-top:12px; }
  .slot-box { border:1px solid #e5e7eb; border-radius:8px; padding:10px 12px; background:#fafbf9; display:flex; flex-direction:column; gap:6px; font-size:12.5px; }
  .slot-box.online { background:#f0fdf4; border-color:#bbf7d0; }
  .slot-box.sleep { background:#fffbeb; border-color:#fde68a; }
  label { display:flex; align-items:center; gap:6px; font-size:13px; }
  nav { display:flex; gap:14px; font-size:13px; flex-wrap:wrap; margin-top:8px; }
  nav a { color:#1f5fff; text-decoration:none; font-weight:500; }
  button { padding:6px 12px; border-radius:6px; border:1px solid #1f5fff; background:#1f5fff; color:#fff; cursor:pointer; font-size:12.5px; }
  button.ghost { background:#fff; color:#334155; border-color:#d0d5dd; }
  pre { background:#f8fafc; padding:10px; border-radius:6px; font-size:12px; overflow:auto; max-height:240px; }
  code { background:#f1f5f9; padding:1px 5px; border-radius:4px; font-size:12px; }
</style></head>
<body><div class="wrap">
  <div class="card">
    <div class="head">
      <h2 style="margin:0;">Spider 统一演练控制台（多场站 PIN + Element UI 门户 + 虚拟工作台）</h2>
      <button class="ghost" id="reset-btn" type="button">全部重置</button>
    </div>
    <nav>
      <a href="/mock/portal/login" target="_blank">演练登录页</a>
      <a href="/mock/portal/public" target="_blank">公有市场数据</a>
      <a href="/mock/portal/private" target="_blank">场站私有数据</a>
      <a href="/mock/portal/notice" target="_blank">运行日报 PDF</a>
      <a href="/portal/" target="_blank">旧版 /portal/</a>
      <a href="/mock/uploads" target="_blank">已收上传回执</a>
    </nav>
    <div style="margin-top:10px;font-size:12.5px;color:#59606b;">
      软件配置参考：站点地址 <code>http://127.0.0.1:8000/mock/portal/login</code> · 虚拟工作台地址 <code>http://127.0.0.1:8000/mock/workbench</code> · 上传地址 <code>http://127.0.0.1:8000</code>
    </div>
  </div>

  <div class="card">
    <div class="head">
      <strong>虚拟 WifiRack 六槽随身 WiFi（可模拟休眠 → EXE 调用唤醒 → 上线补采）</strong>
      <div style="display:flex;gap:8px;">
        <button class="ghost" id="sleep-all-btn" type="button">全部休眠</button>
        <button id="wake-all-btn" type="button">全部唤醒</button>
      </div>
    </div>
    <div class="slot-grid" id="slot-grid"></div>
  </div>

  <div class="card">
    <div class="head">
      <strong>故障注入与门户状态</strong>
      <button id="save-btn" type="button">保存配置</button>
    </div>
    <div class="grid">
      <label>默认场站（DEMO PIN）
        <select id="station"><option value="A">A 阳江明阳 (111111)</option><option value="B">B 阳西光伏 (222222)</option><option value="C">C 韶关浈江 (333333)</option><option value="D">D 蕴阳海风 (444444)</option><option value="E">E 惠州平海 (555555)</option><option value="F">F 湛江徐闻 (666666)</option><option value="">拔出UKey</option></select>
      </label>
      <label><input id="network_online" type="checkbox" /> 专网连通</label>
      <label>查询延迟(ms) <input id="query_delay_ms" type="number" min="0" max="10000" style="width:72px;" /></label>
      <label><input id="captcha_500" type="checkbox" /> 验证码 500</label>
      <label><input id="query_500" type="checkbox" /> 查询 500</label>
      <label><input id="gateway_400_once" type="checkbox" /> 一次性网关 400</label>
      <label><input id="empty_excel" type="checkbox" /> 导出空表头 Excel</label>
      <label><input id="partial_excel" type="checkbox" /> 导出残缺 Excel</label>
      <label><input id="corrupt_pdf" type="checkbox" /> 导出损坏 PDF</label>
      <label><input id="workbench_popup" type="checkbox" /> 弹出公告弹窗</label>
    </div>
  </div>
  <div class="card"><strong>实时状态 & 工作台唤醒记录</strong><pre id="state-pre"></pre></div>
</div>
<script>
  const ids = ['station','network_online','query_delay_ms','captcha_500','query_500','gateway_400_once','empty_excel','partial_excel','corrupt_pdf','workbench_popup'];
  async function toggleSlot(slotId, online) {
    await fetch(`/mock/workbench/api/slot/${slotId}/${online ? 'online' : 'sleep'}`, { method: 'POST' });
    await load();
  }
  window.toggleSlot = toggleSlot;
  async function load() {
    const d = await (await fetch('/mock/api/state')).json();
    document.getElementById('state-pre').textContent = JSON.stringify(d, null, 2);
    for (const k of ids) {
      const el = document.getElementById(k);
      if (!el) continue;
      if (el.type === 'checkbox') el.checked = Boolean(d.config[k]);
      else el.value = String(d.config[k] ?? '');
    }
    const grid = document.getElementById('slot-grid');
    grid.innerHTML = (d.workbench_slots || []).map(s => `
      <div class="slot-box ${s.wifiOnline ? 'online' : 'sleep'}">
        <div class="head">
          <b>槽${s.slot} · ${s.name}</b>
          <span style="font-weight:600;color:${s.wifiOnline ? '#15803d' : '#b45309'}">${s.wifiOnline ? '在线 ' + s.rssi + 'dBm' : '休眠（搜不到）'}</span>
        </div>
        <div>WiFi: <code>${s.ssid}</code> · PIN: <code>${s.pin}</code></div>
        <div style="display:flex;gap:6px;margin-top:2px;">
          <button class="ghost" type="button" onclick="toggleSlot(${s.slot}, false)">设为休眠</button>
          <button type="button" onclick="toggleSlot(${s.slot}, true)">唤醒上线</button>
        </div>
      </div>
    `).join('');
  }
  document.getElementById('save-btn').onclick = async () => {
    const body = {};
    for (const k of ids) {
      const el = document.getElementById(k);
      if (el.type === 'checkbox') body[k] = el.checked;
      else if (el.type === 'number') body[k] = Number(el.value || 0);
      else body[k] = el.value;
    }
    await fetch('/mock/api/config', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
    await load();
  };
  document.getElementById('reset-btn').onclick = async () => {
    await fetch('/mock/api/reset', { method: 'POST' });
    await load();
  };
  document.getElementById('sleep-all-btn').onclick = async () => {
    for (let i = 1; i <= 6; i++) await fetch(`/mock/workbench/api/slot/${i}/sleep`, { method: 'POST' });
    await load();
  };
  document.getElementById('wake-all-btn').onclick = async () => {
    await fetch('/mock/workbench/api/wake-all', { method: 'POST' });
    await load();
  };
  load();
  setInterval(load, 4000);
</script></body></html>"""


def mount_unified_portal(app: FastAPI, *, upload_dir: Path | None = None) -> dict[str, Any]:
    """把统一演练门户、虚拟工作台与内置上传接收端挂载到 mock_site FastAPI 实例。"""
    state: dict[str, Any] = {
        "config": _default_config(),
        "sessions": {},
        "challenges": {},
        "uploads": {},
        "workbench_slots": _default_workbench_slots(),
        "workbench_events": [],
        "pin_failures": {},
        "upload_dir": upload_dir or (Path(tempfile.gettempdir()) / "spider_unified_mock_uploads"),
    }
    state["upload_dir"].mkdir(parents=True, exist_ok=True)

    def _invalidate() -> None:
        state["sessions"].clear()
        state["challenges"].clear()

    def _require_access(*, allow_empty_station: bool = False) -> None:
        cfg = state["config"]
        if not cfg["network_online"]:
            raise HTTPException(status_code=403, detail="专网未连接（模拟）")
        if not allow_empty_station and not cfg["station"]:
            raise HTTPException(status_code=409, detail="模拟 UKey 已拔出")

    def _require_session(request: Request) -> dict[str, Any]:
        _require_access()
        sid = request.cookies.get("mock_portal_session", "")
        sess = state["sessions"].get(sid)
        if not sess:
            raise HTTPException(status_code=401, detail="当前场站未登录或已切站")
        # 用 DEMO 登录的会话受控制台 station 开关约束；用专属场站 PIN 登录的会话绑定对应场站
        if sess.get("pin_mode") == "demo" and sess.get("station") != state["config"]["station"]:
            raise HTTPException(status_code=401, detail="当前场站未登录或已切站")
        return sess

    @app.get("/mock/console", response_class=HTMLResponse)
    async def mock_console() -> HTMLResponse:
        return HTMLResponse(_console_html())

    @app.get("/mock/portal/{page_kind}", response_class=HTMLResponse)
    async def mock_portal_page(page_kind: str, request: Request) -> HTMLResponse:
        if page_kind not in {"login", "public", "private", "notice"}:
            raise HTTPException(status_code=404, detail="未知演练页面")
        sid = request.cookies.get("mock_portal_session", "")
        sess = state["sessions"].get(sid)
        st_code = sess.get("station") if sess else None
        st_info = STATION_CATALOG.get(st_code) if st_code else None
        return HTMLResponse(
            _portal_html(
                page_kind,
                st_info,
                show_popup=bool(state["config"].get("workbench_popup")) and page_kind != "login",
            )
        )

    @app.get("/mock/api/stations")
    async def mock_stations() -> dict[str, Any]:
        """返回 6 座内置演练场站档案（含证书密码与随身 WiFi SSID，便于快速导入软件测试）。"""
        return {
            "stations": [
                {
                    "id": meta["id"],
                    "code": code,
                    "slot": meta["slot"],
                    "name": meta["name"],
                    "orgName": meta["org_name"],
                    "certPassword": meta["pin"],
                    "wifiSsid": meta["wifi_ssid"],
                    "wifiPassword": f"pass-{meta['pin']}",
                }
                for code, meta in STATION_CATALOG.items()
            ]
        }

    @app.get("/mock/api/state")
    async def mock_state(request: Request) -> dict[str, Any]:
        sid = request.cookies.get("mock_portal_session", "")
        sess = state["sessions"].get(sid)
        slots_view = [
            {
                **slot,
                "pin": STATION_CATALOG[slot["station"]]["pin"],
            }
            for slot in state["workbench_slots"]
        ]
        return {
            "config": dict(state["config"]),
            "logged_in_station": sess.get("station") if sess else None,
            "logged_in_org": (STATION_CATALOG.get(sess["station"], {}).get("org_name") if sess else None),
            "upload_count": len(state["uploads"]),
            "pin_failures": dict(state["pin_failures"]),
            "workbench_slots": slots_view,
            "workbench_events": state["workbench_events"][-12:],
        }

    @app.post("/mock/api/config")
    async def mock_update_config(payload: dict[str, Any]) -> dict[str, Any]:
        cfg = state["config"]
        prev_station = cfg["station"]
        prev_net = cfg["network_online"]
        for key, val in payload.items():
            if key not in cfg:
                raise HTTPException(status_code=400, detail=f"未知配置项: {key}")
            if key == "station":
                s = str(val or "").strip().upper()
                if s and s not in DEMO_STATIONS:
                    raise HTTPException(status_code=400, detail="station 必须为 A-F 或空")
                cfg[key] = s
            elif key in {"query_delay_ms", "wake_delay_ms"}:
                cfg[key] = max(0, min(10000, int(val)))
            else:
                cfg[key] = bool(val)
        if cfg["station"] != prev_station or cfg["network_online"] != prev_net:
            _invalidate()
        return {"ok": True, "config": dict(cfg)}

    @app.post("/mock/api/reset")
    async def mock_reset() -> dict[str, Any]:
        state["config"] = _default_config()
        state["workbench_slots"] = _default_workbench_slots()
        state["workbench_events"].clear()
        state["pin_failures"].clear()
        _invalidate()
        state["uploads"].clear()
        return {"ok": True, "config": dict(state["config"])}

    @app.get("/mock/api/captcha")
    async def mock_captcha(fixture: str = "", previous: str = "") -> dict[str, Any]:
        _require_access()
        if state["config"]["captcha_500"]:
            raise HTTPException(status_code=500, detail="演练故障：验证码接口 500")
        if previous:
            state["challenges"].pop(previous, None)
        code = "4826" if fixture == "workflow" else "".join(secrets.choice("23456789ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(4))
        cid = secrets.token_hex(12)
        state["challenges"][cid] = {"code": code, "used": False, "expires": time.time() + 300}
        return {"id": cid, "image": _make_captcha_png_b64(code)}

    @app.post("/mock/api/login")
    async def mock_login(payload: dict[str, Any], response: Response) -> dict[str, Any]:
        _require_access()
        pin = str(payload.get("pin") or "").strip()
        if pin in PIN_TO_STATION:
            station = PIN_TO_STATION[pin]
            pin_mode = "station_pin"
        elif pin == DEFAULT_PIN:
            station = state["config"]["station"]
            pin_mode = "demo"
        else:
            st_key = state["config"]["station"] or "unknown"
            state["pin_failures"][st_key] = int(state["pin_failures"].get(st_key, 0)) + 1
            raise HTTPException(
                status_code=401,
                detail="证书密码(PIN)错误（支持场站密码 111111~666666 或测试 PIN: DEMO）",
            )

        cid = str(payload.get("challengeId") or "")
        ch = state["challenges"].get(cid)
        if not ch or ch["used"] or ch["expires"] < time.time():
            raise HTTPException(status_code=401, detail="验证码已失效")
        ch["used"] = True
        if str(payload.get("code") or "").strip().upper() != ch["code"]:
            raise HTTPException(status_code=401, detail="验证码错误")
        sid = secrets.token_hex(16)
        meta = STATION_CATALOG.get(station) or STATION_CATALOG["A"]
        state["sessions"][sid] = {
            "station": station,
            "pin_mode": pin_mode,
            "query": None,
            "pending": "",
        }
        response.set_cookie("mock_portal_session", sid, httponly=True, path="/")
        return {
            "ok": True,
            "station": station,
            "station_name": meta["name"],
            "org_name": meta["org_name"],
            "token": f"mock-token-{station}-{sid[:8]}",
        }

    @app.post("/mock/api/logout")
    async def mock_logout(request: Request, response: Response) -> dict[str, Any]:
        sid = request.cookies.get("mock_portal_session", "")
        state["sessions"].pop(sid, None)
        response.delete_cookie("mock_portal_session", path="/")
        return {"ok": True}

    @app.post("/mock/api/query")
    async def mock_query(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
        sess = _require_session(request)
        cfg = state["config"]
        if cfg["gateway_400_once"]:
            cfg["gateway_400_once"] = False
            raise HTTPException(status_code=400, detail="模拟瑞数网关 400（一次性故障，重试后恢复）")
        scope = str(payload.get("scope") or "public").strip()
        target_date = str(payload.get("date") or "").strip()
        if scope not in {"public", "private"}:
            raise HTTPException(status_code=400, detail="scope 必须为 public 或 private")
        try:
            date.fromisoformat(target_date)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="日期格式无效") from exc

        ticket = secrets.token_hex(12)
        sess["pending"] = ticket
        sess["query"] = None
        if cfg["query_delay_ms"] > 0:
            await asyncio.sleep(cfg["query_delay_ms"] / 1000.0)
        _require_session(request)
        if sess["pending"] != ticket:
            raise HTTPException(status_code=409, detail="已有更新的查询")
        if cfg["query_500"]:
            raise HTTPException(status_code=500, detail="演练故障：查询接口 500")

        rows = _build_market_rows(scope, target_date, sess["station"])
        meta = STATION_CATALOG.get(sess["station"]) or STATION_CATALOG["A"]
        owner = sess["station"] if scope == "private" else "公有"
        owner_name = meta["name"] if scope == "private" else "公有"
        sess["query"] = {
            "ticket": ticket,
            "scope": scope,
            "date": target_date,
            "owner": owner,
            "owner_name": owner_name,
            "rows": rows,
        }
        return {
            "ticket": ticket,
            "scope": scope,
            "date": target_date,
            "owner": owner,
            "owner_name": owner_name,
            "rows": rows,
        }

    @app.get("/mock/api/export/{ticket}")
    async def mock_export(ticket: str, request: Request) -> StreamingResponse:
        sess = _require_session(request)
        q = sess.get("query")
        if not q or q.get("ticket") != ticket:
            raise HTTPException(status_code=409, detail="请先执行有效查询")
        cfg = state["config"]
        content = _build_excel_bytes(
            q["scope"],
            q["date"],
            q["rows"],
            empty_excel=bool(cfg["empty_excel"]),
            partial_excel=bool(cfg["partial_excel"]),
        )
        owner_tag = "common" if q["scope"] == "public" else q["owner"]
        filename = f"{q['scope']}-{owner_tag}-{q['date']}.xlsx"
        return StreamingResponse(
            io.BytesIO(content),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/mock/api/notice/pdf")
    async def mock_notice_pdf(request: Request, date: str = "") -> Response:
        sess = _require_session(request)
        day = date.strip() or datetime.now().strftime("%Y-%m-%d")
        ascii_name = f"daily_notice_{day}.pdf"
        utf8_name = quote(f"运行日报_{day}.pdf")
        disp = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{utf8_name}"
        if state["config"]["corrupt_pdf"]:
            html_err = b"<html><body><h1>502 Bad Gateway</h1></body></html>"
            return Response(
                content=html_err,
                media_type="application/pdf",
                headers={"Content-Disposition": disp},
            )
        pdf_bytes = _build_valid_pdf("Daily Operation Report", day, sess["station"])
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": disp},
        )

    # ── 虚拟 WifiRack 工作台 HTTP API（完全兼容 WorkbenchClient，演练休眠 → 唤醒 → 连网闭环） ──

    def _log_wb_event(text: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        state["workbench_events"].append(f"[{ts}] {text}")
        if len(state["workbench_events"]) > 50:
            state["workbench_events"] = state["workbench_events"][-50:]

    state.setdefault("workbench_jobs", {})
    state.setdefault("workbench_job_seq", 0)
    state.setdefault("workbench_time_epoch", 0)

    def _serialize_wb_slot(slot: dict[str, Any]) -> dict[str, Any]:
        out = dict(slot)
        out["id"] = int(out.get("id") or out.get("slot") or 0)
        out["slot"] = out["id"]
        return out

    @app.get("/mock/workbench/api/status")
    async def mock_wb_status() -> dict[str, Any]:
        return {
            "ok": True,
            "mode": "mock_workbench",
            "transport": "http",
            "busVolts": 5.08,
            "timeValid": bool(state.get("workbench_time_epoch")),
            "timeEpoch": int(state.get("workbench_time_epoch") or 0),
            "slots": [_serialize_wb_slot(s) for s in state["workbench_slots"]],
        }

    @app.post("/mock/workbench/api/time")
    async def mock_wb_sync_time(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        body = payload or {}
        epoch = int(body.get("epoch") or time.time())
        state["workbench_time_epoch"] = epoch
        _log_wb_event(f"已同步工作台时间 epoch={epoch}")
        return {"ok": True, "epoch": epoch, "timeValid": True}

    @app.get("/mock/workbench/api/job")
    async def mock_wb_get_job(id: int = 0) -> dict[str, Any]:
        job = state["workbench_jobs"].get(int(id))
        if not job:
            raise HTTPException(status_code=404, detail=f"任务 #{id} 不存在")
        return dict(job)

    @app.post("/mock/workbench/api/slot/{slot_id}/charge")
    async def mock_wb_slot_charge(slot_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        body = payload or {}
        on = bool(body.get("on", True))
        for slot in state["workbench_slots"]:
            if int(slot["slot"]) == slot_id:
                slot["charging"] = on
                _log_wb_event(f"槽{slot_id}({slot['ssid']}) 磁吸供电 -> {'开启' if on else '关闭'}")
                return {"ok": True, "slotId": slot_id, "charging": on, "slot": dict(slot)}
        raise HTTPException(status_code=404, detail="槽位不存在")

    @app.post("/mock/workbench/api/slot/{slot_id}/{action}")
    async def mock_wb_toggle_slot(slot_id: int, action: str) -> dict[str, Any]:
        if action not in {"online", "sleep"}:
            raise HTTPException(status_code=400, detail="action 必须为 online 或 sleep")
        for slot in state["workbench_slots"]:
            if int(slot["slot"]) == slot_id:
                slot["wifiOnline"] = action == "online"
                _log_wb_event(f"控制台手动设置 槽{slot_id}({slot['ssid']}) -> {'在线' if slot['wifiOnline'] else '休眠'}")
                return {"ok": True, "slot": dict(slot)}
        raise HTTPException(status_code=404, detail="槽位不存在")

    async def _do_mock_wake(payload: dict[str, Any], *, prewake: bool = False) -> dict[str, Any]:
        ssid = str(payload.get("ssid") or "").strip()
        name = str(payload.get("name") or "").strip()
        slot_num = int(payload.get("slot") or 0)
        target = next(
            (
                s
                for s in state["workbench_slots"]
                if (slot_num and int(s["slot"]) == slot_num)
                or (ssid and s["ssid"] == ssid)
                or (name and s["name"] == name)
            ),
            None,
        )
        if target is None:
            _log_wb_event(f"收到{'预' if prewake else ''}唤醒请求 {ssid or name}：未找到匹配槽位")
            return {
                "ok": False,
                "done": True,
                "online": False,
                "status": "not_found",
                "targetSsid": ssid,
                "ssid": ssid,
                "slotId": 0,
                "message": f"工作台未找到热点 {ssid or name}",
            }
        was_online = bool(target["wifiOnline"])
        if not was_online:
            delay_ms = int(state["config"].get("wake_delay_ms") or 0)
            if delay_ms > 0:
                await asyncio.sleep(min(delay_ms, 5000) / 1000.0)
            target["wifiOnline"] = True
            target["lastWakeAt"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            _log_wb_event(
                f"EXE 触发{'预' if prewake else ''}唤醒 槽{target['slot']}({target['ssid']}) -> 模拟按键唤醒成功上线"
            )
            status = "woke"
            msg = f"槽{target['slot']}({target['ssid']}) 已唤醒上线"
        else:
            _log_wb_event(f"EXE 查询 槽{target['slot']}({target['ssid']}) -> 已在线无需按键")
            status = "already_online"
            msg = f"槽{target['slot']}({target['ssid']}) 已在线"
        state["workbench_job_seq"] = int(state.get("workbench_job_seq") or 0) + 1
        job_id = state["workbench_job_seq"]
        result_doc = {
            "ok": True,
            "done": True,
            "online": True,
            "jobId": job_id,
            "status": status,
            "targetSsid": target["ssid"],
            "ssid": target["ssid"],
            "slotId": target["slot"],
            "slot_id": target["slot"],
            "rssi": target["rssi"],
            "message": msg,
        }
        state["workbench_jobs"][job_id] = dict(result_doc)
        if state["config"].get("async_wake_jobs"):
            return {
                "ok": True,
                "done": False,
                "jobId": job_id,
                "status": "queued",
                "targetSsid": target["ssid"],
                "slotId": target["slot"],
                "message": f"已入队唤醒任务 #{job_id}",
            }
        return result_doc

    @app.post("/mock/workbench/api/wake")
    async def mock_wb_wake(payload: dict[str, Any]) -> dict[str, Any]:
        return await _do_mock_wake(payload, prewake=False)

    @app.post("/mock/workbench/api/prewake")
    async def mock_wb_prewake(payload: dict[str, Any]) -> dict[str, Any]:
        return await _do_mock_wake(payload, prewake=True)

    @app.post("/mock/workbench/api/wake-all")
    async def mock_wb_wake_all() -> dict[str, Any]:
        for slot in state["workbench_slots"]:
            slot["wifiOnline"] = True
            slot["lastWakeAt"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _log_wb_event("全部 6 槽已唤醒上线")
        return {"ok": True, "done": True, "status": "woke", "slots": [dict(s) for s in state["workbench_slots"]]}

    @app.post("/mock/workbench/api/discover")
    async def mock_wb_discover() -> dict[str, Any]:
        _log_wb_event("执行全槽动态认槽：6/6 槽位已识别")
        return {"ok": True, "done": True, "status": "done", "slots": [dict(s) for s in state["workbench_slots"]]}

    async def _sync_wb_profiles(payload: dict[str, Any]) -> dict[str, Any]:
        profiles = payload.get("profiles") or []
        for idx, item in enumerate(profiles[: len(state["workbench_slots"])]):
            if isinstance(item, dict):
                ssid = str(item.get("wifiSsid") or item.get("ssid") or "").strip()
                name = str(item.get("name") or "").strip()
                if ssid:
                    state["workbench_slots"][idx]["ssid"] = ssid
                if name:
                    state["workbench_slots"][idx]["name"] = name
        _log_wb_event(f"已同步 {len(profiles)} 条场站档案到虚拟工作台")
        return {"ok": True, "synced": len(profiles), "count": len(profiles)}

    @app.post("/mock/workbench/api/sync-profiles")
    async def mock_wb_sync_profiles_v2(payload: dict[str, Any]) -> dict[str, Any]:
        return await _sync_wb_profiles(payload)

    @app.post("/mock/workbench/api/profiles/sync")
    async def mock_wb_sync_profiles(payload: dict[str, Any]) -> dict[str, Any]:
        return await _sync_wb_profiles(payload)

    # ── 内置本地上传接收端（兼容 workshop_uploader.py，无需另起 Node 进程） ──
    @app.post("/guangdong/data/upload")
    async def mock_receive_upload(
        request: Request,
        file: UploadFile = File(...),
        relativePath: str = Form("/upload/publicData"),
    ) -> JSONResponse:
        raw = await file.read()
        digest = hashlib.sha256(raw).hexdigest()
        out_path: Path = state["upload_dir"] / f"{digest}_{Path(file.filename or 'file.bin').name}"
        out_path.write_bytes(raw)
        base = str(request.base_url).rstrip("/")
        remote_url = f"{base}/mock/uploads/{digest}"
        rec = {
            "sha256": digest,
            "filename": file.filename or "file.bin",
            "relativePath": relativePath,
            "size": len(raw),
            "url": remote_url,
            "path": str(out_path),
            "uploaded_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        state["uploads"][digest] = rec
        return JSONResponse({"code": 0, "msg": "ok", "data": rec})

    @app.get("/mock/uploads")
    async def mock_list_uploads() -> dict[str, Any]:
        return {"count": len(state["uploads"]), "items": list(state["uploads"].values())}

    @app.get("/mock/uploads/{sha256}")
    async def mock_download_upload(sha256: str) -> Response:
        rec = state["uploads"].get(sha256)
        if not rec:
            raise HTTPException(status_code=404, detail="未找到上传文件")
        p = Path(rec["path"])
        if not p.exists():
            raise HTTPException(status_code=404, detail="文件已清理")
        return Response(content=p.read_bytes(), media_type="application/octet-stream")

    return state
