# 本地启动与打包 exe 操作手册

> 文档编号：20
> 适用项目：spider-gd「广东电力数据采集」桌面端（Electron + Python 后端）
> 适用系统：Windows 10 / 11 **x64**（现场机基本都是 x64，不要用 ARM64 的 Python）
> 编写日期：2026-11-09

本手册的每条命令都在 **PowerShell** 里执行，按顺序复制即可。
命令里的项目路径固定写成下面这个（换机器时改成你自己的仓库路径）：

```powershell
C:\Users\Administrator\Desktop\三峡广东分\code\spider
```

---

## 0. 一页速查

| 我想做什么 | 命令 | 说明 |
| --- | --- | --- |
| 本地跑起来（首次先做第 2 章） | `.\dev.cmd` | 一条命令起 Electron；后端由它自己拉起 |
| 本地跑起来（推荐，日志分开） | 窗口 A `.\dev-backend.cmd` + 窗口 B `.\dev-frontend.cmd` | 见 3.1 |
| 打一个**后端单文件 exe** | `.\.venv\Scripts\python.exe build_backend.py --with-browsers` | 产物 `frontend\resources\backend\spider-gd-service.exe` |
| 打**桌面安装包 exe** | `cd frontend; pnpm build:win` | 产物 `frontend\dist\广东电力数据采集-<版本>-setup.exe` |
| 打完整一套（顺序不能反） | 先上面第 3 行，再第 4 行 | 见 4.2、4.3 |
| 发布给已安装的客户端 | `bash release.sh` | 上传到更新服务器，见 4.6 |

两个"exe"不是一回事：

```
build_backend.py  →  spider-gd-service.exe   （Python 后端，无界面，控制台版，可单独跑）
        ↓ 被 electron-builder 作为 extraResources 拷进去
pnpm build:win    →  广东电力数据采集-x.y.z-setup.exe （安装包，内含上面那个后端）
```

**顺序铁律：必须先编后端，再编安装包。** 安装包的 `extraResources` 是从
`frontend/resources/backend` 里取后端的，目录空着就打不出可用的包。

---

## 1. 环境要求

| 组件 | 版本要求 | 本机现状（2026-11-09 实测） | 检查命令 |
| --- | --- | --- | --- |
| Windows | 10 / 11 x64 | Windows 10 专业工作站 19045 | `[Environment]::OSVersion` |
| Python | 3.11 或 3.12，**64 位** | ✅ 3.11.9（winget 装到 `%LOCALAPPDATA%\Programs\Python\Python311`） | `python -V`（无输出=占位程序，不可用） |
| Node.js | ≥ 18 | ✅ v20.20.2 | `node -v` |
| pnpm | ≥ 9 | ✅ v12.15.0 | `pnpm -v` |
| Google Chrome | 任意较新版本 | ✅ 已装（`C:\Program Files\Google\Chrome\Application\chrome.exe`） | `Test-Path "$env:PROGRAMFILES\Google\Chrome\Application\chrome.exe"` |
| VC++ 运行库 | 2015–2022 x64 | ✅ 已装（ddddocr/onnxruntime 必需） | `Test-Path C:\Windows\System32\msvcp140.dll` |
| 磁盘 | ≥ 6 GB 空余 | ✅ 约 95 GB | `Get-PSDrive C` |

两点容易踩：

1. **Python 必须是 x64**。脚本会拦截 ARM64 解释器（见 4.2 的 `--allow-arm64` 说明）。
   注意：Windows 应用商店那个 `python.exe` 是占位程序，`python -V` 没有任何输出，
   不能用它建虚拟环境。
2. **本机必须有 Google Chrome**。采集时的浏览器自动化不是用 Playwright 自带内核，
   而是启动**本机 Chrome**（`shared_browser.py` 里找 `Program Files\Google\Chrome\Application\chrome.exe`），
   找不到会报 `找不到系统 Chrome 浏览器`。

另外：**虚拟环境必须叫 `.venv` 且放在仓库根目录**。
`frontend/src/main/backend.ts` 里写死了开发模式用
`<仓库根>\.venv\Scripts\python.exe` 启动后端，放别处 Electron 会弹「未找到开发后端」。

---

