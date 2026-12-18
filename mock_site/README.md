# Spider 唯一统一模拟站（广东交易中心 + 多场站故障演练 + 上传接收端）

本目录是 `spider` 唯一的本地模拟测试服务（纯 Python FastAPI，直接复用 `spider/.venv`，零 Node 依赖、零外部 CDN）。

## 一条命令启动

```bash
cd /Users/jayden/Desktop/YUNYAO/中广核/code/spider
.venv/bin/python mock_site/main.py
# 指定端口：PORT=18800 .venv/bin/python mock_site/main.py
```

## 覆盖的全部测试场景

| 入口 | 用途 |
| --- | --- |
| `GET /mock/console` | 演练控制台：切换 6 个虚拟场站（A–F / 拔出 UKey）、专网通断、验证码 500、查询 500、一次性网关 400、空表头 Excel、残缺 Excel、损坏 PDF、查询延迟 |
| `GET /mock/portal/login` | PIN (`DEMO`) + 图形验证码登录（`?fixture=workflow` 固定 `4826`） |
| `GET /mock/portal/public` | 公有市场数据查询与 Excel 导出（6 站一致，支持空表/残缺演练） |
| `GET /mock/portal/private` | 场站私有数据查询与 Excel 导出（按当前场站隔离，拔 UKey/切站即刻失效） |
| `GET /mock/portal/notice` | 运行日报 PDF 附件下载（支持正常 `%PDF-1.4` 与伪装 HTML 损坏 PDF 演练） |
| `POST /guangdong/data/upload` | 内置本地上传接收端（兼容 `workshop_uploader`，支持 `GET /mock/uploads/{sha256}` 逐字节核对） |
| `GET /portal/` `/pfxh/stc/check` `/pfjs/stc/check` `/pfxh/stc/stale` | 广东交易中心真实 DOM、Element/Antd 日期面板、半登录 `pfxh-token`、瑞数网关 400 自愈、412 重登、`api_fallback` 回归 |
| `mock_site/workflows/*.yml` | 开箱即用的登录、公有 Excel、私有 Excel、运行日报 PDF 四份演练工作流模板 |
