// 开发态一键起 vite + electron：先等渲染层端口就绪，再带 DRAGON_RENDERER_URL 拉起主进程。
// 直接 npm run dev:renderer 只起网页，看不到 TitleBar/无边框/侧边运行时这些桌面行为。
import { spawn } from 'node:child_process';
import { setTimeout as delay } from 'node:timers/promises';
import http from 'node:http';

const PORT = Number(process.env.DRAGON_RENDERER_PORT || 5173);
const RENDERER_URL = `http://127.0.0.1:${PORT}`;
const isWin = process.platform === 'win32';
const npm = isWin ? 'npm.cmd' : 'npm';

function alive(timeoutMs = 1200) {
  return new Promise((resolve) => {
    const req = http.get(RENDERER_URL, (res) => {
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

const children = [];
let shuttingDown = false;

function shutdown(code = 0) {
  if (shuttingDown) return;
  shuttingDown = true;
  for (const c of children) {
    try {
      // Windows 下 kill 只能杀壳进程，npm -> node 的孙进程要靠 taskkill 树杀
      if (isWin && c.pid) spawn('taskkill', ['/pid', String(c.pid), '/T', '/F']);
      else c.kill('SIGTERM');
    } catch {
      // 已经退了
    }
  }
  setTimeout(() => process.exit(code), 300);
}

process.on('SIGINT', () => shutdown(0));
process.on('SIGTERM', () => shutdown(0));

const vite = spawn(npm, ['run', 'dev:renderer', '--', '--port', String(PORT), '--strictPort'], {
  stdio: 'inherit',
  env: { ...process.env },
  // Node >= 20.12 在 Windows 上直接 spawn .cmd 会抛 EINVAL，必须经 shell
  shell: isWin,
});
children.push(vite);
vite.on('exit', (code) => {
  if (!shuttingDown) {
    console.error(`[dev] vite 退出 code=${code}`);
    shutdown(code ?? 1);
  }
});

console.log(`[dev] 等待渲染层就绪 ${RENDERER_URL} …`);
let ready = false;
for (let i = 0; i < 120; i += 1) {
  if (await alive()) {
    ready = true;
    break;
  }
  await delay(500);
}
if (!ready) {
  console.error('[dev] 渲染层 60s 内没起来，检查 vite 输出');
  shutdown(1);
}

console.log('[dev] 启动 Electron');
const electron = spawn(npm, ['run', 'dev:electron'], {
  stdio: 'inherit',
  shell: isWin,
  env: {
    ...process.env,
    NODE_ENV: 'development',
    DRAGON_RENDERER_URL: RENDERER_URL,
    // 开发态默认用独立的用户目录，避免污染已安装版本的 SQLite / 工作区
    DRAGON_USER_DATA: process.env.DRAGON_USER_DATA
      || (isWin
        ? `${process.env.LOCALAPPDATA || process.env.APPDATA}\\DRAGON-AI-DESKTOP-dev`
        : `${process.env.HOME}/.dragon-ai-desktop-dev`),
  },
});
children.push(electron);
electron.on('exit', (code) => shutdown(code ?? 0));
