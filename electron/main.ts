import { app, BrowserWindow, dialog, globalShortcut, ipcMain, screen, shell, Tray, Menu, nativeImage } from 'electron';
import { spawn, ChildProcess } from 'child_process';
import * as http from 'http';
import * as path from 'path';
import * as fs from 'fs';

const DEFAULT_PORT = 17890;
/** 必须与 runtime/core/config.py 的 APP_NAME 一致，否则 SQLite 会分裂成两份 */
const APP_DIR = 'DRAGON-AI-DESKTOP';

let mainWindow: BrowserWindow | null = null;
let sidecar: ChildProcess | null = null;
let runtimePort = DEFAULT_PORT;
let runtimeInfo: Record<string, unknown> = {};
/** booting → ready / failed；渲染层据此决定是否遮罩，失败后可点「重试」 */
let runtimeState: 'booting' | 'ready' | 'failed' = 'booting';
let runtimeStage = { step: 'prepare', label: '正在准备本地运行时…', detail: '' };
/** 引导完成后按 bootstrap 报回来的解释器路径起 sidecar（venv 优先于随包 python） */
let sidecarPython = '';
/** 关闭策略：ask=每次问 / background=藏到后台(托盘) / quit=直接退出 */
type CloseBehavior = 'ask' | 'background' | 'quit';
let closeBehavior: CloseBehavior = 'ask';
let tray: Tray | null = null;
/** 真正要退 app 才置位：绕过 close 拦截，否则 background/ask 会把退出也吃掉 */
let isQuitting = false;

const delay = (ms: number) => new Promise((r) => setTimeout(r, ms));
const isDev = () => process.env.NODE_ENV === 'development' || !app.isPackaged;

function appRoot(): string {
  return app.isPackaged ? process.resourcesPath : path.join(__dirname, '..');
}

/**
 * 用户数据目录：默认系统 APPDATA/DRAGON-AI-DESKTOP。
 *
 * 早期版本落在安装目录旁的 user-data：装进 Program Files 时普通权限写不进去
 * （引导静默失败、界面永远黑），卸载还会连 SQLite 与本地工作区一起没掉。
 * 只有 DRAGON_PORTABLE=1 才保留便携布局（整目录拷来拷去的用法）。
 */
function userDataDir(): string {
  if (process.env.DRAGON_USER_DATA) return process.env.DRAGON_USER_DATA;
  if (process.env.DRAGON_PORTABLE === '1') return path.join(appRoot(), 'user-data');
  return path.join(app.getPath('appData'), APP_DIR);
}

/** 一次性搬迁旧 user-data（只在新目录还没有库、旧目录有库时整体复制，原样保留） */
function migrateLegacyUserData(target: string): void {
  const legacy = path.join(appRoot(), 'user-data');
  if (!fs.existsSync(legacy)) return;
  if (path.resolve(legacy) === path.resolve(target)) return;
  if (fs.existsSync(path.join(target, 'dragon_desktop.db'))) return;
  if (!fs.existsSync(path.join(legacy, 'dragon_desktop.db'))) return;
  try {
    fs.mkdirSync(target, { recursive: true });
    fs.cpSync(legacy, target, { recursive: true });
    console.info(`[boot] 已迁移历史用户数据 ${legacy} -> ${target}`);
  } catch (e) {
    console.warn('[boot] 迁移历史用户数据失败：', e);
  }
}

const TARGET_USER_DATA = userDataDir();
app.setPath('userData', TARGET_USER_DATA);

/** 窗口偏好（关闭策略）落盘：让原生 Alt+F4 / 任务栏关闭也能读到上次选择 */
const WINDOW_SETTING_FILE = path.join(TARGET_USER_DATA, 'window.json');
function loadWindowSettings(): void {
  try {
    const j = JSON.parse(fs.readFileSync(WINDOW_SETTING_FILE, 'utf8'));
    if (j.closeBehavior === 'quit' || j.closeBehavior === 'background' || j.closeBehavior === 'ask') {
      closeBehavior = j.closeBehavior;
    }
  } catch {
    // 首次运行没有这个文件，默认 ask
  }
}
function saveWindowSettings(): void {
  try {
    fs.mkdirSync(path.dirname(WINDOW_SETTING_FILE), { recursive: true });
    fs.writeFileSync(WINDOW_SETTING_FILE, JSON.stringify({ closeBehavior }), 'utf8');
  } catch (e) {
    console.warn('[win] 保存窗口偏好失败：', e);
  }
}

/**
 * 主进程日志兜底。
 *
 * 打包件从终端启动时 stdout 是管道，终端一关管道就断，此后任何 console.log 或
 * process.stdout.write 都会同步抛 EPIPE；主进程没有兜底就会弹原生模态错误框，
 * 主线程卡在模态循环里 —— 窗口不显示、引导不再往下走，看起来就是「打开没反应、
 * 一直黑屏」。这里把写失败吞掉，并顺手把日志落盘（双击启动时原本无处可查）。
 */
const MAIN_LOG_FILE = path.join(TARGET_USER_DATA, 'logs', 'main.log');
/** harness 访问日志会持续刷进来，留 2MB 足够排查一次现场，再多就是占用户盘 */
const MAIN_LOG_MAX_BYTES = 2 * 1024 * 1024;
let mainLogReady = false;