## 2. 一次性准备（只做一次，约 10–20 分钟）

### 2.1 安装 Python 3.11 x64

方式 A（推荐，可控）：到 <https://www.python.org/downloads/windows/> 下载
**Windows installer (64-bit)**，安装时勾选 **Add python.exe to PATH**。

方式 B（命令行）：

```powershell
winget install -e --id Python.Python.3.11
```

winget 装完 PATH 里不一定有 `python`，用全路径验证（版本号按实际目录）：

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe" -V
# ✅ 期望输出：Python 3.11.x
```

> 往后所有命令都用 `.\.venv\Scripts\python.exe` 直接调解释器，**不依赖 `python` 在 PATH 里**。

### 2.2 建虚拟环境并安装后端依赖

```powershell
cd "C:\Users\Administrator\Desktop\三峡广东分\code\spider"

# 用 python.org 安装版（PATH 已生效）
python -m venv .venv

# 或者用全路径（winget 装的、PATH 里没有 python 时）
# & "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe" -m venv .venv

# 跑起来后的自检：必须是 3.11/3.12 且是 64 位
.\.venv\Scripts\python.exe -V
.\.venv\Scripts\python.exe -c "import platform;print(platform.machine())"
# ✅ 期望：AMD64（不是 ARM64）
```

装依赖（国内网络慢就先设镜像再装）：

```powershell
# 可选：PyPI 镜像
$env:PIP_INDEX_URL = "https://pypi.tuna.tsinghua.edu.cn/simple"

.\.venv\Scripts\python.exe -m pip install -U pip
.\.venv\Scripts\python.exe -m pip install -e ".[online,win,dev,ocr]"
```

四个 extra 分别解决什么：

| extra | 内容 | 不装会怎样 |
| --- | --- | --- |
| `online` | fastapi / uvicorn / mcp / curl_cffi | 8800 控制接口起不来，界面连不上后端 |
| `win` | WMI / pywin32 | U-Key 检测报「WMI 未安装」；打包也会被脚本拦住 |
| `dev` | pytest / ruff / mypy | 只是跑不了测试，不影响启动 |
| `ocr` | ddddocr（验证码 OCR） | 登录验证码识别不可用；**打包脚本里有 `--collect-all ddddocr`，建议装上** |

> **先装 VC++ 运行库**：ddddocr 依赖 onnxruntime，机器上缺 VC++ 2015–2022 x64 运行库时，
> `import ddddocr` 会报 `DLL load failed while importing onnxruntime_pybind11_state`（本机实测踩过）。
> 现场机同样需要，建议随交付一起装：
>
> ```powershell
> winget install -e --id Microsoft.VCRedist.2015+.x64
> ```

自检：

```powershell
.\.venv\Scripts\python.exe -c "import fastapi, uvicorn, yaml, httpx, playwright; print('deps ok')"
.\.venv\Scripts\python.exe main.py --help
```

✅ 期望 `main.py --help` 列出：
`run`、`crawl`、`network`、`schedule`、`alert`、`health`、`agent`、`delivery-test`、`delivery-send` 等子命令。

（可选）只有现场侦察 / HAR 回放才需要 Playwright 自带内核，日常采集用本机 Chrome：

```powershell
.\.venv\Scripts\python.exe -m playwright install chromium
```

### 2.3 安装前端依赖

```powershell
cd "C:\Users\Administrator\Desktop\三峡广东分\code\spider\frontend"
pnpm install
```

✅ 期望最后一行 `Done in ...s using pnpm v...`，并生成 `frontend\node_modules`。

**装完一定要检查这一项**（本机实测过：`pnpm install` 成功但 Electron 内核没解包，
`electron-vite dev` 会直接失败）：

```powershell
Test-Path ".\node_modules\electron\dist\electron.exe"
# ✅ 期望 True
```

如果是 `False`，先试 Electron 自带的安装脚本：

```powershell
cd "C:\Users\Administrator\Desktop\三峡广东分\code\spider\frontend"

# 国内网络先设镜像（默认从 GitHub 下 ~150 MB）
$env:ELECTRON_MIRROR = "https://npmmirror.com/mirrors/electron/"

