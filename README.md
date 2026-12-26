<div align="center">

<img src="logo.png" width="140" alt="DRAGON-AI Desktop logo" />

# DRAGON-AI Desktop

**本地 & 云端双模桌面 AI 工作台 —— 把「会干活的企业级 AI 智能体」装进你自己的电脑。**

会真跑代码的本地智能体 · 能操作本机软件的 Computer Use · 断网也能用的语音与运行时 · 一键接上企业级 AI 中台

[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-0078D6)](#quickstart)
[![Cloud Demo](https://img.shields.io/badge/云端体验-viewer%20%2F%20viewer-FF6A00)](http://8.146.233.56:12345)
[![Cloud Platform](https://img.shields.io/badge/云端中台-DRAGON--AI-1F6FEB)](https://github.com/Anton2025-11-06/DRAGON-AI)
[![Stars](https://img.shields.io/github/stars/Anton2025-11-06/DRAGON-AI-DESKTOP?style=social)](https://github.com/Anton2025-11-06/DRAGON-AI-DESKTOP)
[![Gitee](https://img.shields.io/badge/Gitee-云端国内加速-C71D23)](https://gitee.com/Anton2022/dragon-ai)

<br/>

### 💻 **[ 快速开始 · 装进自己的电脑 ](#quickstart)**

Electron 33 + 本地 agentscope harness + SQLite · 免装 Python / Node，自带离线运行时 · Apache-2.0

### ☁️ **[ 云端在线体验 · 什么都不用装 ](http://8.146.233.56:12345)**

账号 `viewer` · 密码 `viewer` · 只读演示号，功能随便点

### 📦 **[ 云端中台 DRAGON-AI · 开源企业级 AI 中台 ](https://github.com/Anton2025-11-06/DRAGON-AI)**

同一套账号，知识库 / 技能 / 编排 / 连接器 / 模型全部互通 · [Gitee 国内加速](https://gitee.com/Anton2022/dragon-ai)

[中文](README.md) / [English](README.en.md)

</div>

> **一句话定位**：把「企业级 AI 工作台」一分为二 —— **桌面端**负责你的文件、你的软件和你的隐私，**云端中台**负责团队共享、企业知识与治理；同一套账号把两边缝成一条工作流，**本地 / 云端一键切换**。
>
> 桌面端不是「给云套个壳」，也不是一座孤岛：**本地跑私密与实时，云端管共享与治理**。

<img src="docs/screenshots/01-home.png" alt="DRAGON-AI Desktop 主界面（真实打包版）" width="100%" />

---

## ⚡ 30 秒，先看数字

**9** 个功能页 ｜ **2** 种运行模式一键切换 ｜ **4** 种智能体编排模式 ｜ **14** 张本地 SQLite 表 ｜ **12+** 类产物原地预览 ｜ **130+** 离线 Python wheel ｜ **3** 档语音转写自动档 + 本地 whisper 离线兜底 ｜ 冷启动引导实测 **约 6 秒**

---

## 🔥 它能替你干什么

- 🤖 **甩一句话，成果落回你电脑** —— 深度探索智能体在本地工作区里读文件、写脚本、跑 Python / Node、装依赖、查资料；报告、表格、PPT、图表直接生成在 `output/`，**docx / pptx / xlsx / CSV / PDF / 图片 / 音视频 / Markdown / HTML / 代码（Monaco）/ 文本 / drawio·excalidraw 图原地预览**，还能弹出独立预览窗对照着看。
- 🖱 **让 AI 真正用你的电脑（Computer Use）** —— 枚举窗口、截图、鼠标键盘操作本机软件；屏幕顶部常驻「DRAGON-AI 正在操作 · ESC 取消」浮窗，**ESC 一键接管**；「每次询问 / 全部放开」两档工具权限，敏感操作逐次审批。
- ⏰ **到点自己干活（桌面端独有）** —— `every:30m` / `daily:09:30` / 五段 cron；内置每日晨报、每周周报、磁盘清理提醒、知识库巡检等模板；到点自动开一个本地会话跑智能体，每次运行都有记录可查。
- 📬 **上一轮还没跑完，下一句已经排上（桌面端独有）** —— 运行中继续发消息自动进入「对话队列」：拖拽改序、编辑、删除；点「引导会话」把排队内容注入当前运行轮次（本地模式），不用干等。
- 🎙 **断网也能语音输入** —— 先走「对话模型厂商密钥自动档」转写（qwen3-asr-flash / whisper-1 / glm-asr，零配置）；在「模型配置 → 语音输入」一键装好本地 faster-whisper 引擎并下载模型后，**离线也能转中文**。
- 🗂 **挂资源像呼吸一样自然** —— `/`、`@` 或「添加资源」按钮召唤同一个资源面板：↑↓ 选择、←→ 切分类、空格勾选、Enter 确认、Esc 关闭；选中的技能 / 连接器 / 知识库 / 智能体成为输入框里的**内联标签**，退格整块删除，**每一轮都可换挂载**。
- 🧠 **记得住、问得清、查得到** —— agentscope 原生长期记忆；AskUser 答题卡中途向你要参数、答完从断点续跑；每一轮都可展开**执行链路抽屉**：哪个模型、第几轮 ReAct、多少 token、耗时多久、命中了哪些来源，失败步骤红色高亮、支持「只看失败」。

---

## 🗂 资源随叫随到：一个面板挂起所有能力

<img src="docs/screenshots/02-resource-panel.png" alt="统一资源面板" width="100%" />

「智能体 / 技能 / 连接器 / 知识库 / 附件」共用同一个面板，和输入框里的内联标签同源：勾选即挂载、退格即摘除；用 `←` `→` 切分类，面板里点哪都能继续用方向键操作。

| 操作 | 按键 |
|---|---|
| 搜索资源 | 直接输入，或点击搜索框 |
| 上下移动高亮 | `↑` / `↓` |
| 切换分类（全部 / 智能体 / 技能 / 连接器 / 知识库 / 附件） | `←` / `→` |
| 勾选 / 取消当前项 | `空格` |
| 确认并关闭面板 | `Enter` |
| 关闭面板（已勾选的保留在输入框） | `Esc` |

侧栏里的会话支持右键菜单（重命名 / 置顶 / 删除）、`Ctrl+K` 搜索、拖宽侧栏；对话可一键导出 Markdown。

---

## 🔁 本地 & 云端双模式，一键切换

顶栏常驻「本地运行 / 云端运行」与「每次询问 / 全部放开」胶囊；对话页标题栏直接显示当前是「本地智能体 · 本机工作区」还是「云端智能体 · AI 中台」。

| | 🖥 本地运行 | ☁️ 云端运行 |
|---|---|---|
| 智能体在哪跑 | 你自己的电脑（本地 agentscope harness，SQLite 落库） | DRAGON-AI 云端（每用户一只持久云沙箱） |
| 模型谁出 | 自配任意 OpenAI 兼容 / DashScope 等厂商密钥 | 云端已授权模型 |
| 文件在哪 | 本机工作区，数据不出门 | 云端沙箱持久卷，换台电脑也能接着看 |
| 状态存在哪 | 本地 SQLite（14 张表），不依赖 MySQL / Redis / Nacos | 云端 MySQL / Redis / ES / Neo4j |
| 适合谁 | 内网办公、敏感文件、离线 / 弱网 | 随时随地接着跑，关机也在跑 |

---

## 🔗 桌面端 × 云端：同一套账号，能力全部互通

- **统一账号**：在「设置与账号」直接登录云端（默认演示地址 `http://8.146.233.56:12345`，可改成你自己的私有化部署地址）；智能体、知识库、技能、连接器同账号互通，登录态过期会提示重登。
- **编排双向同步**：单 / 团队 / 目标 / SOP 四种编排模式，本地保存进 SQLite，也能「同步到云端」共享，或「从云端拉取」（含完整提示词与成员配置）后用本地运行时执行。
- **知识库直连**：选库、挂载到对话、按文档名搜索、上传本地文档到云端知识库、查看解析 / 向量状态；云端原件自动缓存到本地工作区，用和本地产物同一套预览渲染。
- **技能仓库互通**：云端技能一键「安装到本地」，本地技能一键「同步」回云端团队；支持 zip 包上传与整个技能目录树（`SKILL.md` / `scripts/` / `references/`）在线编辑。
- **连接器 / MCP**：内置「电脑操控」工具；一键同步云端连接器（钉钉 / 飞书 / 腾讯文档等），需要 CLI 托管认证的连接器弹出认证弹窗（授权链接 + 用户码 + 命令输出实时可见），也支持自定义 HTTP 流式 / SSE / 本地命令连接器。
- **模型打通**：云端模式直接沿用云端已授权模型；本地模式自配模型，支持连通性「测试」、标记语音转写端点，表单支持从云端带入配置。

---

## 🖥 九大功能页，一屏看懂

| 页面 | 你能做什么 | 本地 | 云端 |
|---|---|:--:|:--:|
| **深度探索** | 与本地 / 云端智能体连续对话；思考、工具调用、回复交错成一条时间线；AskUser 答题卡、连续发送队列、导出会话、执行链路抽屉 | ✅ | ✅ |
| **智能体编排** | 单智能体 / 团队 / 目标 / SOP 四模式；模板库；本地保存、同步云端、从云端拉取 | ✅ | ✅ |
| **定时任务** | `every:30m` / `daily:09:30` / 五段 cron + 模板 + 运行记录（桌面端独有） | ✅ | — |
| **技能仓库** | 新建本地技能、zip 上传、目录树编辑；云端技能安装到本地、本地技能同步云端 | ✅ | ✅ |
| **云端知识库** | 选库、挂载对话、文档搜索、上传文档、解析 / 向量状态、文档预览 | 需登录 | ✅ |
| **连接器 / MCP** | 内置「电脑操控」；同步云端连接器；CLI 认证弹窗；自定义连接器 | ✅ | ✅ |
| **模型配置** | 本地模型与密钥、连通性测试、语音输入（自动档 / 本地 whisper 引擎安装与模型下载）、云端授权模型 | ✅ | ✅ |
| **本地工作区** | 文件树、面包屑、文件预览 / 编辑、Python / Node.js 快速执行、运行时与离线依赖信息 | ✅ | — |
| **设置与账号** | 统一账号登录、本地 / 云端切换、工具权限、深色 / 浅色主题、关闭行为、本地运行时诊断 | ✅ | ✅ |

---

## 📸 界面速览（真实 Electron 打包版截图）

<table>
<tr>
<td width="50%"><img src="docs/screenshots/03-agents.png" alt="智能体编排" width="100%" /><br/><sub><b>智能体编排</b>：单 / 团队 / 目标 / SOP，四模式与云端双向同步</sub></td>
<td width="50%"><img src="docs/screenshots/04-tasks.png" alt="定时任务" width="100%" /><br/><sub><b>定时任务</b>：模板 + 按间隔 / 每天 / cron 规则，到点自动跑</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/05-models.png" alt="模型配置" width="100%" /><br/><sub><b>模型配置</b>：本地模型与密钥、连通性测试、语音输入、云端授权</sub></td>
<td width="50%"><img src="docs/screenshots/06-skills.png" alt="技能仓库" width="100%" /><br/><sub><b>技能仓库</b>：本地技能与云端技能双向同步</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/07-knowledge.png" alt="云端知识库" width="100%" /><br/><sub><b>云端知识库</b>：选库、挂载对话、上传与状态一目了然</sub></td>
<td width="50%"><img src="docs/screenshots/08-connectors.png" alt="连接器 / MCP" width="100%" /><br/><sub><b>连接器 / MCP</b>：内置电脑操控、云端同步、CLI 认证弹窗</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/09-settings.png" alt="设置与账号" width="100%" /><br/><sub><b>设置与账号</b>：统一账号、运行模式、工具权限、主题与关闭行为</sub></td>
<td width="50%"></td>
</tr>
</table>

---

## 🥊 对标桌面端：WorkBuddy / DSH，以及你手上正在用的那个平台

> 图例：✅ 已具备 ｜ ⚠️ 部分具备 / 依赖生态或付费 ｜ ❌ 公开资料未见

| 能力 | **DRAGON-AI Desktop** | WorkBuddy（腾讯） | DSH（DeepSeek Harness） |
|---|:--:|:--:|:--:|
| 定位 | 开源桌面工作台 + 自托管 AI 中台，双端一体 | 闭源商业 AI 办公工作台 | 开源 Agent 运行时框架 |
| 0-1 自研 + 源码可控 | ✅ Apache-2.0，从桌面端到中台全栈可读可改 | ❌ 闭源 | ✅ MIT |
| 本地 / 云端双模式 | ✅ 一键切换，同一账号同一份数据 | ✅ 本地 + 云端（云端绑定腾讯生态） | ⚠️ 本机为主，云端需自建 |
| 与云端中台互通 | ✅ 可指向自己的私有化中台：知识库 / 技能 / 编排 / 模型 / 连接器 | ⚠️ 腾讯自家生态 | ❌ 自备模型接口，无配套中台 |
| Computer Use（操作本机软件） | ✅ 窗口枚举 + 截图 + 键鼠 + ESC 接管 + 逐次审批 | ⚠️ 授权目录内文件操作 | ⚠️ 依赖插件 / 工具 |
| 语音输入 | ✅ 厂商密钥自动档 + 本地 whisper 离线兜底 | ✅ | ⚠️ 需插件 |
| 定时任务 | ✅ every / daily / cron | ✅ 本地 + 云端 | ✅ 本机 |
| 多智能体编排 | ✅ 单 / 团队 / 目标 / SOP 四模式，与云端同步 | ⚠️ 内置专家并行 | ✅ 工作流 / 子代理 |
| 权限审批 + 人在环 | ✅ 工具级 ask / bypass + AskUser 断点恢复 | ⚠️ | ⚠️ 插件化 |
| 企业私有化（含 ACL / 审计 / 模型分发） | ✅ 整套云端中台可进自己机房，桌面端直连 | ❌ 闭源 SaaS | ⚠️ 自托管框架，无治理层 |
| 成本形态 | 自有机 + 自己的模型密钥，无席位订阅 | 订阅制 | 模型按量计费 |
| 上手成本 | 装好即用，也能拖进自建中台 | 低 | 中高（自配环境 / 插件） |

> 一句话收口：**WorkBuddy 给的是一辆成品车，DSH 给的是一副能自己改的底盘，DRAGON-AI 给的是整车 + 底盘 + 调度站（云端中台），而且全套开源、可以开进自己机房。** 表中 WorkBuddy / DSH 按公开资料整理，迭代很快、标错欢迎 Issue 指正 —— 也欢迎拿你手上正在用的任何平台逐项来对。
>
> 更完整的企业平台横向对标（vs WorkBuddy / 毕昇 / MaxKB / 阿里云 AgentStudio / Dify / RAGFlow / HiAgent 的两张大表），见云端仓库 README。

---

## ☁️ 另一半在云端：DRAGON-AI 开源企业级 AI 中台

> 桌面端负责「一个人、一台电脑」的高效与私密；**团队要共享、要治理、要让重活 7×24 地跑，就把同一套账号接上云端中台。**

登录云端账号后（默认 `http://8.146.233.56:12345`，可改自建私有化地址），桌面端立刻多出一整座后台：

- 🧊 **每用户一只持久云沙箱**：真装依赖、真跑代码、真出文件；持久卷让成果跨会话留存，沙箱回收重建也不丢，关机也在跑。
- 📚 **企业知识库**：文档 / 图文 / 音视频三类，BM25 + 向量 + 重排 + 图谱四路混合检索，回答带引用溯源，内置 **RAGAS 五指标**给检索打分。
- 🧩 **模型网关 + 模型广场**：12 类模型能力 × 3 家供应商，一个 OpenAI 兼容入口；接入 → 申请 → 审批 → 发 Key → 配额 / QPS → 连通性测试 → 动态上下线，全程留痕。
- 🔁 **可视化工作流**：21 类节点，含人工审批节点与子工作流嵌套；执行契约只有 `executionId` / `pendingApprovals` / `submit` 三个概念。
- 🔌 **五类 MCP 认证（NONE / STATIC / OAUTH / DEVICE / CLI）**：钉钉、飞书这类非标 IdP 可配；必须跑厂商 CLI 的连接器，在沙箱里扫码登录、一键真登出。
- 🏢 **企业级治理**：7 类资源共享一套 ACL（`ADMIN ∪ 归属人 ∪ 数据范围 ∪ 显式授权`），部门树五级数据范围、审计、限流、登录态即时失效。
- 📤 **知识 / 能力双向发布**：一键把检索发布成 REST 或 MCP 服务（Streamable HTTP / SSE），外部智能体拿 token 订阅，入参按订阅画像动态裁剪。

**云端 30 秒数字**：**6** 个业务服务 ｜ **4** 条互不抢占的执行流水线 ｜ **21** 类工作流节点 ｜ **12** 类模型能力 × **3** 家供应商 ｜ **4** 种智能体协作模式 ｜ **5** 类 MCP 认证 ｜ **7** 类资源共享一套 ACL 引擎 ｜ **5** 项 RAGAS 检索评测指标 ｜ **28** 张表一条 SQL 初始化

| 入口 | 地址 |
|---|---|
| 🚀 云端在线体验（0 安装） | http://8.146.233.56:12345 · 账号 `viewer` / 密码 `viewer`（只读演示号，功能随便点） |
| 📦 云端中台源码（GitHub） | https://github.com/Anton2025-11-06/DRAGON-AI |
| 🇨🇳 国内加速（Gitee） | https://gitee.com/Anton2022/dragon-ai |
| 📺 3 分钟介绍视频 | [GitHub](https://github.com/Anton2025-11-06/DRAGON-AI/raw/master/docs/AI%E4%B8%AD%E5%8F%B0%E4%BB%8B%E7%BB%8D.mp4) · [Gitee 国内加速](https://gitee.com/Anton2022/dragon-ai/raw/master/docs/AI%E4%B8%AD%E5%8F%B0%E4%BB%8B%E7%BB%8D.mp4) |
| 🗺 架构一图流 · 部署指南 · 微信交流群 | 见云端仓库 README（`docs/项目总体架构.drawio.png`、`docs/DEPLOY.md`、`docs/chatME.png`） |

---

## 🤝 怎么搭着用：四种典型组合

| 场景 | 🖥 桌面端做什么 | ☁️ 云端做什么 |
|---|---|---|
| 敏感数据 / 内网办公 | 切「本地运行」：文件不出门，本地 SQLite + 离线运行时，断网可用 | 不需要参与；需要时一键切回云端 |
| 出差 / 通勤 / 下班后 | 切「云端运行」：同账号接着用知识库、技能、编排与模型 | 云沙箱 7×24 接着跑，换台电脑也能取回成果 |
| 团队协作 | 本地写技能、调编排、随口测；一键同步 / 上传 | 共享给团队，按部门 / 角色 / 用户组做 ACL 授权与审计 |
| 企业资料问答与模型治理 | 对话里挂载云端知识库、直接上传本地文档；本地模型自配密钥 | 四路混合检索 + 引用溯源；模型申请审批、配额与上下线 |

---

<a id="quickstart"></a>

## 🚀 快速开始

### 方式一：什么都不装，先看云端（30 秒）

打开 [http://8.146.233.56:12345](http://8.146.233.56:12345)，用 `viewer` / `viewer` 登录（只读演示号）。看完再回来装桌面端 —— 两边同一套账号体系。

### 方式二：构建并安装桌面端

构建产物有两个形态：`dist/DRAGON-AI-Desktop-1.0.0-x64.exe`（NSIS 安装包，可选安装目录，卸载默认保留数据）和 `dist/win-unpacked/`（免安装目录，直接运行 `DRAGON-AI Desktop.exe`）。安装包自带离线 Python / Node 运行时与 130+ 离线 wheel，**终端用户不需要预装 Python 或 Node.js**。

从源码构建（需要 Node.js 20+ 与 Python 3.11+，在 Windows 10/11 x64 上验证）：

```powershell
git clone https://github.com/Anton2025-11-06/DRAGON-AI-DESKTOP.git
cd DRAGON-AI-DESKTOP
npm install

# 可选：预下载随包离线运行时（便携 Python + Node + 离线 wheels），之后打包 / 首次启动无需联网
python scripts\prepare_offline_runtime.py

# 开发联调：Vite 渲染层 + Electron 窗口 + 本地 Python sidecar
npm run dev

# 一键打 Windows 安装包（内置镜像与磁盘检查；流程：typecheck → 冒烟测试 → 构建 → NSIS）
python scripts\build_win.py
# 或：scripts\build-win.bat
```

### 第一次启动会发生什么

首次打开应用会看到 BootGate 引导，四个阶段自动完成：

1. `probe` 检查本地 harness 服务（默认端口 `17890`）是否已在运行；
2. `bootstrap` 释放内置 Python / Node 环境并用离线 wheel 创建 venv（首次安装会多花一点时间，之后复用；实测已有环境冷启动约 6 秒就绪）；
3. `serve` 拉起本地 FastAPI harness（agentscope 2.x，SQLite 落库）；
4. `ready` 进入主界面 —— **不登录云端也能纯本地跑**。

接下来到「模型配置」加一个本地模型（OpenAI 兼容 / DashScope），或者到「设置与账号」登录云端直接用已授权的模型，就可以开聊了。

### 数据目录与环境变量

所有本地状态都落在用户数据目录，**不写系统目录**：

```
%APPDATA%\DRAGON-AI-DESKTOP\
├─ workspace\          # 本地工作区（skills/ Memory/ output/ tmp/ cloud-kb/ README.md）
├─ runtime\            # 本地 Python venv 与 Node
├─ dragon_desktop.db   # SQLite（14 张表：会话 / 消息 / 链路 / 队列 / 定时任务 / 编排 / 连接器…）
├─ logs\main.log       # Electron 主进程日志
└─ window.json         # 窗口与关闭策略
```

| 环境变量 | 作用 |
|---|---|
| `DRAGON_USER_DATA` | 改用指定用户数据目录（测试隔离 / 多环境并用） |
| `DRAGON_PORTABLE=1` | 便携模式：数据落在应用目录下 `user-data/` |
| `DRAGON_RENDERER_URL` | 开发模式指向 Vite 渲染层地址 |
| `DRAGON_RENDERER_PORT` | 开发联调时渲染层端口（默认 `5173`） |
| `DRAGON_HARNESS_PORT` | 本地 harness 端口（默认 `17890`） |
| `DRAGON_PYTHON` | venv 不可用时的兜底 Python 路径 |

### 常用命令

| 命令 | 作用 |
|---|---|
| `npm run dev` | 一键起 Vite + Electron + 本地 harness（开发联调） |
| `npm run dev:renderer` | 只起渲染层网页（看不到标题栏 / 无边框等桌面行为） |
| `npm run dev:electron` | 只编译主进程并启动 Electron |
| `npm run typecheck` | TypeScript 类型检查 |
| `npm run build` | 构建渲染层 + 编译 Electron 主进程 |
| `npm run dist:win` | 同 `python scripts\build_win.py`，一键出 Windows 安装包（`--dir` 只出免安装目录，`--skip-checks` 跳过检查） |
| `python scripts\prepare_offline_runtime.py` | 生成 `resources/runtime/` 离线运行时（依赖清单变更后可加 `--force-wheels`） |

**关闭行为**（设置与账号 → 关闭窗口时）：`每次询问` / `后台运行`（缩到系统托盘，定时任务不中断）/ `直接退出`。应用为单实例锁；主窗口 1440×920（最小 1080×700）、无边框自绘标题栏；产物可弹出 1180×820 独立预览窗。

---

## 🧱 架构一图流

```mermaid
flowchart TB
  subgraph Desktop["DRAGON-AI Desktop（Electron 33 · Windows）"]
    UI["React 18 + Vite 6 渲染层<br/>9 个功能页 · 自绘标题栏 · 深/浅主题"]
    Main["Electron 主进程<br/>单实例 · 托盘 · 关闭策略 · 独立预览窗 · CU 顶部浮窗"]
    Sidecar["本地 Python Harness（FastAPI :17890）<br/>agentscope 2.x · 会话 / 队列 / 审批 / 定时 / Computer Use / 语音"]
    DB[("SQLite · dragon_desktop.db<br/>14 张表")]
    WS["本地工作区 workspace/<br/>skills · Memory · output · cloud-kb"]
    UI -->|"/api/*"| Sidecar
    Main -->|"BootGate: probe → bootstrap → serve → ready"| Sidecar
    Sidecar --> DB
    Sidecar --> WS
  end
  Cloud["☁️ DRAGON-AI 云端 AI 中台<br/>http://8.146.233.56:12345（可替换为自建私有化地址）"]
  Sidecar -->|"同账号 JWT · 编排 / 技能 / 知识库 / 连接器 / 模型"| Cloud
```

**技术栈**：Electron 33 + electron-builder（NSIS）· React 18 + TypeScript + Vite 6 + zustand · Monaco / docx-preview / pptx-preview / xlsx / react-markdown · Python FastAPI + agentscope 2.x + SQLite（无 MySQL / Redis / Nacos）· 随包离线运行时（便携 Python 3.13 + Node 22 + 130+ wheel，faster-whisper 按需安装）· Computer Use 顶部浮窗 680×84 置顶点击穿透 + 全局 `Esc` 取消 · 本地 PDF 内嵌（`plugins: true`）。

---

## 📁 仓库结构

```
electron/            Electron 主进程 + preload（窗口 / 托盘 / BootGate 引导 / sidecar / Computer Use 浮窗 / 独立预览窗）
src/                 React 渲染层（views 九大页面、components 资源面板与产物预览、store、api、styles）
runtime/             本地 Python harness（main.py + core/ 会话/队列/审批/编排/定时/Computer Use · routers/ FastAPI 路由）
scripts/             构建（build_win.py）、离线运行时（prepare_offline_runtime.py）、冒烟与 E2E 验证脚本
build/               应用图标（icon.ico / icon.png / icon@1024.png）
docs/screenshots/    README 产品截图（真实打包版截取）
resources/runtime/   随包离线运行时（由 prepare_offline_runtime.py 生成，体积大、不入库）
```

---

## 📌 开发进度（诚实标注）

**✅ 已完成，能直接用**：九大功能页全通；本地 / 云端双模式切换；统一资源面板与内联资源标签；Computer Use（ESC 接管 + 逐次审批）；语音（厂商密钥自动档 + 本地 whisper 离线兜底）；定时任务与运行记录；连续发送队列 + 引导会话；AskUser 人在环 + 断点续跑；执行链路抽屉；本地产物原地预览与独立预览窗；BootGate 首次引导与离线运行时；NSIS 安装包与免安装目录。

**🧪 已经实测**：浏览器里资源面板键盘 / 鼠标全流程 45/45；**打包后的真实 Electron 应用**里实测 46/46（点击资源面板任意位置后方向键、空格、Enter、Esc 均正常，全程 0 页面报错）；仓库自带 `smoke_test.py`、`queue_smoke_test.py`、`computer_use_e2e_test.py`、`computer_use_live_verify.py`、`orch_hitl_e2e_test.py`、`cloud_integration_test.py`、`diag_trace.py` 等验证脚本。

**⚠️ 认下的边界（不藏着）**：

- 目前只打包 **Windows x64**（NSIS）；macOS / Linux 尚未出包。
- 云端知识库、技能仓库云端同步、编排同步、连接器同步与云端模式都依赖一个可用的 DRAGON-AI 云端账号（默认演示地址或自建私有化）；不登录可以纯本地跑，但没有企业知识库与云端资产。
- 本地 whisper 离线语音：引擎（faster-whisper 及依赖）与模型需在「模型配置 → 语音输入」按需下载安装一次（约 1~2 分钟），装好之后断网可用。
- 「引导会话」（把排队消息注入当前轮次）目前仅本地模式且有运行中轮次时可用，界面会明确提示。
- 首次安装的依赖准备（用离线 wheel 建 venv）比之后冷启动慢；「约 6 秒」指已有环境时的启动引导实测。
- 云端中台侧的 **Agent 应用级评测与自动化调优**（评测集、版本对比、回归跑批）尚未落地，是云端路线图第 1 项。

---

## 🗺 路线图

1. **GitHub Releases 与自动更新通道**：安装包自动分发、版本提示与增量更新
2. **macOS / Linux 打包**，补齐跨平台窗口行为
3. **本地工作区继续打磨**：大文件与批量产物、更多原地预览格式与独立窗口能力
4. **与云端路线图同步**：Agent 评测 / 回归（评测集、版本对比、批量跑批）
5. **私有化一键连接**：自建云端地址探测、登录引导与部署文档衔接
6. **定时任务增强**：错过执行的补偿策略与运行结果提醒

---

## 💬 交流与反馈

Issues 与 PR 都欢迎 —— 报 bug 时带上「执行链路」抽屉截图（或 `logs/main.log` 片段），定位会快很多。

<table>
<tr>
<td width="50%">

**先用起来，再决定是否引入内部**

🚀 云端在线体验：http://8.146.233.56:12345
`viewer` / `viewer`

💻 桌面端仓库：[DRAGON-AI-DESKTOP](https://github.com/Anton2025-11-06/DRAGON-AI-DESKTOP)
📦 云端中台仓库：[DRAGON-AI](https://github.com/Anton2025-11-06/DRAGON-AI)
🇨🇳 Gitee 国内加速：https://gitee.com/Anton2022/dragon-ai

</td>
<td width="50%">

**加微信聊聊需求 / 拉你进交流群**
（备注 DRAGON-AI）

微信二维码、云端架构一图流、3 分钟视频与部署指南，都在云端仓库 README：
https://github.com/Anton2025-11-06/DRAGON-AI

</td>
</tr>
</table>

---

<p align="center">如果这个桌面端帮你把数据留在了自己手里、还顺手省掉了几个工具，点个 Star ⭐<br/>也欢迎去云端仓库给 <a href="https://github.com/Anton2025-11-06/DRAGON-AI">DRAGON-AI</a> 点一颗 —— 两边一起用，才是完全体。</p>