function fmtLog(v: unknown): string {
  if (typeof v === 'string') return v;
  if (v instanceof Error) return v.stack || v.message;
  try {
    return JSON.stringify(v);
  } catch {
    return String(v);
  }
}

function appendMainLog(line: string): void {
  try {
    if (!mainLogReady) {
      fs.mkdirSync(path.dirname(MAIN_LOG_FILE), { recursive: true });
      try {
        if (fs.statSync(MAIN_LOG_FILE).size > MAIN_LOG_MAX_BYTES) {
          fs.renameSync(MAIN_LOG_FILE, `${MAIN_LOG_FILE}.1`);
        }
      } catch {
        // 还没有日志文件
      }
      mainLogReady = true;
    }
    fs.appendFileSync(MAIN_LOG_FILE, `[${new Date().toISOString()}] ${line}\n`, 'utf8');
  } catch {
    // 日志写不进去不影响启动
  }
}

function safeWrite(stream: NodeJS.WriteStream, text: string): void {
  try {
    if (stream && !stream.destroyed) stream.write(text);
  } catch {
    // 管道断了就丢掉这行
  }
}

for (const stream of [process.stdout, process.stderr]) {
  stream?.on?.('error', () => { /* 有监听器 Node 就不再抛出 */ });
}

(['log', 'info', 'warn', 'error'] as const).forEach((level) => {
  const raw = console[level].bind(console) as (...args: unknown[]) => void;
  console[level] = (...args: unknown[]) => {
    appendMainLog(`[${level}] ${args.map(fmtLog).join(' ')}`);
    try {
      raw(...args);
    } catch {
      // 同上：写终端失败不影响主流程
    }
  };
});

process.on('uncaughtException', (e) => appendMainLog(`[uncaught] ${e?.stack || e}`));
process.on('unhandledRejection', (e) => appendMainLog(`[rejection] ${fmtLog(e)}`));

function pushStage(step: string, label: string, detail = ''): void {
  runtimeStage = { step, label, detail };
  console.info(`[boot] ${step}: ${label}${detail ? ` (${detail})` : ''}`);
  try {
    mainWindow?.webContents.send('runtime:stage', {
      state: runtimeState, ...runtimeStage, ts: Date.now(),
    });
  } catch {
    // 窗口还没建好：等 createWindow 后的首次 invoke 兜取
  }
}

function bundledRuntimeRoot(): string {
  const candidates = [
    path.join(appRoot(), 'bundled-runtime'),      // 打包后：resources/bundled-runtime
    path.join(appRoot(), 'resources', 'runtime'),
    path.join(__dirname, '..', 'resources', 'runtime'),  // 开发态：项目根/resources/runtime
  ];
  return candidates.find((p) => fs.existsSync(p)) || candidates[0];
}

/** 引导脚本自己要用的解释器：随包 python 优先（此时 venv 可能还不存在） */
function bootstrapPythonCmd(): string {
  if (process.env.DRAGON_PYTHON) return process.env.DRAGON_PYTHON;
  const exe = process.platform === 'win32' ? 'python.exe' : 'bin/python';
  const bundled = path.join(bundledRuntimeRoot(), 'python', exe);
  if (fs.existsSync(bundled)) return bundled;
  return process.platform === 'win32' ? 'python' : 'python3';
}

/** sidecar 解释器：必须用引导生成的 venv（随包 python 里没有 fastapi/agentscope） */
function sidecarPythonCmd(): string {
  if (sidecarPython && fs.existsSync(sidecarPython)) return sidecarPython;
  if (process.env.DRAGON_PYTHON) return process.env.DRAGON_PYTHON;
  const venv = path.join(TARGET_USER_DATA, 'runtime', 'python-venv',
    process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
  if (fs.existsSync(venv)) return venv;
  return bootstrapPythonCmd();
}

function runtimeEnv(): NodeJS.ProcessEnv {
  const nodeExe = process.platform === 'win32' ? 'node.exe' : 'bin/node';
  const nodeBins = [
    path.join(TARGET_USER_DATA, 'runtime', 'node'),
    path.join(bundledRuntimeRoot(), 'node'),
  ].filter((p) => fs.existsSync(path.join(p, nodeExe)));
  const sep = process.platform === 'win32' ? ';' : ':';
  return {
    ...process.env,
    DRAGON_USER_DATA: TARGET_USER_DATA,
    DRAGON_BUNDLED_RUNTIME: bundledRuntimeRoot(),
    DRAGON_HARNESS_HOST: '127.0.0.1',
    DRAGON_HARNESS_PORT: String(runtimePort),
    PYTHONUTF8: '1',
    PATH: [...nodeBins, process.env.PATH || ''].join(sep),
  };
}

/** 打包后 runtime 主程序的落点（extraResources 把它放到 resources/runtime） */
function runtimeDir(): string {
  const candidates = [
    path.join(appRoot(), 'runtime'),              // 打包后：<安装目录>/resources/runtime
    path.join(__dirname, '..', 'runtime'),        // 开发态：项目根/runtime
  ];
  return candidates.find((p) => fs.existsSync(path.join(p, 'main.py'))) || candidates[0];
}

function httpGetJson(url: string, timeoutMs = 800): Promise<any> {
  return new Promise((resolve, reject) => {
    const req = http.get(url, (res) => {
      let data = '';
      res.on('data', (c) => (data += c));
      res.on('end', () => {
        try {
          resolve(JSON.parse(data));
        } catch (e) {
          reject(e);
        }
      });
    });
    req.setTimeout(timeoutMs, () => {
      req.destroy();
      reject(new Error('timeout'));
    });
    req.on('error', reject);
  });
}

function httpPostJson(url: string, timeoutMs = 1200, body: unknown = {}): Promise<any> {
  return new Promise((resolve, reject) => {
    const payload = Buffer.from(JSON.stringify(body ?? {}), 'utf8');
    const req = http.request(url, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Content-Length': String(payload.length),
      },
    }, (res) => {
      let data = '';
      res.on('data', (c) => (data += c));
      res.on('end', () => {
        try {
          resolve(JSON.parse(data));
        } catch (e) {
          reject(e);
        }
      });
    });
    req.setTimeout(timeoutMs, () => {
      req.destroy();
      reject(new Error('timeout'));
    });
    req.on('error', reject);
    req.end(payload);
  });
}

