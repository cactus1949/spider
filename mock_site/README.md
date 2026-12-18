# Spider 唯一统一模拟站（广东交易中心官方链路 + EasyCaptcha + 虚拟 6 槽工作站 + 上传接收端）

本目录是 `spider` **唯一**的本地模拟测试服务（纯 Python FastAPI，直接复用 `spider/.venv`，零 Node 依赖、零外部 CDN）。访问根路径 `/` 直接进入广东电力市场交易系统门户首页 `/mock/portal/home`，完整还原官方登录与工作台导航链路。

## 一条命令启动

```bash
cd /Users/jayden/Desktop/YUNYAO/中广核/code/spider
.venv/bin/python mock_site/main.py
# 指定端口：PORT=8010 .venv/bin/python mock_site/main.py
```

## 完整官方模拟链路

1. **门户首页 (`GET /` → `/mock/portal/home`)**：含市场行情、运行日报与右上角 **`登 录`** 按钮；
2. **双 Tab 登录页 (`/mock/portal/login`)**：提供 **`密码登录`** 与 **`证书登录`** 两个 Tab，右侧保留 6 场站证书密码对照表（PIN `111111`~`666666`），验证码为与官方一致的 `130×48` 3D 镂空彩字 + 双贝塞尔干扰线 + 双空心圆 EasyCaptcha 样式（真 `ddddocr` 自动识别），并带协议勾选框；
3. **发电企业工作台 (`/mock/portal/workbench`)**：登录后进入业务系统导航台，含 **现货交易 / 结算管理 / 中长期交易 / 信息披露** 四大模块卡片，并提供 **公有数据直达 / 私有数据直达** 快捷入口；
4. **业务查询与导出 (`/mock/portal/public`, `/mock/portal/private`, `/mock/portal/notice`)**：Element UI 日历弹框、查询与 Excel/PDF 导出（按场站 PIN 严格隔离私有数据）。

## 全部入口速查

| 入口 | 用途 |
| --- | --- |
| `GET /` / `GET /mock/portal/home` | 门户首页（右上角「登 录」入口、公告与公有市场概览） |
| `GET /login` / `GET /mock/portal/login` | 双 Tab（密码登录 / 证书登录）+ 官方同款 EasyCaptcha + 6 场站 PIN 表（`?fixture=workflow` 首图固定 `4826` 兼容旧测试） |
| `GET /workbench` / `GET /mock/portal/workbench` | 登录后发电企业工作台（现货交易 / 结算管理 / 中长期交易 / 信息披露 + 公/私有直达） |
| `GET /console` / `GET /mock/console` | 演练控制台与虚拟 6 槽工作站（休眠/唤醒、专网通断、500/400/空表/残缺/损坏 PDF 故障注入） |
| `GET /mock/portal/public` / `private` / `notice` | 公有市场数据、场站私有结算数据（隔离）、运行日报 PDF |
| `/mock/workbench/api/*` | 虚拟 WifiRack v11 工作站 HTTP 协议 |
| `POST /guangdong/data/upload` | 内置本地上传接收端（支持 `GET /mock/uploads/{sha256}` 逐字节核对） |
| `mock_site/workflows/*.yml` | 开箱即用模板（含 `login_official_flow.yml` 官方完整链路 + `ddddocr` 自动识别示例） |