node .\node_modules\electron\install.js
Test-Path ".\node_modules\electron\dist\electron.exe"   # 期望 True
```

如果上面报了 `@electron-internal/extract-zip` 之类的解包错误（本机实测踩过：下载成功了但解包失败），
**直接手工解包**，绕过它的解包器：

```powershell
cd "C:\Users\Administrator\Desktop\三峡广东分\code\spider\frontend"

# 版本号必须和 node_modules\electron\package.json 里的 version 一致
$ver = (Get-Content .\node_modules\electron\package.json -Raw | ConvertFrom-Json).version
$zip = "$env:LOCALAPPDATA\electron\Cache\electron-v$ver-win32-x64.zip"
if (-not (Test-Path $zip)) {
  Invoke-WebRequest "https://npmmirror.com/mirrors/electron/$ver/electron-v$ver-win32-x64.zip" -OutFile $zip
}
Expand-Archive -LiteralPath $zip -DestinationPath .\node_modules\electron\dist -Force
"electron.exe" | Set-Content .\node_modules\electron\path.txt -NoNewline

# 验证
.\node_modules\electron\dist\electron.exe --version   # 期望 v44.7.0
```

### 2.4 配置 `.env`（账号密码等）

```powershell
cd "C:\Users\Administrator\Desktop\三峡广东分\code\spider"
Copy-Item .env.example .env
notepad .env
```

至少要填：

```ini
CRAWLER__USERNAME=你的账号
CRAWLER__PASSWORD=你的密码
CRAWLER__CERT_PASSWORD=U-Key 证书口令
```

`.env` 已在 `.gitignore` 里，不会提交；开发模式下后端从**仓库根目录**读它。

### 2.5 确认 Chrome 存在

```powershell
Test-Path "$env:PROGRAMFILES\Google\Chrome\Application\chrome.exe"
```

`False` 就先装 Chrome 再往下走，否则登录采集一定失败。

### 2.6 如果本机被 AI/沙箱跑过，先修完整性标签

症状：`pnpm exec electron-vite dev` 报
`[vite:esbuild-transpile] remove ...\Temp\esbuild-...: Access is denied`，
或者 Electron 启动后窗口一闪就退。

```powershell
powershell -ExecutionPolicy Bypass -File "C:\Users\Administrator\Desktop\三峡广东分\code\spider\tools\fix_integrity_labels.ps1"
```

看到 `done in ...s, failed (access denied / not owner): 0` 即可。

---

## 3. 本地启动（开发模式）

开发模式 = 后端 `configs/mode_dev.yaml`（开 `web_ui`）+ Electron 界面
（`http://localhost:5173` 的渲染进程）。后端固定监听 **127.0.0.1:8800**。

### 3.1 方式一：两个窗口（推荐）

**窗口 A —— 后端**

```powershell
cd "C:\Users\Administrator\Desktop\三峡广东分\code\spider"
.\dev-backend.cmd
```

这个脚本等价于 `set PYTHONUTF8=1` + `.\.venv\Scripts\python.exe main.py --config configs/mode_dev.yaml run`。
`PYTHONUTF8=1` 别去掉，否则中文日志在 cmd 里会乱码。

✅ 期望日志（关键两行）：

```
控制接口/Web UI 启动于 http://127.0.0.1:8800
系统已就绪，等待调度任务……（Ctrl+C 退出）
```

**窗口 B —— 桌面界面**

```powershell
cd "C:\Users\Administrator\Desktop\三峡广东分\code\spider"
.\dev-frontend.cmd
```

✅ 期望：vite 起 5173、Electron 打开 1180×760 的「广东电力数据采集」窗口。

为什么推荐两个窗口：
- 后端日志独立、不会被 Electron 的 vite 输出淹没；
- 后端已经就绪时，Electron 的 `backend.ts` 检测到 8800 就不再起第二个后端，
  避免两个进程抢端口（第二个会同步报“已被占用”然后退出）。

### 3.2 方式二：一条命令

```powershell
cd "C:\Users\Administrator\Desktop\三峡广东分\code\spider"
.\dev.cmd
```