async function waitForHealth(port: number, maxMs = 60000): Promise<boolean> {
  const start = Date.now();
  while (Date.now() - start < maxMs) {
    try {
      const resp = await httpGetJson(`http://127.0.0.1:${port}/health`);
      if (resp?.data?.status === 'ok') {
        runtimeInfo = resp.data;
        return true;
      }
    } catch {
      // still booting
    }
    await delay(300);
  }
  return false;
}

function isPortInUse(port: number): Promise<boolean> {
  return new Promise((resolve) => {
    const srv = http.createServer();
    srv.once('error', () => resolve(true));
    srv.listen(port, '127.0.0.1', () => srv.close(() => resolve(false)));
  });
}

/** 跑 bootstrap.py 的某一个阶段：把 DRAGON_BOOTSTRAP= 那行 JSON 的诊断带回来（失败不抛，只降级） */
function runBootstrap(dir: string, stage: string): Promise<Record<string, unknown>> {
  const script = path.join(dir, 'bootstrap.py');
  if (!fs.existsSync(script)) return Promise.resolve({ skipped: true });
  return new Promise((resolve) => {
    let out = '';
    let settled = false;
    const done = (val: Record<string, unknown>) => {
      if (settled) return;
      settled = true;
      clearTimeout(killer);
      resolve(val);
    };
    // core 阶段只建 venv 装 sidecar 依赖；workspace 阶段装工作台大包装不上也只是降级
    const killer = setTimeout(() => done({ timeout: true }),
      stage === 'workspace' ? 40 * 60 * 1000 : 20 * 60 * 1000);
    const p = spawn(bootstrapPythonCmd(), [script], {
      env: { ...runtimeEnv(), DRAGON_BOOTSTRAP_STAGE: stage },
      windowsHide: true,
    });
    p.stdout?.on('data', (d) => (out += d.toString()));
    p.stderr?.on('data', (d) => (out += d.toString()));
    p.on('error', (e) => done({ error: String(e) }));
    p.on('close', (code) => {
      const line = out.split(/\r?\n/).find((l) => l.startsWith('DRAGON_BOOTSTRAP='));
      if (!line) return done({ exitCode: code, tail: out.slice(-400) });
      try {
        done(JSON.parse(line.slice('DRAGON_BOOTSTRAP='.length)));
      } catch {
        done({ exitCode: code, raw: line.slice(0, 400) });
      }
    });
  });
}

