# Spider 唯一统一模拟站（客户生产 YML 全路径还原 + EasyCaptcha + 虚拟 6 槽工作站 + 上传接收端）

本目录是 `spider` **唯一**的本地模拟测试服务（纯 Python FastAPI，直接复用 `spider/.venv`，零 Node 依赖、零外部 CDN）。访问根路径 `/` 直接进入按客户全部生产 YML 还原的广东电力市场交易系统门户首页 `/portal/#/home`。

## 一条命令启动

```bash
cd /Users/jayden/Desktop/YUNYAO/中广核/code/spider
.venv/bin/python mock_site/main.py
# 指定端口与监听地址：HOST=0.0.0.0 PORT=18800 .venv/bin/python mock_site/main.py
```

## 完整客户 YML 还原链路

1. **门户首页 (`GET /` → `/portal/#/home`)**：顶部 Ant Design 导航免登录支持「资讯公告 → 市场运行报告（45 天运行日报 PDF）」「市场行情 → 交易行情（地区分布 / 价格曲线 / 中长期月份）」「信息披露 → 发电企业（企业性质筛选 + Excel 导出）」，右上角提供 **`登 录`** 弹窗（证书登录 + 130×48 真实 PNG 验证码 + `pfxh-token`）；
2. **发电企业工作台 (`/portal/#/powerEnterprise`)**：证书登录后进入，含 **现货交易 / 结算管理 / 中长期交易 / 中长期交易（灾备）** 四大业务入口；
3. **现货子系统 (`/pfxh/stc/check`)**：完整还原 `首页`（负荷信息、现货分日出清量价按日/按月、分时分类型出清电量日前/实时）、`组织中心`（日前/实时节点电价、统一结算价、日前交易结果、实际运行结果）、`披露中心`（预测/实际信息披露查询），全部导出真实 `openpyxl` `.xlsx`；
4. **结算子系统 (`/pfjs/stc/check`)**：完整还原 `账单中心`（日清算概览、月结算概览、月结算正式结果查询 `month_only`）与快捷入口 `日清算结果查询`（起止双日期 + 导出 + 结算单下载）；
5. **中长期交易日历 (`/pfjy/calendar`)**：月 / 周 / 日视图 + 实时 `findTradeCalendar` 周明细接口，兼容 `extract_calendar_month_weeks` 输出 CSV。

## 全部入口速查

| 入口 | 用途 |
| --- | --- |
| `GET /` → `/portal/#/home` | 客户生产 YML 还原门户首页（顶部导航、运行日报预览、登录弹窗） |
| `/portal/#/powerEnterprise` | 发电企业工作台（现货交易 / 结算管理 / 中长期交易入口） |
| `/pfxh/stc/check` | 现货交易子系统（7 视图 + Element UI 日历 + 真实 `.xlsx` 导出） |
| `/pfjs/stc/check` | 结算管理子系统（4 视图 + 月份选择器 + 结算单下载） |
| `/pfjy/calendar` | 中长期交易日历（周视图 + `/pfjy/tradeCalendarOut/findTradeCalendar`） |
| `/portal/#/home/marketOperateOrg/publicInfo/transaction` | 市场行情 / 交易行情（ECharts 地区分布 / 价格曲线 / 中长期表格） |
| `/portal/#/homeInfoDisclosure/InformationDisclosureService` | 信息披露 / 发电企业（国有企业筛选 + `.xlsx` 导出） |
| `GET /console` / `GET /mock/console` | 演练控制台与虚拟 6 槽工作站（休眠/唤醒、专网通断、故障注入、上传记录） |
| `/mock/workbench/api/*` | 虚拟 WifiRack v11 工作站 HTTP 协议 |
| `POST /guangdong/data/upload` | 内置本地上传接收端（支持 `GET /mock/uploads` 查看记录与核对） |
