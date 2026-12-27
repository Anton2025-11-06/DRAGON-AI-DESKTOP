// 临时脚本：启动打包后的真实 Electron 应用，用 CDP 抓几张 README 用产品截图（用完即删）
import { spawn, execSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const SRC = path.join(process.env.LOCALAPPDATA, 'DRAGON-AI-DESKTOP-dev');
const TMP = 'D:\\ai大模型\\.cache\\temp\\dragon-readme-shots';
const USER_DATA = path.join(TMP, 'user-data');
const OUT = path.resolve('docs/screenshots');
const EXE = path.resolve('dist/win-unpacked/DRAGON-AI Desktop.exe');
const PORT = 9337;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

fs.rmSync(TMP, { recursive: true, force: true });
fs.mkdirSync(TMP, { recursive: true });
fs.mkdirSync(OUT, { recursive: true });
console.log('[copy] user-data ...');
fs.cpSync(SRC, USER_DATA, { recursive: true });
// 只整理副本库：删掉零碎测试会话、把保留的改成语义清晰的标题、权限切回「每次询问」
execSync(`.\\venv\\Scripts\\python.exe -X utf8 scripts\\_readme_clean_db.py "${path.join(USER_DATA, 'dragon_desktop.db')}"`, { stdio: 'inherit' });

const child = spawn(EXE, [`--remote-debugging-port=${PORT}`], {
  env: { ...process.env, DRAGON_USER_DATA: USER_DATA },
  stdio: 'ignore',
});
console.log('[spawn]', child.pid);

let target = null;
for (let i = 0; i < 120 && !target; i++) {
  await sleep(500);
  try {
    const list = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
    target = list.find((t) => t.type === 'page' && /index\.html/.test(t.url));
  } catch { /* not ready */ }
}
if (!target) { console.error('no page target'); process.exit(1); }
console.log('[cdp]', target.url);

const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
let seq = 0;
const pending = new Map();
ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {
    const { resolve, reject } = pending.get(msg.id);
    pending.delete(msg.id);
    msg.error ? reject(new Error(JSON.stringify(msg.error))) : resolve(msg.result);
  }
};
function send(method, params = {}) {
  const id = ++seq;
  ws.send(JSON.stringify({ id, method, params }));
  return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
}
async function evalJs(expression, awaitPromise = true) {
  const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.text + ' ' + JSON.stringify(r.exceptionDetails.exception || {}));
  return r.result?.value;
}

const t0 = Date.now();
for (let i = 0; i < 180; i++) {
  const ready = await evalJs(`(() => !document.querySelector('.boot-gate') && !!document.querySelector('.composer-editor'))()`);
  if (ready) break;
  await sleep(500);
}
console.log('[ready]', ((Date.now() - t0) / 1000).toFixed(1) + 's');
const vp = await evalJs(`({ w: window.innerWidth, h: window.innerHeight, dpr: window.devicePixelRatio })`);
console.log('[viewport]', vp);

async function shot(name, scale = 0.8) {
  await sleep(700);
  const r = await send('Page.captureScreenshot', {
    format: 'png',
    clip: { x: 0, y: 0, width: vp.w, height: vp.h, scale },
    captureBeyondViewport: false,
  });
  const file = path.join(OUT, name);
  fs.writeFileSync(file, Buffer.from(r.data, 'base64'));
  console.log('[shot]', name, (fs.statSync(file).size / 1024).toFixed(0) + 'KB');
}
async function clickText(selector, text) {
  const ok = await evalJs(`(() => {
    const els = [...document.querySelectorAll(${JSON.stringify(selector)})];
    const el = els.find((e) => (e.textContent || '').includes(${JSON.stringify(text)}));
    if (!el) return false;
    el.click();
    return true;
  })()`);
  if (!ok) console.log('[warn] clickText miss:', selector, text);
  return ok;
}
async function clickTitle(title) {
  const ok = await evalJs(`(() => {
    const el = document.querySelector('[title=${JSON.stringify(title)}]');
    if (!el) return false;
    el.click();
    return true;
  })()`);
  if (!ok) console.log('[warn] clickTitle miss:', title);
  return ok;
}

// 1) 新会话空态（对话页）
await clickTitle('新建对话');
await shot('01-home.png');

// 2) 资源面板（添加资源按钮打开统一面板）
await clickTitle('添加资源：智能体 / 技能 / 连接器 / 知识库');
await shot('02-resource-panel.png');
// 关掉面板
await evalJs(`(() => { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); return true; })()`);
await sleep(300);

// 3) 智能体编排
await clickText('.sidebar-nav button', '智能体编排');
await shot('03-agents.png');

// 4) 定时任务
await clickText('.sidebar-nav button', '定时任务');
await shot('04-tasks.png');

// 5) 模型配置
await clickText('.sidebar-nav button', '模型配置');
await shot('05-models.png');

// 6) 技能仓库
await clickText('.sidebar-nav button', '技能仓库');
await shot('06-skills.png');

// 7) 云端知识库
await clickText('.sidebar-nav button', '云端知识库');
await shot('07-knowledge.png');

// 8) 连接器 / MCP
await clickText('.sidebar-nav button', '连接器 / MCP');
await shot('08-connectors.png');

// 9) 设置与账号
await clickText('.sidebar-nav button', '设置与账号');
await shot('09-settings.png');

ws.close();
try { execSync(`taskkill /pid ${child.pid} /T /F`, { stdio: 'ignore' }); } catch { /* ignore */ }
console.log('[done]');