async function startRuntime(): Promise<void> {
  // 「重试」可能点多次：先收掉上一轮的 sidecar，避免端口打架
  if (sidecar) {
    const old = sidecar;
    sidecar = null;   // 先解引用，让旧进程的 exit 回调不再误报 failed
    try { old.kill(); } catch { /* 已经退了 */ }
    await delay(600);
  }
  runtimeState = 'booting';
  pushStage('probe', '正在检查本地 harness 服务…');
  if (await isPortInUse(DEFAULT_PORT)) {
    const ok = await waitForHealth(DEFAULT_PORT, 3000);
    if (ok) {
      runtimePort = DEFAULT_PORT;
      runtimeState = 'ready';
      pushStage('ready', '本地运行时已就绪', `端口 ${runtimePort}`);
      return;
    }
  }
  const dir = runtimeDir();
  if (!fs.existsSync(path.join(dir, 'main.py'))) {
    runtimeState = 'failed';
    pushStage('failed', '未找到本地 harness 运行时代码', dir);
    return;
  }

  // 只先装 sidecar 自己要用的核心依赖，界面能用之后再去装工作台那批大包
  pushStage('bootstrap', '正在准备本地 Python 运行环境…', '仅第一次安装时需要等一会儿');
  const boot = await runBootstrap(dir, 'core');
  const py = (boot as any)?.core?.python?.path || (boot as any)?.python?.path || '';
  if (typeof py === 'string' && py && fs.existsSync(py)) sidecarPython = py;
  pushStage('serve', '正在启动本地 harness 服务…', JSON.stringify(boot).slice(0, 160));

  const proc = spawn(sidecarPythonCmd(), [path.join(dir, 'main.py')], {
    env: runtimeEnv(),
    cwd: dir,
    windowsHide: true,
  });
  sidecar = proc;
  // harness 每一行日志都会回灌到主进程 stdout，这里是 EPIPE 最高频的触发点
  const pipeHarness = (chunk: unknown, isError: boolean) => {
    const text = String(chunk);
    appendMainLog(`[harness${isError ? ':err' : ''}] ${text.trimEnd()}`);
    safeWrite(isError ? process.stderr : process.stdout, `[harness] ${text}`);
  };
  proc.stdout?.on('data', (d) => pipeHarness(d, false));
  proc.stderr?.on('data', (d) => pipeHarness(d, true));
  proc.on('error', (e) => {
    // 解释器缺失等启动失败：降级成失败态，别让它变成主进程未捕获异常
    if (sidecar !== proc) return;
    sidecar = null;
    runtimeState = 'failed';
    pushStage('failed', '本地 harness 进程启动失败', String(e?.message || e).slice(0, 160));
  });
  proc.on('exit', (code) => {
    if (sidecar !== proc) return;   // 已被新一轮启动接管，旧退出不是故障
    console.warn(`harness sidecar exited code=${code}`);
    sidecar = null;
    if (runtimeState !== 'ready') {
      runtimeState = 'failed';
      pushStage('failed', `本地 harness 服务退出（code=${code}）`);
    }
  });

  const ok = await waitForHealth(runtimePort, 90000);
  if (ok) {
    runtimeState = 'ready';
    pushStage('ready', '本地运行时已就绪', `端口 ${runtimePort}`);
    // 后台补装工作台依赖，装完再播报一次，不挡对话
    void runBootstrap(dir, 'workspace').then((r) => {
      const ws = (r as any)?.workspacePackages || {};
      pushStage(ws.ok ? 'workspace_ready' : 'workspace_failed',
        ws.ok ? '工作台依赖已就绪' : '工作台依赖未装齐（沙箱内可手动 pip install）',
        String(ws.error || ws.mode || '').slice(0, 160));
    });
  } else {
    runtimeState = 'failed';
    pushStage('failed', '本地 harness 服务未能在规定时间内就绪',
      `可点「重试」，或切到云端模式直接使用 AI 中台`);
  }
}

/** 渲染层入口文件：打包后 dist-renderer 在 app.asar 内，只能相对 __dirname 解析 */
function resolveRendererFile(): string | null {
  const candidates = [
    path.join(__dirname, '..', 'dist-renderer', 'index.html'),
    path.join(appRoot(), 'dist-renderer', 'index.html'),
    path.join(process.resourcesPath || '', 'dist-renderer', 'index.html'),
  ];
  return candidates.find((p) => !!p && fs.existsSync(p)) || null;
}