`dev.cmd` 只负责起前端（缺 `node_modules` 时会先 `pnpm install`）。
如果 8800 上没有后端，Electron 会自动 spawn `.venv\Scripts\python.exe main.py --config configs/mode_dev.yaml run`。
缺点：没有设 `PYTHONUTF8=1`（中文日志可能乱码），且后端 stdout 混在 Electron 控制台里。

### 3.3 确认"真的起来了"

```powershell
# 1) 后端在监听
Get-NetTCPConnection -LocalPort 8800 -State Listen | Select-Object LocalAddress,LocalPort,OwningProcess

# 2) 接口是这套后端（标题写死为 spider-gd 控制接口）
Invoke-RestMethod http://127.0.0.1:8800/openapi.json | ForEach-Object { $_.info.title }
# ✅ 期望：spider-gd 控制接口

# 3) 健康检查（不依赖浏览器，CLI 也能查）
cd "C:\Users\Administrator\Desktop\三峡广东分\code\spider"
.\.venv\Scripts\python.exe main.py --config configs/mode_dev.yaml health --check
```

浏览器打开 <http://127.0.0.1:8800> 可以看到后端自带的控制台页面（开发模式开了 `web_ui`）。

### 3.4 不用界面，单独跑某条链路

```powershell
cd "C:\Users\Administrator\Desktop\三峡广东分\code\spider"

# 采集干跑：只打印将请求的端点，不启浏览器
.\.venv\Scripts\python.exe main.py --config configs/mode_dev.yaml crawl --date 2026-11-08 --dry-run

# 真实采集
.\.venv\Scripts\python.exe main.py --config configs/mode_dev.yaml crawl --date 2026-11-08

# 健康检查 / 调度列表 / 告警测试
.\.venv\Scripts\python.exe main.py --config configs/mode_dev.yaml health --check
.\.venv\Scripts\python.exe main.py --config configs/mode_dev.yaml schedule --list
.\.venv\Scripts\python.exe main.py --config configs/mode_dev.yaml alert --test "测试告警"
```

配置文件选择：

| 配置 | 用途 |
| --- | --- |
| `configs/mode_dev.yaml` | 开发联调（crawler/network/scheduler/web_ui 全开） |
| `configs/mode_a_wired.yaml` | 现场单机 + 有线网 |
| `configs/mode_b_wireless.yaml` | 现场单机 + 4G/USB 无线 |
| `configs/mode_d_offline.yaml` | 纯离线兜底 |

开发模式的数据和日志落在**仓库根目录**（都已 gitignore）：

```
<仓库根>\data\        # SQLite、下载产物、浏览器 Profile
<仓库根>\logs\        # loguru 日志
```

### 3.5 跑测试（可选）

```powershell
cd "C:\Users\Administrator\Desktop\三峡广东分\code\spider"
.\.venv\Scripts\python.exe -m pytest -m "not slow"
```

### 3.6 怎么停

- 后端窗口：`Ctrl + C`。
- Electron：**点窗口右上角 × 只是隐藏到托盘**（`window-all-closed` 是空实现），
  必须右键托盘图标 →「退出」。退出时会自动 `taskkill` 掉它拉起的后端。
- 卡住时强杀：

```powershell
Get-Process -Name "广东电力数据采集" -ErrorAction SilentlyContinue | Stop-Process -Force
Get-Process -Name "spider-gd-service" -ErrorAction SilentlyContinue | Stop-Process -Force
# 8800 被占：按端口找进程再杀
Get-NetTCPConnection -LocalPort 8800 -State Listen -ErrorAction SilentlyContinue |
  ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }
```

---

## 4. 打包 exe

### 4.1 打包前 4 项检查

```powershell
cd "C:\Users\Administrator\Desktop\三峡广东分\code\spider"

# ① 版本号：安装包文件名、latest.yml、客户端自动更新都读它
Select-String '"version"' frontend\package.json

# ② workflows 目录必须存在（build_backend.py 会 --add-data workflows）
#    仓库不跟踪这个目录，新克隆的机器上没有它，PyInstaller 会直接报
#    Unable to find "...\workflows" when adding binary and data files
if (-not (Test-Path workflows)) { New-Item -ItemType Directory workflows | Out-Null }

# ③ PyInstaller 装在这个 .venv 里
.\.venv\Scripts\python.exe -m pip install pyinstaller

# ④ 解释器是 x64
.\.venv\Scripts\python.exe -c "import platform;print(platform.machine())"   # 期望 AMD64
```

