# Spider 唯一统一模拟站（广东交易中心 + 多场站 PIN + 虚拟 6 槽工作站 + 上传接收端）

本目录是 `spider` **唯一**的本地模拟测试服务（纯 Python FastAPI，直接复用 `spider/.venv`，零 Node 依赖、零外部 CDN）。访问根路径 `/` 与 `/login` 均直接进入统一演练登录页 `/mock/portal/login`。

## 一条命令启动

```bash
cd /Users/jayden/Desktop/YUNYAO/中广核/code/spider
.venv/bin/python mock_site/main.py
# 指定端口：PORT=8010 .venv/bin/python mock_site/main.py
```

## 覆盖的全部测试场景

| 入口 | 用途 |
| --- | --- |
| `GET /` / `GET /mock/portal/login` | 多场站证书登录页（PIN `111111`~`666666` 对应 A–F 六座场站，右侧自带一键填入对照表；`?fixture=workflow` 验证码固定 `4826`） |
| `GET /console` / `GET /mock/console` | 演练控制台与虚拟 6 槽工作站：控制 6 个随身 WiFi 槽位休眠/唤醒、专网通断、验证码 500、查询 500、一次性网关 400、空表头/残缺 Excel、损坏 PDF、查询延迟 |
| `GET /mock/portal/public` | 公有市场数据查询与 Excel 导出（Element UI 日历弹框，6 站一致） |
| `GET /mock/portal/private` | 场站私有数据查询与 Excel 导出（按登录场站 PIN 严格隔离） |
| `GET /mock/portal/notice` | 运行日报 PDF 附件下载（支持正常 `%PDF-1.4` 与伪装 HTML 损坏 PDF 演练） |
| `/mock/workbench/api/*` | 虚拟 WifiRack v11 工作站 HTTP 协议（唤醒、预唤醒、校时、槽位状态与唤醒记录） |
| `POST /guangdong/data/upload` | 内置本地上传接收端（兼容 `workshop_uploader`，支持 `GET /mock/uploads/{sha256}` 逐字节核对） |
| `mock_site/workflows/*.yml` | 开箱即用的登录、公有 Excel、私有 Excel、运行日报 PDF 演练工作流模板 |