function loadFailurePage(win: BrowserWindow, missing: string): void {
  const html = `<!doctype html><meta charset="utf-8"><style>body{background:#0f1117;color:#e6e9f0;
font:14px/1.7 "Microsoft YaHei",system-ui,sans-serif;display:flex;align-items:center;
justify-content:center;height:100vh;margin:0}div{max-width:560px;padding:32px}
code{background:#1b1f2a;padding:2px 6px;border-radius:4px}b{color:#ff9f6b}</style>
<div><b>界面资源加载失败</b><p>找不到渲染层入口 <code>${missing.replace(/[<>&]/g, '')}</code>。</p>
<p>请重新安装，或用 <code>npm run build</code> 生成 dist-renderer 后再启动。</p></div>`;
  win.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(html)}`);
}

function devServerAlive(url: string, timeoutMs = 1500): Promise<boolean> {
  return new Promise((resolve) => {
    const req = http.get(url, (res) => {
      res.resume();
      resolve(true);
    });
    req.setTimeout(timeoutMs, () => {
      req.destroy();
      resolve(false);
    });
    req.on('error', () => resolve(false));
  });
}

/**
 * 开发态探测 vite：主进程刚创建窗口时会被首帧初始化阻塞一阵，单次 1.5s 探测
 * 容易假阴性（timer 先过期，之后才收到响应 / ECONNRESET），结果 dev 误加载旧
 * dist-renderer。改成短超时+重试，直到 vite 真正可连（总预算约 6s）。
 */
async function waitDevServer(url: string, tries = 15, gapMs = 400): Promise<boolean> {
  for (let i = 0; i < tries; i += 1) {
    if (await devServerAlive(url, 1000)) return true;
    await delay(gapMs);
  }
  return false;
}

async function loadRenderer(win: BrowserWindow, query?: Record<string, string>): Promise<void> {
  const devUrl = process.env.DRAGON_RENDERER_URL
    || (isDev() ? 'http://127.0.0.1:5173' : '');
  if (devUrl && (await waitDevServer(devUrl))) {
    const qs = query ? `?${new URLSearchParams(query).toString()}` : '';
    console.info(`[boot] loadRenderer: dev server ${devUrl}${qs}`);
    await win.loadURL(`${devUrl}${qs}`);
    return;
  }
  const file = resolveRendererFile();
  if (file) {
    console.warn(`[boot] loadRenderer: dev server ${devUrl || '-'} 不可达，回落 dist-renderer`);
    await win.loadFile(file, query ? { query } : undefined);
    return;
  }
  loadFailurePage(win, 'dist-renderer/index.html');
}

/**
 * 应用图标：优先读真·品牌图（scripts/gen_app_icon.py 生成）。
 * - 打包后：extraResources 把 build/icon.png 拷到 resources/icon.png；
 * - 开发态：项目根 build/icon.png（__dirname/../build）。
 * 拿不到文件（漏跑生成脚本等）才退回运行时画的圆形橙红位图，
 * 保证任何情况下窗口/任务栏都不是那只默认 Electron 原子。
 */
let appIconCache: Electron.NativeImage | null = null;
function appIcon(): Electron.NativeImage {
  if (appIconCache && !appIconCache.isEmpty()) return appIconCache;
  const candidates = [
    path.join(process.resourcesPath || '', 'icon.png'),
    path.join(appRoot(), 'build', 'icon.png'),
    path.join(__dirname, '..', 'build', 'icon.png'),
  ].filter((p) => !!p);
  for (const p of candidates) {
    try {
      if (fs.existsSync(p)) {
        const img = nativeImage.createFromPath(p);
        if (!img.isEmpty()) { appIconCache = img; return img; }
      }
    } catch { /* 换下一个候选 */ }
  }
  appIconCache = makeTrayImage();
  return appIconCache;
}

/**
 * 托盘/兜底图标：不依赖任何 PNG 资源，运行时生成 32x32 圆形橙红位图。
 * nativeImage.createFromBitmap 需要 BGRA、长度 = w*h*4 的 Buffer。
 */
function makeTrayImage(): Electron.NativeImage {
  const size = 32;
  const buf = Buffer.alloc(size * size * 4);
  const cx = (size - 1) / 2;
  const cy = (size - 1) / 2;
  const r = size / 2 - 1;
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const i = (y * size + x) * 4;
      const inside = (x - cx) ** 2 + (y - cy) ** 2 <= r * r;
      if (!inside) continue;
      buf[i] = 0x2b;      // B
      buf[i + 1] = 0x57;  // G
      buf[i + 2] = 0xf2;  // R
      buf[i + 3] = 0xff;  // A
    }
  }
  return nativeImage.createFromBitmap(buf, { width: size, height: size });
}

function ensureTray(): void {
  if (tray || !mainWindow || mainWindow.isDestroyed()) return;
  tray = new Tray(appIcon().resize({ width: 16, height: 16, quality: 'best' }));
  tray.setToolTip('DRAGON-AI Desktop');
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: '显示主窗口', click: () => showMainWindow() },
    { type: 'separator' },
    { label: '退出 DRAGON-AI', click: () => quitApp() },
  ]));
  tray.on('click', () => showMainWindow());
  tray.on('double-click', () => showMainWindow());
}

function showMainWindow(): void {
  if (!mainWindow || mainWindow.isDestroyed()) { createWindow(); return; }
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
  if (tray) { tray.destroy(); tray = null; }
}

function quitApp(): void {
  isQuitting = true;
  if (tray) { tray.destroy(); tray = null; }
  app.quit();
}

function createWindow(): void {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 920,
    minWidth: 1080,
    minHeight: 700,
    show: false,
    frame: false,
    icon: appIcon(),
    backgroundColor: '#0f1117',
    title: 'DRAGON-AI Desktop',
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      webSecurity: true,
      // 交付物预览要内嵌 PDF：Chromium 的 PDF 插件受 plugins 开关控制，
      // 默认关着时 <iframe> 里是一片白，用户以为文件坏了
      plugins: true,
    },
  });
  mainWindow.once('ready-to-show', () => {
    if (mainWindow && !mainWindow.isDestroyed()) mainWindow.show();
  });
  // 兜底：GPU/主题异常时 ready-to-show 可能永远不触发，那就会「有进程但看不见窗口」
  setTimeout(() => {
    if (mainWindow && !mainWindow.isDestroyed() && !mainWindow.isVisible()) {
      mainWindow.show();
    }
  }, 4000);
  mainWindow.webContents.on('did-fail-load', (_e, code, desc, url) => {
    console.error(`[boot] renderer load failed ${code} ${desc} ${url}`);
    if (code === -2 || code === -3 || code === -6) return;  // 用户取消/切页，不折腾
    setTimeout(() => {
      if (mainWindow && !mainWindow.isDestroyed() && !mainWindow.webContents.isLoading()) {
        loadRenderer(mainWindow);
      }
    }, 800);
  });
  mainWindow.webContents.on('render-process-gone', (_e, details) => {
    console.error('[boot] renderer gone:', JSON.stringify(details));
    if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.reload();
  });
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  // 关闭拦截：让标题栏 X 与原生 Alt+F4 走同一套 ask/background/quit 策略
  mainWindow.on('close', (e) => {
    if (isQuitting) return;
    if (closeBehavior === 'background') {
      e.preventDefault();
      mainWindow?.hide();
      ensureTray();
      return;
    }
    if (closeBehavior === 'ask') {
      e.preventDefault();
      try { mainWindow?.webContents.send('window:close-ask'); } catch { /* 渲染层没准备好 */ }
    }
  });
  void loadRenderer(mainWindow);
}

/**
 * 交付文件的两条本机出口（对话页文件卡片与预览抽屉共用）。
 *
 * 路径来自智能体 present_output 登记的字符串，不能无条件交给 shell：越出工作区
 * 就等于把一个「本机任意路径打开口」暴露给模型输出。这里按 userData/workspace 收
 * 边界，越界或文件已被删只回一句人话，让前端提示而不是静默失败。
 */
function resolveWorkspacePath(target: string): string | null {
  if (!target) return null;
  const abs = path.resolve(target);
  const root = path.join(TARGET_USER_DATA, 'workspace');
  const rel = path.relative(root, abs);
  if (!rel || rel.startsWith('..') || path.isAbsolute(rel)) return null;
  return abs;
}

async function openWorkspacePath(
  target: string, reveal: boolean,
): Promise<{ ok: boolean; message?: string }> {
  const abs = resolveWorkspacePath(target);
  if (!abs) return { ok: false, message: '只能在桌面端打开本地工作区内的文件' };
  if (!fs.existsSync(abs)) return { ok: false, message: '文件已不在工作区里，可能被删或移动了' };
  if (reveal) {
    shell.showItemInFolder(abs);
    return { ok: true };
  }
  const err = await shell.openPath(abs);
  // openPath 用空串表示成功，非空是系统给的原因（没有关联程序等）
  return err ? { ok: false, message: `系统打开失败：${err.slice(0, 140)}` } : { ok: true };
}

/** 独立预览窗口：同一份渲染入口带 ?artifactStandalone=1&path=&name= 打开 */
const standaloneWindows = new Set<BrowserWindow>();

function openStandaloneArtifact(payload: { path?: string; name?: string }):
  { ok: boolean; message?: string } {
  const abs = resolveWorkspacePath(String(payload?.path || ''));
  if (!abs) return { ok: false, message: '只能在桌面端打开本地工作区内的文件' };
  if (!fs.existsSync(abs)) return { ok: false, message: '文件已不在工作区里，可能被删或移动了' };
  const name = String(payload?.name || '').trim() || path.basename(abs);
  const win = new BrowserWindow({
    width: 1180,
    height: 820,
    minWidth: 720,
    minHeight: 480,
    show: false,
    icon: appIcon(),
    backgroundColor: '#0f1117',
    title: `${name} - DRAGON-AI 预览`,
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      webSecurity: true,
      plugins: true,
    },
  });
  standaloneWindows.add(win);
  win.on('closed', () => standaloneWindows.delete(win));
  win.once('ready-to-show', () => { if (!win.isDestroyed()) win.show(); });
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  void loadRenderer(win, { artifactStandalone: '1', path: abs, name });
  return { ok: true };
}

/**
 * 内置电脑操控（Computer Use）屏顶提示。
 *
 * sidecar 的 /computer-use/status 在执行 computer_use_* 工具期间为 active；主进程
 * 轮询它，active 时在主屏顶部居中显示一个透明、置顶、不可聚焦、点击穿透的提示窗
 * （绿色大字「DRAGON-AI正在操作，ESC取消」），同时注册全局 ESC 热键，按下即 POST
 * /computer-use/cancel 取消当前操控。提示窗开了内容保护（setContentProtection），
 * 动作后自动观察的截图不会把提示条截进去。文案与 runtime/core/computer_use.py 的
 * OVERLAY_TEXT 一致。
 */
const COMPUTER_USE_WIN_W = 680;
const COMPUTER_USE_WIN_H = 84;
const COMPUTER_USE_POLL_MS = 300;
// 轮询给 sidecar 留的容错：单次超时/抖动不立刻收提示，连续失败这么多拍才认为失联
const COMPUTER_USE_POLL_MAX_FAILS = 2;
let computerUseWin: BrowserWindow | null = null;
let computerUseTimer: NodeJS.Timeout | null = null;
let computerUseEscRegistered = false;
let computerUseActive = false;
let computerUsePolling = false;
let computerUsePollErrors = 0;

function computerUseOverlayHtml(): string {
  return `<!doctype html><html><head><meta charset="utf-8"><style>