**发新版必须改版本号**，否则：
- 安装包文件名不变，容易发错；
- 已安装客户端看到的 `latest.yml` 版本不比自己新，自动更新不会触发。

改法（推荐直接编辑）：

```powershell
notepad frontend\package.json    # 把 "version": "0.1.1" 改成 "0.1.2"
```

### 4.2 第一步：编后端 `spider-gd-service.exe`

```powershell
cd "C:\Users\Administrator\Desktop\三峡广东分\code\spider"
.\.venv\Scripts\python.exe build_backend.py --with-browsers
```

脚本会依次做：

1. 校验解释器架构（ARM64 直接拒绝，除非加 `--allow-arm64`）；
2. 把 `.[online,win]` 装进**当前这个解释器**（WMI、pywin32 必须同解释器，否则冻出来的包报「WMI 未安装」）；
3. 试 `import wmi, win32com.client`，失败就中止并给出原因；
4. 收集 `pythoncom` / `pywintypes` 的 DLL/PYD 一起打进去；
5. PyInstaller `--onefile` 打包（含 `configs/`、`workflows/`、`tools/`）；
6. 在输出目录补一份 `.env` 模板；
7. `--with-browsers`：把 `%LOCALAPPDATA%\ms-playwright` 复制到 `playwright_browsers\`（给侦察/回放用，体积 +几百 MB，不需要可以不加）。

✅ 期望最后几行：

```
[done] ...\frontend\resources\backend\spider-gd-service.exe (xxx MB)

=== 完成 ===
  输出: ...\frontend\resources\backend
```

耗时 3–10 分钟，中间产物在 `build\pyinstaller\`（本机实测约 2.5 分钟，exe 225.5 MB）。

产物：

```
frontend\resources\backend\
├── spider-gd-service.exe          # ← 真正的后端
├── .env                           # 模板，安装后按现场填写
└── playwright_browsers\           # 仅 --with-browsers 时有
```

> 不想带 Playwright 内核（安装包小很多）就用
> `.\.venv\Scripts\python.exe build_backend.py`，但现场机仍然**必须装 Google Chrome**。

### 4.3 第二步：编桌面安装包 `setup.exe`

```powershell
cd "C:\Users\Administrator\Desktop\三峡广东分\code\spider\frontend"
pnpm build:win
```

`build:win` = `electron-vite build`（编 main/preload/renderer → `out/`）+ `electron-builder --win`（打 NSIS 安装包）。

✅ 期望最后出现（版本号以 package.json 为准）：

```
• building        target=nsis file=dist\广东电力数据采集-0.1.1-setup.exe
```

产物（`frontend\dist\`）：

| 文件 | 用途 |
| --- | --- |
| `广东电力数据采集-<版本>-setup.exe` | 发给现场的安装包 |
| `latest.yml` | 自动更新清单，必须和 exe 一起上传 |
| `广东电力数据采集-<版本>-setup.exe.blockmap` | 增量更新用，有就一起传 |
| `win-unpacked\` | 免安装目录，可直接双击里面的 exe 冒烟测试 |

本机实测：`广东电力数据采集-0.1.1-setup.exe` 343 MB（后端 225 MB + Electron 壳 + 渲染层）。
带 `--with-browsers` 时安装包 574 MB（0.1.5 实测：225 MB 后端 + 718 MB Playwright 内核，NSIS 压缩后 574 MB）。

首次运行 electron-builder 会下载 NSIS / winCodeSign（GitHub）。国内网络卡住时先设镜像再重跑：

```powershell
$env:ELECTRON_MIRROR = "https://npmmirror.com/mirrors/electron/"
$env:ELECTRON_BUILDER_BINARIES_MIRROR = "https://npmmirror.com/mirrors/electron-builder-binaries/"
pnpm build:win
```

### 4.4 验证安装包

**① 不安装先冒烟**：直接运行 `frontend\dist\win-unpacked\广东电力数据采集.exe`，
看界面能否连上后端（安装版后端也监听 8800）。

**② 正常安装**：双击 `setup.exe`。

- 安装位置：`%LOCALAPPDATA%\Programs\广东电力数据采集`（当前用户级，**不会**装到 Program Files）；
- `frontend\resources\installer.nsh` 强制了"仅为我安装"，并跳过提权
  （专网机常关 UAC，提权会报 `Unable to elevate, error 6`）；
- 安装/卸载前会自动 `taskkill` 残留的 `spider-gd-service.exe`、`广东电力数据采集.exe`。

**③ 确认后端被带进去了**

```powershell
Get-ChildItem "$env:LOCALAPPDATA\Programs\广东电力数据采集\resources\backend"
# ✅ 期望看到 spider-gd-service.exe、.env、configs
```

**④ 用户数据位置（升级不会删）**

是 Electron 的 userData：`%APPDATA%\spider-gd-desktop\`。
目录名取 `frontend\package.json` 的 `name`（`spider-gd-desktop`），**不是**安装目录名
`Programs\广东电力数据采集`，别找错。
这个目录会作为 `SPIDER_GD_HOME` 传给后端，里面有 `data`、`logs`、`tasks`、`workflows`、`.env`。
现场账号密码改的是这里的 `.env`，不是安装目录里的模板。
换机器后目录名如果变了，用下面这条确认：

```powershell
Get-ChildItem $env:APPDATA -Directory |
  Where-Object { $_.Name -match "spider|广东" } |
  Select-Object Name, LastWriteTime
