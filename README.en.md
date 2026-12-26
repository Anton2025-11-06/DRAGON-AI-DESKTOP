<div align="center">

<img src="logo.png" width="140" alt="DRAGON-AI Desktop logo" />

# DRAGON-AI Desktop

**Local & cloud dual-mode desktop AI workbench — an enterprise-grade AI agent that actually gets work done, on your own machine.**

A local agent that really runs code · Computer Use that drives your own apps · voice & runtime that work offline · one click into the enterprise AI middle platform

[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-0078D6)](#quickstart)
[![Cloud Demo](https://img.shields.io/badge/live_demo-viewer%20%2F%20viewer-FF6A00)](http://8.146.233.56:12345)
[![Cloud Platform](https://img.shields.io/badge/cloud_platform-DRAGON--AI-1F6FEB)](https://github.com/Anton2025-11-06/DRAGON-AI)
[![Stars](https://img.shields.io/github/stars/Anton2025-11-06/DRAGON-AI-DESKTOP?style=social)](https://github.com/Anton2025-11-06/DRAGON-AI-DESKTOP)
[![Gitee](https://img.shields.io/badge/Gitee-cloud_mirror-C71D23)](https://gitee.com/Anton2022/dragon-ai)

<br/>

### 💻 **[ Quick start · put it on your machine ](#quickstart)**

Electron 33 + local agentscope harness + SQLite · no Python / Node to install, offline runtime bundled · Apache-2.0

### ☁️ **[ Cloud demo · nothing to install ](http://8.146.233.56:12345)**

User `viewer` · Password `viewer` · a read-only demo account, poke around freely

### 📦 **[ Cloud platform DRAGON-AI · open-source enterprise AI middle platform ](https://github.com/Anton2025-11-06/DRAGON-AI)**

Same account — knowledge bases / skills / orchestration / connectors / models all shared · [Gitee mirror](https://gitee.com/Anton2022/dragon-ai)

[中文](README.md) / [English](README.en.md)

</div>

> **In one line**: we split the "enterprise AI workbench" in two — the **desktop app** owns your files, your apps and your privacy; the **cloud middle platform** owns team sharing, enterprise knowledge and governance. One account stitches the two into a single workflow, **one click between local and cloud**.
>
> The desktop is neither a shell around the cloud nor an island: **local for private, real-time work; cloud for sharing and governance**.

<img src="docs/screenshots/01-home.png" alt="DRAGON-AI Desktop main window (real packaged build)" width="100%" />

---

## ⚡ 30 seconds of numbers

**9** feature pages ｜ **2** run modes, one click apart ｜ **4** agent orchestration modes ｜ **14** tables in local SQLite ｜ **12+** artifact types previewed in place ｜ **130+** offline Python wheels ｜ **3** auto-tier speech-to-text vendors + local whisper fallback ｜ cold-boot measured at **~6 s**

---

## 🔥 What it does for you

- 🤖 **Give it a sentence, get a deliverable on your own disk** — the deep-exploration agent reads files, writes scripts, runs Python / Node, installs dependencies and looks things up inside your local workspace; reports, spreadsheets, slides and charts land in `output/`. **docx / pptx / xlsx / CSV / PDF / images / audio & video / Markdown / HTML / code (Monaco) / text / drawio & excalidraw diagrams preview in place**, and any artifact can pop out into a standalone preview window.
- 🖱 **Let the AI actually use your computer (Computer Use)** — enumerate windows, take screenshots, drive mouse and keyboard on your own apps; a top-of-screen "DRAGON-AI is operating · ESC to stop" overlay stays visible and **ESC takes over at any moment**; two tool-permission levels ("ask every time / bypass") gate sensitive actions call by call.
- ⏰ **It works on schedule (desktop-only)** — `every:30m` / `daily:09:30` / five-field cron; built-in templates for daily briefings, weekly reports, disk cleanup reminders, knowledge-base patrols; each run opens a local session and leaves a run record.
- 📬 **While one turn is running, the next message is already queued (desktop-only)** — keep typing: messages enter the send queue, where you can drag to reorder, edit or delete; "guide the session" injects a queued message into the live turn (local mode) instead of waiting it out.
- 🎙 **Voice input that survives going offline** — transcription first goes through the vendor-key auto tier (qwen3-asr-flash / whisper-1 / glm-asr, zero config); install the local faster-whisper engine and download a model under "Model config → Voice input" once, and **Chinese transcription keeps working with no network**.
- 🗂 **Attaching resources feels effortless** — `/`, `@` or the "add resource" button open the same resource panel: `↑` `↓` to move, `←` `→` to switch category, `Space` to tick, `Enter` to confirm, `Esc` to close; selected skills / connectors / knowledge bases / agents become **inline chips** inside the composer (Backspace removes a whole chip) and **can be swapped every turn**.
- 🧠 **It remembers, asks, and shows its work** — agentscope native long-term memory; AskUser cards pause mid-turn for a parameter and resume from the breakpoint once you answer; every turn expands into an **execution-trace drawer**: which model, which ReAct iteration, how many tokens, how long, which sources were hit, failed steps highlighted red with a "failures only" filter.

---

## 🗂 One panel for every resource

<img src="docs/screenshots/02-resource-panel.png" alt="Unified resource panel" width="100%" />

Agents / skills / connectors / knowledge bases / attachments share one panel, driven by the same source as the inline chips: tick to mount, Backspace to detach; use `←` `→` to switch category — and wherever you click inside the panel, the arrow keys keep working.

| Action | Key |
|---|---|
| Search resources | just type, or click the search box |
| Move highlight | `↑` / `↓` |
| Switch category (all / agents / skills / connectors / knowledge bases / attachments) | `←` / `→` |
| Tick / untick the current item | `Space` |
| Confirm and close | `Enter` |
| Close the panel (ticked items stay in the composer) | `Esc` |

Sessions in the sidebar support a right-click menu (rename / pin / delete), `Ctrl+K` search and a draggable width; any conversation exports to Markdown in one click.

---

## 🔁 Local & cloud dual mode, one click apart

Two pills sit in the top bar — "local run / cloud run" and "ask every time / bypass" — and the chat header always tells you whether you are on "local agent · local workspace" or "cloud agent · AI middle platform".

| | 🖥 Local run | ☁️ Cloud run |
|---|---|---|
| Where the agent runs | Your own machine (local agentscope harness, SQLite store) | DRAGON-AI cloud (one persistent sandbox per user) |
| Whose model keys | Any OpenAI-compatible / DashScope key you configure | Models already granted in the cloud |
| Where files live | Local workspace — data never leaves your machine | Cloud sandbox persistent volume — pick it up from any machine |
| Where state lives | Local SQLite (14 tables); no MySQL / Redis / Nacos needed | Cloud MySQL / Redis / ES / Neo4j |
| Best for | Intranet work, sensitive files, offline / weak network | Keep going from anywhere, keep running after you close the lid |

---

## 🔗 Desktop × cloud: one account, everything shared

- **One account**: sign in to the cloud under "Settings & account" (default demo endpoint `http://8.146.233.56:12345`, editable to your own private deployment); agents, knowledge bases, skills and connectors are shared under the same account, and an expired session prompts you to sign in again.
- **Two-way orchestration sync**: single / team / goal / SOP — configs are saved locally into SQLite, can be "synced to cloud" for sharing, or "pulled from cloud" (with full prompts and member configs) to run on the local runtime.
- **Knowledge base direct**: pick a knowledge base, mount it to the conversation, search by document name, upload local documents to the cloud knowledge base, watch parsing / vector status; cloud originals are cached into the local workspace and rendered by the same artifact previewer.
- **Shared skill repo**: install cloud skills locally in one click, sync local skills back to the cloud team in one click; upload skill zips and edit the whole skill tree (`SKILL.md` / `scripts/` / `references/`) in place.
- **Connectors / MCP**: a built-in "computer control" tool; one-click sync of cloud connectors (DingTalk / Feishu / Tencent Docs …); CLI-hosted connectors open an auth dialog (authorisation link + user code + live command output); custom HTTP-streaming / SSE / local-command connectors are also supported.
- **Models wired through**: cloud mode reuses the models granted in the cloud; local mode takes your own models with a connectivity "test", an audio-endpoint flag, and forms that can pull values from the cloud.

---

## 🖥 Nine pages at a glance

| Page | What you can do | Local | Cloud |
|---|---|:--:|:--:|
| **Deep exploration** | Continuous chat with the local / cloud agent; thinking, tool calls and replies interleaved as one timeline; AskUser cards, send queue, conversation export, execution-trace drawer | ✅ | ✅ |
| **Agent orchestration** | Single / team / goal / SOP modes; template library; save locally, sync to cloud, pull from cloud | ✅ | ✅ |
| **Scheduled tasks** | `every:30m` / `daily:09:30` / five-field cron + templates + run records (desktop-only) | ✅ | — |
| **Skill repo** | Create local skills, upload zips, edit the skill tree; install cloud skills locally, sync local skills to cloud | ✅ | ✅ |
| **Cloud knowledge base** | Pick, mount, search documents, upload, parsing / vector status, document preview | sign-in | ✅ |
| **Connectors / MCP** | Built-in "computer control"; sync cloud connectors; CLI auth dialog; custom connectors | ✅ | ✅ |
| **Model config** | Local models & keys, connectivity test, voice input (auto tier / local whisper engine + model download), cloud-granted models | ✅ | ✅ |
| **Local workspace** | File tree, breadcrumbs, file preview / edit, quick Python / Node.js runs, runtime & offline-dependency info | ✅ | — |
| **Settings & account** | Unified cloud sign-in, local / cloud switch, tool permissions, dark / light theme, close behaviour, local runtime diagnostics | ✅ | ✅ |

---

## 📸 A quick look (screenshots from the real packaged Electron build)

<table>
<tr>
<td width="50%"><img src="docs/screenshots/03-agents.png" alt="Agent orchestration" width="100%" /><br/><sub><b>Agent orchestration</b>: single / team / goal / SOP, two-way sync with the cloud</sub></td>
<td width="50%"><img src="docs/screenshots/04-tasks.png" alt="Scheduled tasks" width="100%" /><br/><sub><b>Scheduled tasks</b>: templates + every / daily / cron rules, runs on time</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/05-models.png" alt="Model config" width="100%" /><br/><sub><b>Model config</b>: local models & keys, connectivity test, voice input, cloud grants</sub></td>
<td width="50%"><img src="docs/screenshots/06-skills.png" alt="Skill repo" width="100%" /><br/><sub><b>Skill repo</b>: local skills and cloud skills, synced both ways</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/07-knowledge.png" alt="Cloud knowledge base" width="100%" /><br/><sub><b>Cloud knowledge base</b>: pick, mount, upload, and see document status</sub></td>
<td width="50%"><img src="docs/screenshots/08-connectors.png" alt="Connectors / MCP" width="100%" /><br/><sub><b>Connectors / MCP</b>: built-in computer control, cloud sync, CLI auth dialog</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/09-settings.png" alt="Settings & account" width="100%" /><br/><sub><b>Settings & account</b>: unified account, run mode, tool permissions, theme, close behaviour</sub></td>
<td width="50%"></td>
</tr>
</table>

---

## 🥊 Against the desktop peers: WorkBuddy / DSH — and whatever you use today

> Legend: ✅ have it ｜ ⚠️ partial / tied to an ecosystem or paid tier ｜ ❌ nothing published

| Capability | **DRAGON-AI Desktop** | WorkBuddy (Tencent) | DSH (DeepSeek Harness) |
|---|:--:|:--:|:--:|
| Positioning | open-source desktop workbench + self-hosted AI middle platform | closed-source commercial office AI workbench | open-source agent runtime framework |
| Built from zero, source yours | ✅ Apache-2.0; desktop through platform, fully readable and modifiable | ❌ closed | ✅ MIT |
| Local / cloud dual mode | ✅ one click; one account, same data both ways | ✅ local + cloud (cloud tied to Tencent's ecosystem) | ⚠️ mostly local; cloud is DIY |
| Interop with a cloud platform | ✅ point it at your own private platform: KB / skills / orchestration / models / connectors | ⚠️ Tencent's own ecosystem | ❌ bring your own model API, no companion platform |
| Computer Use (drive local apps) | ✅ window enumeration + screenshots + input + ESC takeover + per-call approval | ⚠️ file operations in authorised folders | ⚠️ via plugins / tools |
| Voice input | ✅ vendor-key auto tier + local whisper offline fallback | ✅ | ⚠️ plugin needed |
| Scheduled tasks | ✅ every / daily / cron | ✅ local + cloud | ✅ local |
| Multi-agent orchestration | ✅ single / team / goal / SOP, synced with the cloud | ⚠️ built-in expert parallelism | ✅ workflows / sub-agents |
| Approval + human-in-the-loop | ✅ per-tool ask / bypass + AskUser breakpoint resume | ⚠️ | ⚠️ plugin-based |
| Private deployment (ACL / audit / model distribution included) | ✅ the whole cloud platform moves into your data centre; the desktop connects to it | ❌ closed SaaS | ⚠️ self-hosted framework, no governance layer |
| Cost shape | your hardware + your model keys; no seat subscription | subscription | pay-per-token |
| Time to first result | install and go; or point it at your own platform | low | medium–high (environment / plugins) |

> Wrap-up: **WorkBuddy hands you a finished car, DSH hands you a chassis you can rebuild, DRAGON-AI hands you the car + the chassis + the fleet control tower (the cloud platform) — all open source, all able to move into your own data centre.** Rows for WorkBuddy / DSH come from public information; everything moves fast and wrong cells are welcome as issues — and feel free to bring whichever platform you use today for a line-by-line comparison.
>
> The fuller enterprise comparisons (two big tables against WorkBuddy / BISHENG / MaxKB / Aliyun AgentStudio / Dify / RAGFlow / HiAgent) live in the cloud repository's README.

---

## ☁️ The other half lives in the cloud: DRAGON-AI, the open-source enterprise AI middle platform

> The desktop handles "one person, one computer" with speed and privacy; **when the team needs sharing, governance, and heavy jobs running 7×24, sign into the cloud middle platform with the same account.**

Once you sign in (default `http://8.146.233.56:12345`, or your own private deployment), the desktop suddenly has a whole backend behind it:

- 🧊 **One persistent cloud sandbox per user**: it really installs dependencies, runs code and produces files; a persistent volume keeps deliverables across sessions, surviving sandbox rebuilds, and keeps running after you shut down your laptop.
- 📚 **Enterprise knowledge bases**: document / image-text / audio-video bases, four-way hybrid retrieval over BM25 + dense vectors + rerank + graph, answers with citations, and **five built-in RAGAS metrics** to score retrieval quality.
- 🧩 **Model gateway + model square**: 12 capability types × 3 providers behind one OpenAI-compatible entry; onboard → apply → approve → issue key → quota / QPS → connectivity test → toggle online, fully audited.
- 🔁 **Visual workflow orchestration**: 21 node types including a human-approval node and nested sub-workflows; the execution contract is just three concepts: `executionId` / `pendingApprovals` / `submit`.
- 🔌 **Five MCP auth flavours (NONE / STATIC / OAUTH / DEVICE / CLI)**: non-standard IdPs such as DingTalk and Feishu are configurable; connectors that require a vendor CLI log in by QR inside the sandbox — with a genuine one-click logout.
- 🏢 **Enterprise governance**: seven resource types resolve through one ACL engine (`ADMIN ∪ owner ∪ data scope ∪ explicit grant`), department-tree five-level data scopes, audit, rate limiting, instant session revocation.
- 📤 **Publish knowledge / capability both ways**: expose retrieval as REST or MCP (Streamable HTTP / SSE); external agents subscribe with a token, and tool inputs are pruned per subscription profile.

**Cloud in 30 seconds of numbers**: **6** business services ｜ **4** non-preempting execution pipelines ｜ **21** workflow node types ｜ **12** model capabilities × **3** providers ｜ **4** agent collaboration modes ｜ **5** MCP auth flavours ｜ **7** resource types sharing one ACL engine ｜ **5** RAGAS retrieval metrics ｜ **28** tables created by a single SQL file

| Entry | Where |
|---|---|
| 🚀 Cloud demo (nothing to install) | http://8.146.233.56:12345 · user `viewer` / password `viewer` (read-only demo account) |
| 📦 Cloud platform source (GitHub) | https://github.com/Anton2025-11-06/DRAGON-AI |
| 🇨🇳 Faster in China (Gitee) | https://gitee.com/Anton2022/dragon-ai |
| 📺 3-minute tour video | [GitHub](https://github.com/Anton2025-11-06/DRAGON-AI/raw/master/docs/AI%E4%B8%AD%E5%8F%B0%E4%BB%8B%E7%BB%8D.mp4) · [Gitee (faster in China)](https://gitee.com/Anton2022/dragon-ai/raw/master/docs/AI%E4%B8%AD%E5%8F%B0%E4%BB%8B%E7%BB%8D.mp4) |
| 🗺 Architecture diagram · deploy guide · WeChat group | See the cloud repo README (`docs/项目总体架构.drawio.png`, `docs/DEPLOY.md`, `docs/chatME.png`) |

---

## 🤝 How they work together: four typical combos

| Scenario | 🖥 What the desktop does | ☁️ What the cloud does |
|---|---|---|
| Sensitive data / intranet work | Switch to "local run": files never leave the machine, local SQLite + offline runtime, works without network | Not involved; switch back to the cloud whenever needed |
| Travelling / commuting / after hours | Switch to "cloud run": pick up knowledge bases, skills, orchestration and models under the same account | The cloud sandbox keeps running 7×24; grab the deliverables from any machine |
| Team collaboration | Draft skills, tune orchestration, test locally; sync / upload in one click | Share with the team, apply ACL grants and audit by department / role / user group |
| Enterprise Q&A and model governance | Mount cloud knowledge bases in chat, upload local documents directly; bring your own keys locally | Four-way hybrid retrieval with citations; model apply-approve-quota-online governance |

---

<a id="quickstart"></a>

## 🚀 Quick start

### Option 1: nothing to install — try the cloud first (30 seconds)

Open [http://8.146.233.56:12345](http://8.146.233.56:12345) and sign in with `viewer` / `viewer` (read-only demo account). Come back and build the desktop app afterwards — both share the same account system.

### Option 2: build and install the desktop app

The build produces two flavours: `dist/DRAGON-AI-Desktop-1.0.0-x64.exe` (NSIS installer, install directory selectable, data kept on uninstall by default) and `dist/win-unpacked/` (portable folder — just run `DRAGON-AI Desktop.exe`). The installer bundles an offline Python / Node runtime and 130+ offline wheels, so **end users do not need Python or Node.js pre-installed**.

Building from source (needs Node.js 20+ and Python 3.11+, verified on Windows 10/11 x64):

```powershell
git clone https://github.com/Anton2025-11-06/DRAGON-AI-DESKTOP.git
cd DRAGON-AI-DESKTOP
npm install

# Optional: pre-download the bundled offline runtime (portable Python + Node + offline wheels)
# so packaging / first launch need no network
python scripts\prepare_offline_runtime.py

# Dev loop: Vite renderer + Electron window + local Python sidecar
npm run dev

# One-shot Windows installer (mirror & disk checks built in: typecheck -> smoke test -> build -> NSIS)
python scripts\build_win.py
# or: scripts\build-win.bat
```

### What happens on first launch

The BootGate walks through four stages automatically:

1. `probe` — check whether the local harness is already running (default port `17890`);
2. `bootstrap` — unpack the bundled Python / Node and create the venv from offline wheels (first install takes a bit longer, later launches reuse it; a cold boot with an existing environment measured ~6 s);
3. `serve` — start the local FastAPI harness (agentscope 2.x, SQLite store);
4. `ready` — the main window opens; **you can work entirely locally without signing in to the cloud**.

Next, add a local model under "Model config" (OpenAI-compatible / DashScope), or sign in under "Settings & account" to use the models already granted in the cloud — then start chatting.

### Data directory & environment variables

All local state lives under the user-data directory — **nothing is written to system directories**:

```
%APPDATA%\DRAGON-AI-DESKTOP\
├─ workspace\          # local workspace (skills/ Memory/ output/ tmp/ cloud-kb/ README.md)
├─ runtime\            # local Python venv and Node
├─ dragon_desktop.db   # SQLite (14 tables: sessions / messages / traces / queue / tasks / orchestration / connectors …)
├─ logs\main.log       # Electron main-process log
└─ window.json         # window & close policy
```

| Environment variable | Effect |
|---|---|
| `DRAGON_USER_DATA` | Use a specific user-data directory (test isolation / multiple environments side by side) |
| `DRAGON_PORTABLE=1` | Portable mode: data lands in `user-data/` next to the app |
| `DRAGON_RENDERER_URL` | Dev mode: point to the Vite renderer URL |
| `DRAGON_RENDERER_PORT` | Dev renderer port (default `5173`) |
| `DRAGON_HARNESS_PORT` | Local harness port (default `17890`) |
| `DRAGON_PYTHON` | Fallback Python path when the venv is unavailable |

### Handy commands

| Command | What it does |
|---|---|
| `npm run dev` | Vite + Electron + local harness in one go (dev loop) |
| `npm run dev:renderer` | Renderer web page only (no title bar / frameless desktop behaviour) |
| `npm run dev:electron` | Compile the main process and launch Electron only |
| `npm run typecheck` | TypeScript type check |
| `npm run build` | Build the renderer + compile the Electron main process |
| `npm run dist:win` | Same as `python scripts\build_win.py`: Windows installer (`--dir` builds the portable folder only, `--skip-checks` skips checks) |
| `python scripts\prepare_offline_runtime.py` | Generate `resources/runtime/` offline runtime (add `--force-wheels` after requirement changes) |

**Close behaviour** (Settings & account → when closing the window): `ask every time` / `run in background` (minimise to the system tray, scheduled tasks keep running) / `quit directly`. The app holds a single-instance lock; the main window is 1440×920 (minimum 1080×700) with a frameless custom title bar; artifacts open in a standalone 1180×820 preview window.

---

## 🧱 Architecture in one diagram

```mermaid
flowchart TB
  subgraph Desktop["DRAGON-AI Desktop (Electron 33 · Windows)"]
    UI["React 18 + Vite 6 renderer<br/>9 pages · custom title bar · dark/light themes"]
    Main["Electron main process<br/>single instance · tray · close policy · standalone preview · CU overlay"]
    Sidecar["Local Python Harness (FastAPI :17890)<br/>agentscope 2.x · sessions / queue / approvals / scheduler / Computer Use / voice"]
    DB[("SQLite · dragon_desktop.db<br/>14 tables")]
    WS["Local workspace workspace/<br/>skills · Memory · output · cloud-kb"]
    UI -->|"/api/*"| Sidecar
    Main -->|"BootGate: probe → bootstrap → serve → ready"| Sidecar
    Sidecar --> DB
    Sidecar --> WS
  end
  Cloud["☁️ DRAGON-AI cloud AI middle platform<br/>http://8.146.233.56:12345 (or your own private deployment)"]
  Sidecar -->|"same-account JWT · orchestration / skills / knowledge bases / connectors / models"| Cloud
```

**Stack**: Electron 33 + electron-builder (NSIS) · React 18 + TypeScript + Vite 6 + zustand · Monaco / docx-preview / pptx-preview / xlsx / react-markdown · Python FastAPI + agentscope 2.x + SQLite (no MySQL / Redis / Nacos) · bundled offline runtime (portable Python 3.13 + Node 22 + 130+ wheels, faster-whisper installed on demand) · Computer Use overlay 680×84, always-on-top, click-through, global `Esc` cancel · inline PDF via `plugins: true`.

---

## 📁 Repository layout

```
electron/            Electron main process + preload (window / tray / BootGate / sidecar / Computer Use overlay / standalone preview)
src/                 React renderer (views: the nine pages; components: resource panel & artifact previews; store, api, styles)
runtime/             Local Python harness (main.py + core/ sessions/queue/approvals/orchestration/scheduler/Computer Use · routers/ FastAPI routes)
scripts/             Build (build_win.py), offline runtime (prepare_offline_runtime.py), smoke & E2E verification scripts
build/               App icons (icon.ico / icon.png / icon@1024.png)
docs/screenshots/    Product screenshots for this README (captured from the real packaged build)
resources/runtime/   Bundled offline runtime (generated by prepare_offline_runtime.py; large, not committed)
```

---

## 📌 Development status (honest)

**✅ Done, usable today**: all nine pages working; local / cloud dual-mode switch; unified resource panel and inline resource chips; Computer Use (ESC takeover + per-call approval); voice (vendor-key auto tier + local whisper offline fallback); scheduled tasks with run records; send queue + guide session; AskUser human-in-the-loop with breakpoint resume; execution-trace drawer; in-place artifact previews and the standalone preview window; BootGate first-run flow and offline runtime; NSIS installer and portable folder.

**🧪 Verified**: the resource panel keyboard / mouse flows pass 45/45 in the browser; **the real packaged Electron app** passes 46/46 (after clicking anywhere in the resource panel, arrow keys, Space, Enter and Esc all behave, with zero page errors); the repo ships verification scripts such as `smoke_test.py`, `queue_smoke_test.py`, `computer_use_e2e_test.py`, `computer_use_live_verify.py`, `orch_hitl_e2e_test.py`, `cloud_integration_test.py` and `diag_trace.py`.

**⚠️ Boundaries we own (no hiding)**:

- Only **Windows x64** is packaged (NSIS) for now; macOS / Linux builds are not out yet.
- Cloud knowledge bases, cloud skill sync, orchestration sync, connector sync and cloud mode all require a working DRAGON-AI cloud account (the default demo endpoint or your own private deployment). Without signing in you can still run fully locally — just without the enterprise knowledge bases and cloud assets.
- Local whisper offline speech: the engine (faster-whisper and its dependencies) and the model must be downloaded once under "Model config → Voice input" (about 1–2 minutes); after that it works with no network.
- "Guide session" (injecting a queued message into the running turn) currently only works in local mode with an active turn; the UI says so explicitly.
- First-time dependency setup (creating the venv from offline wheels) is slower than later cold boots; the "~6 s" figure refers to booting with an existing environment.
- On the cloud side, **agent-level evaluation and auto-tuning** (eval sets, version diffing, regression runs) is not built yet — it is roadmap item #1 of the cloud platform.

---

## 🗺 Roadmap

1. **GitHub Releases & auto-update channel**: installer distribution, version prompts and delta updates
2. **macOS / Linux packaging**, with platform-appropriate window behaviour
3. **Keep polishing the local workspace**: large files and batch artifacts, more in-place preview formats and standalone-window capabilities
4. **In step with the cloud roadmap**: agent evaluation / regression (eval sets, version diffing, batch runs)
5. **One-click private deployment hookup**: endpoint probing, sign-in guidance and deployment-doc handoff
6. **Scheduled-task upgrades**: missed-run catch-up policy and run-result notifications

---

## 💬 Community

Issues and PRs are very welcome — attaching the execution-trace drawer screenshot (or a `logs/main.log` snippet) makes bugs much faster to pin down.

<table>
<tr>
<td width="50%">

**Try it first, then decide whether to bring it in-house**

🚀 Cloud demo: http://8.146.233.56:12345
`viewer` / `viewer`

💻 Desktop repo: [DRAGON-AI-DESKTOP](https://github.com/Anton2025-11-06/DRAGON-AI-DESKTOP)
📦 Cloud platform repo: [DRAGON-AI](https://github.com/Anton2025-11-06/DRAGON-AI)
🇨🇳 Gitee mirror: https://gitee.com/Anton2022/dragon-ai

</td>
<td width="50%">

**WeChat for feedback / to join the user group**
(mention DRAGON-AI)

The WeChat QR code, the cloud architecture diagram, the 3-minute video and the deploy guide all live in the cloud repo README:
https://github.com/Anton2025-11-06/DRAGON-AI

</td>
</tr>
</table>

---

<p align="center">If this desktop app kept your data on your own machine and saved you a couple of tools, a Star is appreciated ⭐<br/>and feel free to give <a href="https://github.com/Anton2025-11-06/DRAGON-AI">DRAGON-AI</a> a star too — together is the full picture.</p>