html,body{margin:0;height:100%;background:transparent;overflow:hidden;user-select:none;}
#wrap{height:100%;display:flex;align-items:center;justify-content:center;}
#pill{display:flex;align-items:center;gap:14px;padding:10px 34px 10px 24px;border-radius:999px;
background:rgba(7,26,15,.88);border:2px solid rgba(34,197,94,.95);
box-shadow:0 10px 30px rgba(0,0,0,.5),0 0 26px rgba(34,197,94,.38);}
#dot{width:14px;height:14px;border-radius:50%;background:#22c55e;box-shadow:0 0 14px #22c55e;
animation:pulse 1.2s ease-in-out infinite;}
@keyframes pulse{0%,100%{opacity:1;transform:scale(1)}50%{opacity:.4;transform:scale(.76)}}
#text{font:800 28px/1.2 "Microsoft YaHei","PingFang SC",system-ui,sans-serif;color:#22c55e;
letter-spacing:2px;white-space:nowrap;text-shadow:0 0 16px rgba(34,197,94,.6);}
</style></head><body><div id="wrap"><div id="pill"><span id="dot"></span>
<span id="text">DRAGON-AI正在操作，ESC取消</span></div></div></body></html>`;
}

function ensureComputerUseOverlay(): BrowserWindow | null {
  if (computerUseWin && !computerUseWin.isDestroyed()) return computerUseWin;
  const win = new BrowserWindow({
    width: COMPUTER_USE_WIN_W,
    height: COMPUTER_USE_WIN_H,
    show: false,
    frame: false,
    transparent: true,
    backgroundColor: '#00000000',
    alwaysOnTop: true,
    skipTaskbar: true,
    focusable: false,
    resizable: false,
    movable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    hasShadow: false,
    enableLargerThanScreen: true,
    title: 'DRAGON-AI 正在操作',
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  // 点击穿透：提示条不能挡住被操控的窗口
  win.setIgnoreMouseEvents(true, { forward: true });
  try { win.setAlwaysOnTop(true, 'screen-saver'); } catch { /* 平台不支持级别则用默认置顶 */ }
  try { win.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true }); } catch { /* 非 macOS 可能不支持 */ }
  // 内容保护：动作结束后提示条还会保留最短可见时长（ACTION_MIN_SHOW_S），而动作后的
  // 自动观察截图也在同一窗口期——不排除的话模型会把绿字当成界面内容。Win10 2004+ 下
  // Electron 走 WDA_EXCLUDEFROMCAPTURE，截屏里看不到提示条，用户屏幕照常可见。
  try { win.setContentProtection(true); } catch { /* 老系统/平台不支持则忽略 */ }
  win.on('closed', () => {
    if (computerUseWin === win) computerUseWin = null;
  });
  void win.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(computerUseOverlayHtml())}`);
  computerUseWin = win;
  positionComputerUseOverlay();
  return win;
}