```

### 4.5 只想要一个后端 exe（不带界面）

`frontend\resources\backend\spider-gd-service.exe` 可以单独拷到任意 x64 Windows 双击运行：

- 首次运行会把 `configs\` 解包到 exe 同目录；
- 自动加载 `configs\mode_a_wired.yaml`，没有则回退 `configs\mode_d_offline.yaml`；
- 启动后同样是 `http://127.0.0.1:8800`；
- 适合现场排障：不装 Electron 也能验证"后端 + U-Key + 采集"这条链路。

### 4.6 发布给已安装的客户端（可选）

`release.sh` 做三件事：编后端 → 编前端 → `scp` 到更新服务器。

```bash
# 在 Git Bash 里执行；需要 mingw/openssh，以及服务器 ssh 凭据
cd /c/Users/Administrator/Desktop/三峡广东分/code/spider
bash release.sh
```

它上传到：

```
developer01@47.101.175.39:20152:/home/developer01/dljy/spider-gd/releases
```

> `release.sh` 内部用的是 PATH 里的 `python` 和 `pnpm`。如果 `python` 不在 PATH，
> 先把它挂上再跑，否则脚本第一步就找不到解释器：
>
> ```bash
> export PATH="$PWD/.venv/Scripts:$PATH"
> ```

客户端 `updater.ts` 在启动 5 秒后、以及之后每 4 小时检查一次
`http://47.101.175.39:20152/releases/latest.yml`，版本号变大才提示更新。
**所以每次发版都必须先改 `frontend/package.json` 的 version，再把 `latest.yml` 和 setup exe 一起传上去。**

手工上传等价操作（没有 ssh 环境时用 WinSCP 之类）：

```
dist\latest.yml                                  → releases\
dist\广东电力数据采集-<版本>-setup.exe            → releases\
dist\广东电力数据采集-<版本>-setup.exe.blockmap    → releases\
```

---

## 5. 常见报错对照表