function positionComputerUseOverlay(): void {
  if (!computerUseWin || computerUseWin.isDestroyed()) return;
  try {
    const disp = screen.getPrimaryDisplay();
    const bounds = disp.workArea;
    const width = Math.min(COMPUTER_USE_WIN_W, Math.max(320, bounds.width - 40));
    computerUseWin.setBounds({
      x: Math.round(bounds.x + (bounds.width - width) / 2),
      y: bounds.y + 8,
      width,
      height: COMPUTER_USE_WIN_H,
    });
  } catch (e) {
    console.warn('[computer-use] 定位提示窗失败：', fmtLog(e));
  }
}

function showComputerUseOverlay(): void {
  const win = ensureComputerUseOverlay();
  if (!win || win.isDestroyed()) return;
  positionComputerUseOverlay();
  try { win.setAlwaysOnTop(true, 'screen-saver'); } catch { /* 同上 */ }
  if (!win.isVisible()) win.showInactive();
  try { win.moveTop(); } catch { /* 已销毁/不可移动 */ }
}

function hideComputerUseOverlay(): void {
  if (computerUseWin && !computerUseWin.isDestroyed() && computerUseWin.isVisible()) {
    computerUseWin.hide();
  }
}

function registerComputerUseEsc(): void {
  if (computerUseEscRegistered) return;
  try {
    const ok = globalShortcut.register('Escape', () => { void cancelComputerUseFromOverlay(); });
    if (ok) {
      computerUseEscRegistered = true;
    } else {
      console.warn('[computer-use] ESC 全局热键注册失败（可能被其它程序占用）');
    }
  } catch (e) {
    console.warn('[computer-use] ESC 热键注册异常：', fmtLog(e));
  }
}

function unregisterComputerUseEsc(): void {
  if (!computerUseEscRegistered) return;
  try { globalShortcut.unregister('Escape'); } catch { /* 已注销 */ }
  computerUseEscRegistered = false;
}

async function cancelComputerUseFromOverlay(): Promise<void> {
  console.info('[computer-use] 用户按下 ESC，取消电脑操控');
  // 先收掉提示与热键，交互上立刻有反馈；若取消失败，下一拍轮询会把提示重新拉起来
  hideComputerUseOverlay();
  unregisterComputerUseEsc();
  try {
    await httpPostJson(`http://127.0.0.1:${runtimePort}/computer-use/cancel`, 1500, { source: 'esc' });
  } catch (e) {
    console.warn('[computer-use] ESC 取消失败：', fmtLog(e));
  }
}

function setComputerUseActive(active: boolean): void {
  if (active === computerUseActive) return;
  computerUseActive = active;
  if (active) {
    registerComputerUseEsc();
    showComputerUseOverlay();
  } else {
    unregisterComputerUseEsc();
    hideComputerUseOverlay();
  }
}

function pollComputerUseOnce(): void {
  if (computerUsePolling) return;
  if (runtimeState !== 'ready') {
    computerUsePollErrors = 0;
    if (computerUseActive) setComputerUseActive(false);
    return;
  }
  computerUsePolling = true;
  httpGetJson(`http://127.0.0.1:${runtimePort}/computer-use/status`, 600)
    .then((resp) => {
      computerUsePollErrors = 0;
      setComputerUseActive(!!resp?.data?.active);
    })
    .catch(() => {
      // sidecar 偶发慢一拍不立刻收提示（否则提示条会闪烁）；连续失败才收起
      computerUsePollErrors += 1;
      if (computerUseActive && computerUsePollErrors >= COMPUTER_USE_POLL_MAX_FAILS) {
        console.warn('[computer-use] 状态轮询连续失败，收起屏顶提示');
        setComputerUseActive(false);
      }
    })
    .finally(() => { computerUsePolling = false; });
}

function startComputerUseWatch(): void {
  if (computerUseTimer) return;
  computerUseTimer = setInterval(pollComputerUseOnce, COMPUTER_USE_POLL_MS);
  screen.on('display-metrics-changed', () => positionComputerUseOverlay());
  screen.on('display-added', () => positionComputerUseOverlay());
  screen.on('display-removed', () => positionComputerUseOverlay());
}

function stopComputerUseWatch(): void {
  if (computerUseTimer) {
    clearInterval(computerUseTimer);
    computerUseTimer = null;
  }
  computerUseActive = false;
  computerUsePollErrors = 0;
  unregisterComputerUseEsc();
  if (computerUseWin && !computerUseWin.isDestroyed()) {
    computerUseWin.destroy();
  }
  computerUseWin = null;
}

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });

  app.whenReady().then(() => {
    // Windows 任务栏按 AppUserModelID 归组图标：不设的话即使窗口有 icon，
    // 固定/合并按钮仍会退回宿主 Electron 的默认原子。
    if (process.platform === 'win32') app.setAppUserModelId('com.dragonai.desktop');
    migrateLegacyUserData(TARGET_USER_DATA);
    loadWindowSettings();
    ipcMain.handle('runtime:info', () => ({
      port: runtimePort,
      baseUrl: `http://127.0.0.1:${runtimePort}`,
      userData: app.getPath('userData'),
      state: runtimeState,
      ...runtimeInfo,
    }));
    ipcMain.handle('runtime:stage', () => ({ state: runtimeState, ...runtimeStage }));
    ipcMain.handle('runtime:retry', async () => {
      void startRuntime();
      return { state: runtimeState };
    });
    ipcMain.handle('window:minimize', () => mainWindow?.minimize());
    ipcMain.handle('window:maximize', () => {
      if (!mainWindow) return;
      if (mainWindow.isMaximized()) mainWindow.unmaximize();
      else mainWindow.maximize();
    });
    ipcMain.handle('window:close', () => mainWindow?.close());
    ipcMain.handle('window:quit', () => quitApp());
    ipcMain.handle('window:hide', () => {
      mainWindow?.hide();
      ensureTray();
    });
    ipcMain.handle('window:getCloseBehavior', () => closeBehavior);
    ipcMain.handle('window:setCloseBehavior', (_e, value: CloseBehavior) => {
      if (value === 'ask' || value === 'background' || value === 'quit') {
        closeBehavior = value;
        saveWindowSettings();
      }
      return closeBehavior;
    });
    ipcMain.handle('shell:openExternal', (_e, url: string) => {
      if (/^https?:\/\//.test(url)) return shell.openExternal(url);
      return Promise.resolve();
    });
    ipcMain.handle('shell:openPath', (_e, target: string) => openWorkspacePath(target, false));
    ipcMain.handle('shell:revealPath', (_e, target: string) => openWorkspacePath(target, true));
    ipcMain.handle('artifact:openStandalone', (_e, payload: { path?: string; name?: string }) =>
      openStandaloneArtifact(payload || {}));
    ipcMain.handle('shell:saveCopy', async (e, payload: { path?: string; defaultName?: string }) => {
      const abs = resolveWorkspacePath(String(payload?.path || ''));
      if (!abs) return { ok: false, message: '只能另存本地工作区内的文件' };
      if (!fs.existsSync(abs)) return { ok: false, message: '文件已不在工作区里，可能被删或移动了' };
      const suggested = String(payload?.defaultName || '').trim() || path.basename(abs);
      const opts = {
        title: '另存为',
        defaultPath: path.join(app.getPath('downloads'), suggested),
      };
      const owner = BrowserWindow.fromWebContents(e.sender);
      const res = owner
        ? await dialog.showSaveDialog(owner, opts)
        : await dialog.showSaveDialog(opts);
      if (res.canceled || !res.filePath) return { ok: false, canceled: true };
      try {
        if (path.resolve(res.filePath) !== path.resolve(abs)) {
          fs.copyFileSync(abs, res.filePath);
        }
        return { ok: true, path: res.filePath };
      } catch (err: any) {
        return { ok: false, message: `另存失败：${String(err?.message || err).slice(0, 140)}` };
      }
    });
    ipcMain.handle('window:closeSelf', (e) => {
      BrowserWindow.fromWebContents(e.sender)?.close();
    });
    ipcMain.handle('dialog:openFiles', async () => {
      if (!mainWindow) return [];
      const res = await dialog.showOpenDialog(mainWindow, {
        properties: ['openFile', 'multiSelections'],
      });
      return res.canceled ? [] : res.filePaths;
    });
    // 窗口先出来，运行时在后台引导：用户立刻能看到界面而不是黑屏/等待
    createWindow();
    void startRuntime();
    startComputerUseWatch();
  });
}

app.on('before-quit', () => {
  stopComputerUseWatch();
  if (sidecar && !sidecar.killed) sidecar.kill();
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});