| 报错 / 现象 | 原因 | 处理 |
| --- | --- | --- |
| `[vite:esbuild-transpile] remove ...\Temp\esbuild-...: Access is denied` | 项目目录被打了 Low 完整性标签（沙箱/助手跑过） | `powershell -ExecutionPolicy Bypass -File tools\fix_integrity_labels.ps1` |
| Electron 窗口一闪就退，控制台无有效信息 | 同上，或 Electron 内核没解包 | 先跑 2.6；再按 2.3 的「手工解包」把 `node_modules\electron\dist\electron.exe` 补出来 |
| 弹窗「未找到开发后端」 | `.venv` 不存在或不在仓库根 | 按 2.2 在仓库根建 `.venv`；或先用 `dev-backend.cmd` 把后端起起来 |
| 后端日志 `控制接口 127.0.0.1:8800 已被占用` 并退出 | 上一个后端没退（Electron 被杀但子进程还在） | `Get-NetTCPConnection -LocalPort 8800 -State Listen` 找到 PID 后 `Stop-Process -Id <pid> -Force` |
| `找不到系统 Chrome 浏览器` | 本机没装 Chrome | 装 Chrome；确认 `%PROGRAMFILES%\Google\Chrome\Application\chrome.exe` 存在 |
| 日志中文乱码 | 没设 UTF-8 模式 | 用 `dev-backend.cmd`（内部设了 `PYTHONUTF8=1`），别直接裸跑 `python main.py` |
| `当前解释器无法 import wmi / win32com.client` | 打包解释器没装 pywin32，或架构不对 | 用 `.\.venv\Scripts\python.exe -m pip install -e ".[online,win]"` 装进同一个解释器 |
| 打包脚本提示 Python 是 `ARM64` 并中止 | 用了 ARM64 的 Python | 换 python.org 的 **Windows installer (64-bit)**，`platform.machine()` 应为 `AMD64` |
| `Unable to find "...\workflows" when adding binary and data files` | `workflows/` 目录不存在 | `New-Item -ItemType Directory workflows` 后重跑 |
| `pnpm build:win` 报 `ENOENT ... resources\backend`，或装上后弹「未找到打包后端」 | 先跑了 `pnpm build:win`，后端 exe 还没编 | 按 4.2 → 4.3 的顺序重来 |
| `pnpm build:win` 卡在下载 nsis / winCodeSign | GitHub 下载慢 | 设 4.3 里的两个 `ELECTRON_*_MIRROR` 环境变量后重跑 |
| 安装时报 `Unable to elevate, error 6` | UAC 被关 / 以内置 Administrator 运行 | 不要改成 per-machine；当前配置已 `allowElevation: false`，重装即可 |
| 打包后 U-Key 检查报「WMI 未安装」 | 打包用的解释器和装 pywin32 的不是同一个 | 统一用 `.\.venv\Scripts\python.exe build_backend.py` |
| `import ddddocr` 报 `DLL load failed while importing onnxruntime_pybind11_state` | 缺 VC++ 2015–2022 x64 运行库（本机实测） | `winget install -e --id Microsoft.VCRedist.2015+.x64`，重开终端再试 |
| 装完新版双击没反应 / 窗口闪一下就没了 | 旧版进程还活着，Electron 单实例锁让新进程直接退出 | 先从托盘退出旧版，或任务管理器结束 `广东电力数据采集.exe`；旧进程若是管理员权限启动的，普通权限杀不掉，需要同权限结束 |
| 改完前端代码 Electron 里没变化 | 只改了 `frontend/src` 但没重启 dev | `electron-vite dev` 有热更新；改 `main/` 或 `preload/` 时需要重跑 `dev-frontend.cmd` |
| Electron 启动即报 `app` / `whenReady` 之类 undefined | 当前终端继承了 `ELECTRON_RUN_AS_NODE=1`（Electron 退化成纯 Node） | `Remove-Item Env:ELECTRON_RUN_AS_NODE`，再在同一个窗口里重跑 `dev-frontend.cmd` |

---

## 6. 附录：一条龙脚本（可整段粘贴）

**A. 首次准备 + 启动**

```powershell
$ROOT = "C:\Users\Administrator\Desktop\三峡广东分\code\spider"
Set-Location $ROOT

# 1) Python 环境（已存在则跳过创建）
if (-not (Test-Path ".venv\Scripts\python.exe")) {
  if (Get-Command python -ErrorAction SilentlyContinue) {
    python -m venv .venv
  } else {
    & "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe" -m venv .venv
  }
}
.\.venv\Scripts\python.exe -m pip install -U pip
.\.venv\Scripts\python.exe -m pip install -e ".[online,win,dev,ocr]"

# 2) 前端依赖 + Electron 内核自检
Set-Location "$ROOT\frontend"
if (-not (Test-Path "node_modules")) { pnpm install }
if (-not (Test-Path "node_modules\electron\dist\electron.exe")) {
  $env:ELECTRON_MIRROR = "https://npmmirror.com/mirrors/electron/"
  node .\node_modules\electron\install.js
}

# 3) .env（不存在才复制，避免覆盖已填的账号）
Set-Location $ROOT
if (-not (Test-Path ".env")) { Copy-Item .env.example .env; Write-Host "已生成 .env，请填写账号密码" }

# 4) 启动：后端开一个窗口，前端开一个窗口
Start-Process -FilePath "$ROOT\dev-backend.cmd"
Start-Sleep -Seconds 8
Start-Process -FilePath "$ROOT\dev-frontend.cmd"
```

**B. 打包（后端 + 安装包）**

```powershell
$ROOT = "C:\Users\Administrator\Desktop\三峡广东分\code\spider"
Set-Location $ROOT

# 0) 前置检查
if (-not (Test-Path "workflows")) { New-Item -ItemType Directory workflows | Out-Null }
.\.venv\Scripts\python.exe -m pip install pyinstaller
$arch = .\.venv\Scripts\python.exe -c "import platform;print(platform.machine())"
if ($arch -ne "AMD64") { throw "Python 架构是 $arch，必须是 AMD64" }

# 1) 后端 exe
.\.venv\Scripts\python.exe build_backend.py --with-browsers
if (-not (Test-Path "frontend\resources\backend\spider-gd-service.exe")) { throw "后端 exe 未生成" }

# 2) 安装包
Set-Location "$ROOT\frontend"
pnpm build:win

# 3) 结果
Get-ChildItem "$ROOT\frontend\dist" -Filter "*.exe" |
  Select-Object Name, @{n="MB";e={[math]::Round($_.Length/1MB,1)}}
```

---

## 7. 命令与仓库脚本对照

| 本文命令 | 实际入口 | 关键点 |
| --- | --- | --- |
| `.\dev.cmd` | `frontend` + `electron-vite dev --noSandbox` | 只起界面；后端缺失时由 Electron 拉起 |
| `.\dev-backend.cmd` | `.venv\Scripts\python.exe main.py --config configs/mode_dev.yaml run` | 设 `PYTHONUTF8=1`，监听 8800 |
| `.\dev-frontend.cmd` | `frontend` + `electron-vite dev` | 失败时保留窗口并提示修完整性标签 |
| `build_backend.py` | PyInstaller `--onefile` | 产物进 `frontend/resources/backend` |
| `pnpm build:win` | `electron-vite build && electron-builder --win` | 配置在 `frontend/electron-builder.yml` |
| `release.sh` | `build_backend.py` + `pnpm build:win` + `scp` | 更新源 `http://47.101.175.39:20152/releases` |

---

## 8. 交付前自检清单

- [ ] `.\.venv\Scripts\python.exe -V` → 3.11/3.12，`platform.machine()` → AMD64
- [ ] `.\.venv\Scripts\python.exe main.py --help` 能列出全部子命令
- [ ] `Test-Path frontend\node_modules\electron\dist\electron.exe` → True
- [ ] 本机 Chrome 存在
- [ ] `.env` 已填账号/密码/证书口令（未提交到 git）
- [ ] `.\dev-backend.cmd` + `.\dev-frontend.cmd` 能起完整界面，`/openapi.json` 标题是 `spider-gd 控制接口`
- [ ] 打包前已改 `frontend\package.json` 的 `version`
- [ ] `workflows\` 目录存在
- [ ] `frontend\resources\backend\spider-gd-service.exe` 已生成
- [ ] `frontend\dist\广东电力数据采集-<版本>-setup.exe` + `latest.yml` 已生成
- [ ] 在干净机器上装一遍，确认 `%APPDATA%` 下的用户数据目录（见 4.4 ④）已创建、界面能连后端

---

> 备注（本机实跑范围，2026-11-09）：Python 3.11.9 + `.venv` 全量依赖、VC++ 运行库、
> `pnpm install`、`electron-vite build`、Electron v44.7.0、PyInstaller 打包（225.5 MB）、
> electron-builder 安装包（343 MB）均已实跑通过；冻结后的 `spider-gd-service.exe`
> 已实测能启动并监听 8800（`/openapi.json` 标题为 `spider-gd 控制接口`）。
> 唯一没做的是安装包图形界面的点击冒烟——本机已有旧版实例在运行，单实例锁会挡住新实例。
