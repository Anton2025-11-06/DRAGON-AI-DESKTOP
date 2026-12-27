export type Mode = 'local' | 'cloud';
export type PermissionMode = 'ask' | 'bypass';
export type OrchMode = 'single' | 'team' | 'goal' | 'sop';

export interface ApiEnvelope<T> {
  code: number;
  data: T;
  message?: string;
}

export interface CloudAuth {
  cloudUrl: string;
  token: string;
  user: any;
  /** 登录过但凭证已失效（过期/被踢），token 已清空：登录页据此提示重新登录 */
  tokenExpired?: boolean;
  mode: Mode;
  permissionMode: PermissionMode;
  activeModelId: number | null;
  activeModelIdLocal?: number | null;
  activeModelIdCloud?: number | null;
}

export interface Session {
  id: number;
  title: string;
  status: string;
  mode?: string;
  cloudSessionId?: number | null;
  createTime?: string;
  updateTime?: string;
}

export interface HarnessMessage {
  id: number;
  sessionId: number;
  turnId: string;
  role: 'USER' | 'ASSISTANT';
  content: string;
  thinking?: string | null;
  toolCalls: ToolCallTrace[];
  status: string;
  error?: string | null;
  /** turn.interrupted 的 AskUser 问题文本：重开会话时历史行也要还原答题卡 */
  question?: string | null;
  pendingQuestions?: PendingQuestion[];
  /** false 表示下一轮会先闭合残留挂起再开新轮（goal/sop），不能提示「自动继续」 */
  resumable?: boolean;
  modelName?: string | null;
  modelId?: number | null;
  mounts?: any;
  attachments?: { name: string; path: string }[];
  artifacts?: { name: string; path: string; description?: string }[];
  traceSummary?: Record<string, any>;
  /** 落库的时间线片段：保真保留思考/工具/回复的交错顺序（老数据/云端可能没有） */
  segments?: Segment[];
  createTime?: string;
}

export interface ToolCallTrace {
  tool: string;
  toolCallId?: string;
  arguments?: string;
  purpose?: string;
}

/** present_output 登记的交付文件（turn.artifacts 帧与 ASSISTANT 行同一份口径） */
export interface HarnessArtifact {
  name: string;
  path: string;
  description?: string;
  /** 轮内自动发现的实时产出（还没经过 present_output 正式登记） */
  live?: boolean;
}

/**
 * 交付物格式识别：扩展名清单对齐 WorkBuddy 的 MediaPreviewContext 类型表。
 *
 * 预览不再把 html 归为代码而拒绝渲染：HTML 交付物放进 sandbox iframe（无
 * allow-same-origin）执行，脚本只能跑在隔离的 opaque origin 里，既不碰宿主预加载
 * 桥，也能实时增量刷新（对标 WorkBuddy 的 HTML 实时编辑器）。
 * 未知扩展名返回 other（WorkBuddy 的 isPreviewable=false → 不支持占位）。
 */
export type ArtifactFormat =
  | 'image' | 'video' | 'audio'
  | 'pdf' | 'docx' | 'sheet' | 'pptx'
  | 'markdown' | 'html' | 'code' | 'text'
  | 'drawio' | 'excalidraw' | 'miora'
  | 'other';

export const ARTIFACT_FORMAT_LABEL: Record<ArtifactFormat, string> = {
  image: '图片', video: '视频', audio: '音频',
  pdf: 'PDF 文档', docx: 'Word 文档', sheet: '表格', pptx: '演示文稿',
  markdown: 'Markdown', html: 'HTML 页面', code: '代码', text: '纯文本',
  drawio: 'draw.io 图表', excalidraw: 'Excalidraw 画布', miora: 'Miora 画布',
  other: '文件',
};

function extSet(list: string): Set<string> {
  return new Set(list.split(',').map((s) => s.trim()).filter(Boolean));
}

const IMAGE_EXT = extSet('png,jpg,jpeg,gif,svg,webp,bmp,ico,avif');
const VIDEO_EXT = extSet('mp4,webm,mov,ogv,mkv,avi,wmv,3gp,3g2,flv,f4v,mts,m2ts,mxf,prores,nev,mpg,mpeg,m4v,vob,asf,rm,rmvb');
const AUDIO_EXT = extSet('mp3,wav,aac,ogg,flac,m4a,wma,opus');
const SHEET_EXT = extSet('xlsx,xls,xlt,xltx,xlsm,xltm,et,ett,csv,tsv');
const PRES_EXT = extSet('pptx,ppt,pptm,ppsx,ppsm,pps,potx,potm,pot,dpt,dps');
const DIAGRAM_EXT = extSet('drawio,dio,excalidraw');
const CODE_EXT = extSet(`
js,mjs,cjs,ts,cts,mts,jsx,tsx,vue,svelte,astro,wxml,wxss,xhtml,
css,scss,sass,less,styl,html,htm,
py,pyw,pyi,java,go,php,rb,rs,cs,kt,kts,c,cc,cpp,cxx,h,hh,hpp,hxx,m,
swift,dart,lua,r,scala,groovy,gradle,pl,pm,perl,ex,exs,erl,hrl,hs,
clj,cljs,cljc,fs,fsx,vb,jl,zig,sol,coffee,elm,
json,jsonl,jsonc,json5,yaml,yml,xml,toml,ini,cfg,conf,properties,env,
graphql,gql,proto,prisma,tf,tfvars,hcl,
gitignore,gitattributes,gitmodules,dockerignore,npmignore,eslintignore,
prettierignore,editorconfig,npmrc,nvmrc,browserslistrc,eslintrc,prettierrc,babelrc,
sh,bash,zsh,fish,command,bat,cmd,ps1,dockerfile,makefile,mk,cmake,bazel,bzl,nix,
nginx,diff,patch,tex,rst,sql,log
`);
const SPECIAL_CODE_NAMES = new Set([
  'dockerfile', 'makefile', 'jenkinsfile', 'vagrantfile', 'procfile', 'gemfile', 'rakefile',
]);

/** 取扩展名（小写）；.gitignore / Dockerfile 这类无拓展名配置文件也认 */
export function artifactExt(nameOrPath = ''): string {
  const base = String(nameOrPath).replace(/\\/g, '/').split('/').pop() || '';
  if (!base) return '';
  const lower = base.toLowerCase();
  if (SPECIAL_CODE_NAMES.has(lower)) return lower;
  const dot = base.lastIndexOf('.');
  if (dot < 0) return '';
  if (dot === 0) return lower.slice(1);
  if (dot === base.length - 1) return '';
  return base.slice(dot + 1).toLowerCase();
}

export function artifactFormat(nameOrPath = ''): ArtifactFormat {
  const ext = artifactExt(nameOrPath);
  if (!ext) return 'other';
  if (ext === 'html' || ext === 'htm') return 'html';
  if (IMAGE_EXT.has(ext)) return 'image';
  if (VIDEO_EXT.has(ext)) return 'video';
  if (AUDIO_EXT.has(ext)) return 'audio';
  if (ext === 'pdf') return 'pdf';
  if (ext === 'docx') return 'docx';
  if (ext === 'md' || ext === 'markdown' || ext === 'mdx') return 'markdown';
  if (ext === 'txt') return 'text';
  if (SHEET_EXT.has(ext)) return 'sheet';
  if (PRES_EXT.has(ext)) return ext === 'pptx' ? 'pptx' : 'other';
  if (DIAGRAM_EXT.has(ext)) return ext === 'excalidraw' ? 'excalidraw' : 'drawio';
  if (ext === 'miora') return 'miora';
  if (CODE_EXT.has(ext)) return 'code';
  return 'other';
}

/** Monaco 语言 id（monaco-editor 0.52 内置语言子集；不认识的保留纯文本高亮） */
const MONACO_LANG_BY_EXT: Record<string, string> = {
  py: 'python', pyw: 'python', pyi: 'python',
  js: 'javascript', mjs: 'javascript', cjs: 'javascript', jsx: 'javascript',
  ts: 'typescript', tsx: 'typescript', cts: 'typescript', mts: 'typescript',
  json: 'json', jsonl: 'json', jsonc: 'json', json5: 'json',
  html: 'html', htm: 'html', vue: 'html', svelte: 'html', xhtml: 'html',
  css: 'css', scss: 'scss', sass: 'scss', less: 'less', styl: 'css',
  md: 'markdown', markdown: 'markdown', mdx: 'markdown',
  yaml: 'yaml', yml: 'yaml', toml: 'ini', ini: 'ini', cfg: 'ini', conf: 'ini',
  env: 'ini', properties: 'ini',
  sh: 'shell', bash: 'shell', zsh: 'shell', fish: 'shell',
  bat: 'bat', cmd: 'bat', ps1: 'powershell',
  sql: 'sql', java: 'java', go: 'go', rs: 'rust', c: 'c', h: 'c',
  cc: 'cpp', cpp: 'cpp', cxx: 'cpp', hpp: 'cpp', hh: 'cpp', hxx: 'cpp', m: 'objective-c',
  cs: 'csharp', kt: 'kotlin', kts: 'kotlin', rb: 'ruby', php: 'php',
  swift: 'swift', dart: 'dart', lua: 'lua', r: 'r', scala: 'scala',
  pl: 'perl', pm: 'perl', ex: 'elixir', exs: 'elixir', clj: 'clojure', cljs: 'clojure',
  fs: 'fsharp', fsx: 'fsharp', vb: 'vb', jl: 'julia', sol: 'solidity',
  coffee: 'coffeescript', xml: 'xml', svg: 'xml', graphql: 'graphql', gql: 'graphql',
  proto: 'proto', tf: 'hcl', tfvars: 'hcl', hcl: 'hcl', dockerfile: 'dockerfile',
  tex: 'plaintext', rst: 'restructuredtext', log: 'plaintext', txt: 'plaintext',
};

export function monacoLanguage(nameOrPath = ''): string {
  return MONACO_LANG_BY_EXT[artifactExt(nameOrPath)] || 'plaintext';
}

/** 需要走 /workspace/file 取文本再渲染的格式 */
export function isTextFormat(format: ArtifactFormat): boolean {
  return format === 'markdown' || format === 'html' || format === 'code' || format === 'text';
}

/** @deprecated 兼容旧调用：新代码用 artifactFormat（格式细分到渲染器） */
export type ArtifactKind = 'markdown' | 'code' | 'text' | 'image' | 'pdf' | 'media' | 'other';

export function artifactKind(nameOrPath = ''): ArtifactKind {
  const f = artifactFormat(nameOrPath);
  if (f === 'markdown' || f === 'code' || f === 'html' || f === 'text') return f === 'text' ? 'text' : 'code';
  if (f === 'image') return 'image';
  if (f === 'pdf') return 'pdf';
  if (f === 'video' || f === 'audio') return 'media';
  return 'other';
}

export function isTextArtifact(kind: ArtifactKind): boolean {
  return kind === 'markdown' || kind === 'code' || kind === 'text';
}

/** 交付文件的本机出口：没 preload（浏览器里跑 vite）时判不可用，让 UI 退回复制路径 */
export async function openLocalPath(
  p: string, reveal = false,
): Promise<{ ok: boolean; message?: string }> {
  const bridge = window.dragonDesktop;
  const fn = reveal ? bridge?.revealPath : bridge?.openPath;
  if (!fn) return { ok: false, message: '只有桌面端能直接打开本机文件' };
  try {
    return await fn(p);
  } catch (e: any) {
    return { ok: false, message: String(e?.message || e) };
  }
}

/** AskUser 挂起随 turn.interrupted 下发的待答问题（与云端 api.ts 同源） */
export interface PendingQuestionOption {
  label: string;
  description?: string;
}

export interface PendingQuestion {
  question: string;
  /** 模型给的短标签（agentscope 限 12 字），渲染成题目旁的小徽标 */
  header?: string;
  context?: string;
  options: PendingQuestionOption[];
  multiSelect?: boolean;
}

/** 与云端深度探索页 api.ts 的 HarnessFrame 同源（字段口径一致） */
export interface HarnessFrame {
  type: string;
  turnId: string;
  ts?: number;
  /** text.delta / thinking.delta / turn.completed 的正文 */
  content?: string;
  tool?: string;
  toolCallId?: string;
  /** tool.completed 的调用入参 */
  arguments?: string;
  /** tool.completed 的用途说明（前端当工具行标题） */
  purpose?: string;
  error?: string;
  reason?: string;
  /** HITL 挂起的问题文本（优先于 reason 显示） */
  question?: string;
  pendingQuestions?: PendingQuestion[];
  /** false=答复按新一轮发送（goal/sop 共享 state 不支持跨轮续答） */
  resumable?: boolean;
  artifacts?: any[];
  links?: any[];
  /** turn.nudge 塞给模型的完整提醒文本（含 <system-reminder> 外壳） */
  text?: string;
  nudge?: number;
  maxNudges?: number;
  unfinished?: number;
  // ---------- 执行链路（span 溯源）三类帧 ----------
  spanId?: string;
  agent?: string;
  agentLabel?: string;
  toolLabel?: string;
  iteration?: number;
  modelName?: string;
  inputTokens?: number;
  outputTokens?: number;
  durationMs?: number;
  /** model.completed 带的累计快照（顶部统计条原地更新） */
  usage?: any;
  /** tool.result.completed 的结果状态与摘要 */
  state?: string;
  resultPreview?: string;
  truncated?: boolean;
  sourceCount?: number;
  /** turn.usage 的定稿汇总 */
  summary?: any;
  /** turn.mcp_auth：本轮挂不上、只差认证的 MCP 连接 */
  mcps?: any[];
  // ---------- 桌面端扩展 ----------
  guidance?: boolean;
  id?: string;
  items?: QueueItem[];
  activeTurnId?: string;
  running?: boolean;
  sessionId?: number;
  mode?: Mode;
  message?: string;
  /** AskUser 挂起：队列停在「等人作答」，答复到达后继续出队 */
  waiting?: boolean;
}

/** 时间线片段：assistant 消息按到达顺序拆成思考/工具/文本/提醒/链接（与云端 index.vue 同源） */
export interface Segment {
  id: string;
  kind: 'text' | 'thinking' | 'tool' | 'nudge' | 'link' | 'mcp-auth';
  text?: string;
  active?: boolean;
  tool?: string;
  arguments?: string;
  purpose?: string;
  done?: boolean;
  state?: string;
  resultPreview?: string;
  durationMs?: number;
  links?: any[];
  mcps?: any[];
  nudge?: number;
  maxNudges?: number;
  unfinished?: number;
  autoTried?: boolean;
  autoOk?: boolean;
}

export interface Mounts {
  kbIds: number[];
  mcpIds: number[];
  toolIds: number[];
  skillIds: number[];
}

export interface ComposerChip {
  key: string;
  name: string;
  source: 'agent' | 'kb' | 'mcp' | 'skill' | 'tool' | 'attachment';
  id?: number;
  mode?: OrchMode;
  path?: string;
}

/** 连续发送对话队列中的一条排队消息 */
export interface QueueItem {
  id: string;
  sessionId: number;
  position: number;
  message: string;
  mounts: Mounts;
  attachments: { name: string; path: string }[];
  modelId?: number | null;
  orchMode?: string;
  orchConfigId?: number;
  mode: Mode;
  cloudSessionId?: number | null;
  status: 'QUEUED' | 'RUNNING' | 'GUIDED';
  turnId?: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface QueueSnapshot {
  items: QueueItem[];
  activeTurnId: string | null;
  running: boolean;
  mode: Mode | null;
  /** 等人作答（AskUser 挂起）：此时不出队后续排队消息 */
  waiting?: boolean;
}

let localBase = 'http://127.0.0.1:17890';
let cloudUrl = 'http://8.146.233.56:12345';
let cloudToken = '';
/** 云端登录失效（过期/被踢）时的回调：store 注册，即时刷新登录态并提示重新登录 */
let authLostHandler: (() => void) | null = null;
const CLOUD_AUTH_LOST_RE = /无效的登录凭证|登录已失效|云端登录已过期/;
export const CLOUD_AUTH_LOST_MESSAGE = '云端登录已过期，请到「设置与账号」重新登录云端账号';

export function setAuthLostHandler(fn: (() => void) | null) {
  authLostHandler = fn;
}

export async function initClient() {
  if (window.dragonDesktop) {
    try {
      const info = await window.dragonDesktop.runtimeInfo();
      if (info?.baseUrl) localBase = info.baseUrl;
    } catch {
      // fallback default
    }
  }
}

export function setCloud(cfg: { cloudUrl?: string; token?: string }) {
  if (cfg.cloudUrl) cloudUrl = cfg.cloudUrl.replace(/\/$/, '');
  if (cfg.token !== undefined) cloudToken = cfg.token;
}

export function getBases() {
  return { localBase, cloudUrl, hasToken: !!cloudToken };
}

export async function request<T = any>(
  path: string,
  opts: { method?: string; body?: any; mode?: Mode; formData?: FormData; timeout?: number } = {},
): Promise<T> {
  const isCloud = opts.mode === 'cloud';
  const base = isCloud ? cloudUrl : localBase;
  const prefix = isCloud ? '/api' : '';
  const url = base + prefix + path;
  const headers: Record<string, string> = {};
  if (isCloud && cloudToken) headers.Authorization = `Bearer ${cloudToken}`;
  let body: any = opts.body;
  if (opts.formData) {
    body = opts.formData;
  } else if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(body);
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), opts.timeout || 30000);
  try {
    const resp = await fetch(url, {
      method: opts.method || (body === undefined ? 'GET' : 'POST'),
      headers,
      body,
      signal: controller.signal,
    });
    const text = await resp.text();
    let parsed: any;
    try {
      parsed = JSON.parse(text);
    } catch {
      throw new Error(`服务返回非 JSON：HTTP ${resp.status} ${text.slice(0, 120)}`);
    }
    if (!resp.ok || (parsed && typeof parsed.code === 'number' && parsed.code !== 200)) {
      const rawMsg = String(parsed?.message || `请求失败 HTTP ${resp.status}`);
      if (CLOUD_AUTH_LOST_RE.test(rawMsg)) {
        // 云端直连的 403 只能在这里兜住（本地代理回的已是同一句人话）：
        // 通知状态层立即刷新登录态（清掉过期 token），并换成可照做的提示
        authLostHandler?.();
        throw new Error(isCloud ? CLOUD_AUTH_LOST_MESSAGE : rawMsg);
      }
      throw new Error(rawMsg);
    }
    return (parsed?.data !== undefined ? parsed.data : parsed) as T;
  } catch (e: any) {
    if (e?.name === 'AbortError') throw new Error('请求超时');
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

export function subscribeUrl(turnId: string, mode: Mode): string {
  if (mode === 'cloud') {
    const q = cloudToken ? `?token=${encodeURIComponent(cloudToken)}` : '';
    return `${cloudUrl}/api/harness/chat/${turnId}/subscribe${q}`;
  }
  return `${localBase}/chat/${turnId}/subscribe`;
}

/** 会话级队列 SSE（常驻订阅，本地 sidecar 提供，云端模式同样可用） */
export function queueSubscribeUrl(sessionId: number): string {
  return `${localBase}/queue/subscribe?sessionId=${sessionId}`;
}

/** 交付物文件监视 SSE：文件一边写、预览一边刷新（对齐 WorkBuddy fileWatch:changed） */
export function workspaceWatchUrl(path: string): string {
  return `${localBase}/workspace/watch?path=${encodeURIComponent(path)}`;
}

let workspaceRoot = '';

/** 工作区根目录（init 时预取）：HTML 预览要把绝对路径换算成 /workspace/site 相对路径 */
export async function ensureWorkspaceRoot(): Promise<string> {
  if (workspaceRoot) return workspaceRoot;
  try {
    const info = await request<any>('/workspace/info');
    workspaceRoot = String(info?.workdir || info?.workspace || '');
  } catch { /* ignore */ }
  return workspaceRoot;
}

export function getWorkspaceRoot(): string {
  return workspaceRoot;
}

/** 绝对路径 → 相对工作区路径（统一用正斜杠）；不在工作区内则原样返回 */
export function workspaceRelative(path: string): string {
  const norm = String(path || '').replace(/\\/g, '/');
  const root = workspaceRoot.replace(/\\/g, '/').replace(/\/+$/, '');
  if (root && norm.toLowerCase().startsWith(`${root.toLowerCase()}/`)) {
    return norm.slice(root.length + 1);
  }
  return norm.replace(/^\/+/, '');
}

/** HTML 预览的 <base href>：指向所在目录的 /workspace/site 托管地址 */
export function workspaceSiteBase(path: string): string {
  const rel = workspaceRelative(path);
  const dir = rel.replace(/[^/]*$/, '');
  const encoded = dir.split('/').filter(Boolean).map(encodeURIComponent).join('/');
  return `${localBase}/workspace/site/${encoded ? `${encoded}/` : ''}`;
}

/** 工作区文件在 sidecar /workspace/site 下的原始地址（相对路径按段编码；绝对路径会先换算成相对路径） */
export function workspaceSiteFileUrl(path: string): string {
  const rel = workspaceRelative(path);
  const encoded = rel.split('/').filter(Boolean).map(encodeURIComponent).join('/');
  return `${localBase}/workspace/site/${encoded}`;
}

export const api = {
  // local runtime
  health: () => request<any>('/health'),
  authState: () => request<CloudAuth>('/auth/state'),
  setCloudUrl: (cloudUrl: string) => request('/auth/cloud-url', { method: 'POST', body: { cloudUrl } }),
  login: (username: string, password: string) =>
    request<any>('/auth/login', { method: 'POST', body: { username, password } }),
  logout: () => request('/auth/logout', { method: 'POST' }),
  updateSettings: (body: any) => request('/settings', { method: 'PUT', body }),

  // sessions & chat
  sessionPage: (mode: Mode = 'local') =>
    mode === 'cloud'
      ? request<any>('/harness/session/page', { mode })
      : request<any>('/session/page'),
  sessionCreate: (title: string, mode: Mode = 'local') =>
    mode === 'cloud'
      ? request<any>('/harness/session', { mode, body: { title } })
      : request<any>('/session', { body: { title, mode } }),
  sessionDelete: (id: number, mode: Mode = 'local') =>
    mode === 'cloud'
      ? request(`/harness/session/${id}`, { mode, method: 'DELETE' })
      : request(`/session/${id}`, { method: 'DELETE' }),
  /** 会话重命名（首轮消息自动摘要标题）：本地 PATCH /session，云端 PATCH /harness/session */
  sessionUpdate: (id: number, body: { title?: string; status?: string }, mode: Mode = 'local') =>
    mode === 'cloud'
      ? request(`/harness/session/${id}`, { mode, method: 'PATCH', body })
      : request(`/session/${id}`, { method: 'PATCH', body }),
  sessionMessages: (id: number, mode: Mode = 'local') =>
    mode === 'cloud'
      ? request<HarnessMessage[]>(`/harness/session/${id}/messages`, { mode })
      : request<HarnessMessage[]>(`/session/${id}/messages`),
  chat: (body: any, mode: Mode = 'local') =>
    mode === 'cloud'
      ? request<{ turnId: string }>('/harness/chat', { mode, body })
      : request<{ turnId: string }>('/chat', { body }),
  interrupt: (turnId: string, mode: Mode = 'local') =>
    mode === 'cloud'
      ? request(`/harness/chat/${turnId}/interrupt`, { mode, method: 'POST' })
      : request(`/chat/${turnId}/interrupt`, { method: 'POST' }),
  trace: (turnId: string, mode: Mode = 'local') =>
    mode === 'cloud'
      ? request(`/harness/chat/${turnId}/trace`, { mode })
      : request(`/chat/${turnId}/trace`),
  approvals: () => request<{ items: any[] }>('/approvals'),
  decideApproval: (id: string, allow: boolean) =>
    request(`/approvals/${id}/decide`, { method: 'POST', body: { allow } }),

  // 连续发送对话队列
  queueState: (sessionId: number) =>
    request<QueueSnapshot>(`/queue?sessionId=${sessionId}`),
  queueEnqueue: (body: any) =>
    request<{ queueId: string; turnId: string | null; status: string }>('/queue',
      { method: 'POST', body }),
  queueReorder: (sessionId: number, ids: string[]) =>
    request<QueueSnapshot>('/queue/reorder',
      { method: 'POST', body: { sessionId, ids } }),
  queueEdit: (sessionId: number, id: string, message: string) =>
    request(`/queue/${id}?sessionId=${sessionId}`, { method: 'PUT', body: { message } }),
  queueRemove: (sessionId: number, id: string) =>
    request(`/queue/${id}?sessionId=${sessionId}`, { method: 'DELETE' }),
  queueClear: (sessionId: number) =>
    request(`/queue/clear?sessionId=${sessionId}`, { method: 'POST' }),
  queueGuide: (sessionId: number, id: string) =>
    request<{ ok: boolean; turnId: string }>(`/queue/${id}/guide?sessionId=${sessionId}`,
      { method: 'POST' }),
  queueComplete: (sessionId: number, turnId: string, status = 'COMPLETED',
    waiting = false) =>
    request('/queue/complete', { method: 'POST', body: { sessionId, turnId, status, waiting } }),

  // options
  options: (kind: string, mode: Mode = 'local') =>
    mode === 'cloud'
      ? request<{ items: any[] }>(`/harness/options/${kind}`, { mode })
      : request<{ items: any[] }>(`/options/${kind}`),
  models: (mode: Mode = 'local') =>
    mode === 'cloud'
      ? request<{ items: any[] }>('/harness/models', { mode })
      : request<{ items: any[] }>('/models'),
  orchAgentsCloudOptions: () => request<{ items: any[] }>('/harness/orch-agents', { mode: 'cloud' }),

  // 语音输入：状态 / 转写 / 按需装本地引擎 / 下本地模型
  asrStatus: () => request<any>('/asr/status'),
  asrModels: () => request<{ items: any[]; asrModelId: number | null }>('/asr/models'),
  transcribeAudio: (blob: Blob, name = 'voice.wav', modelId?: number | null) => {
    const fd = new FormData();
    fd.append('file', blob, name);
    if (modelId) fd.append('modelId', String(modelId));
    return request<{ text: string; engine?: string; modelName?: string; model?: string;
        ms?: number }>(
      '/asr/transcribe', { method: 'POST', formData: fd, timeout: 180000 });
  },
  installAsrEngine: () => request<{ ok: boolean; mode?: string }>(
    '/asr/engine/install', { method: 'POST', timeout: 60000 }),
  downloadWhisper: (name = 'base') => {
    const fd = new FormData();
    fd.append('name', name);
    // 路由收 Form(name)，与上传附件同一套 multipart 写法（FormData 构造器不吃 Blob）
    return request<{ ok: boolean; mode?: string; model?: string }>(
      '/asr/model/download', { method: 'POST', formData: fd, timeout: 60000 });
  },

  // local models
  saveModel: (body: any) => request('/models', { method: 'POST', body }),
  deleteModel: (id: number) => request(`/models/${id}`, { method: 'DELETE' }),
  testModel: (id: number) => request(`/models/${id}/test`, { method: 'POST' }),

  // skills
  localSkills: () => request<{ items: any[] }>('/skills'),
  createSkill: (body: any) => request('/skills', { method: 'POST', body }),
  deleteSkill: (id: number) => request(`/skills/${id}`, { method: 'DELETE' }),
  /** 读 SKILL.md 原文供编辑 */
  skillContent: (id: number) => request<{ id: number; name: string; code: string;
    description: string; content: string }>(`/skills/${id}/content`),
  /** 编辑保存技能（SKILL.md：同步 frontmatter 与名称/描述） */
  updateSkill: (id: number, body: { name?: string; description?: string; content: string }) =>
    request(`/skills/${id}`, { method: 'PUT', body }),
  /** 技能目录文件清单（不止 SKILL.md：scripts/、references/ 等） */
  skillFiles: (id: number) => request<{ id: number; code: string; name: string;
    items: { rel: string; name: string; size: number; mtime: number }[];
    dirs: { rel: string }[] }>(`/skills/${id}/files`),
  /** 读技能目录下单个文件（二进制/超大只回元信息） */
  skillFile: (id: number, rel: string) => request<{ rel: string; binary: boolean;
    size: number; truncated: boolean; content: string }>(
    `/skills/${id}/file?rel=${encodeURIComponent(rel)}`),
  /** 保存技能目录下单个文件 */
  skillWriteFile: (id: number, rel: string, content: string) =>
    request(`/skills/${id}/file`, { method: 'PUT', body: { rel, content } }),
  /** 在技能目录下新建空文件或子目录 */
  skillCreateFile: (id: number, rel: string, dir = false) =>
    request(`/skills/${id}/file`, { method: 'POST', body: { rel, dir } }),
  /** 删除技能目录下的单个文件/子目录 */
  skillDeleteFile: (id: number, rel: string) =>
    request(`/skills/${id}/file?rel=${encodeURIComponent(rel)}`, { method: 'DELETE' }),
  /** 上传 zip 技能包安装到本地仓库 */
  uploadSkillZip: (file: File) => {
    const fd = new FormData();
    fd.append('file', file);
    return request('/skills/upload-zip', { method: 'POST', formData: fd, timeout: 60000 });
  },
  /** AI 优化技能内容，返回优化稿 */
  optimizeSkill: (content: string) => request<{ content: string; modelName: string }>(
    '/skills/optimize', { method: 'POST', body: { content }, timeout: 120000 }),
  pushSkill: (id: number) => request(`/skills/${id}/sync-cloud`, { method: 'POST' }),
  cloudSkills: (refresh = false) => request<{ items: any[]; syncedAt?: string; refreshed?: boolean }>(
    `/skills/cloud?refresh=${refresh}`),
  pullSkill: (cloudId: number) => request(`/skills/cloud/${cloudId}/download`, { method: 'POST' }),

  // knowledge
  cloudKnowledge: () => request<{ items: any[] }>('/knowledge/cloud'),
  /** 库内文档分页：running=true 表示还有文档在解析，界面该接着轮询 */
  cloudDocs: (kbId: number, current = 1, size = 20, name = '') =>
    request<{ items: any[]; total: number; current: number; size: number; running: boolean }>(
      `/knowledge/docs?kbId=${kbId}&current=${current}&size=${size}`
      + `&name=${encodeURIComponent(name)}`),
  uploadKnowledgeFile: (kbId: number, file: File) => {
    const fd = new FormData();
    fd.append('kbId', String(kbId));
    fd.append('file', file);
    return request('/knowledge/upload-file', { method: 'POST', formData: fd, timeout: 120000 });
  },
  /** 云端文档预览：把原件/解析后正文落到工作区缓存，回产物预览可直接打开的本地路径 */
  knowledgeDocPreview: (kbId: number, docId: number,
    mode: 'auto' | 'original' | 'content' = 'auto', refresh = false) =>
    request<{ docId: number; path: string; name: string; source: 'original' | 'content';
      size: number; mediaType?: string }>(
      `/knowledge/doc/preview?kbId=${kbId}&docId=${docId}&mode=${mode}&refresh=${refresh}`,
      { timeout: 180000 }),

  // orch agents
  orchAgents: () => request<{ items: any[] }>('/orch-agents'),
  saveOrchAgent: (body: any) => request('/orch-agents', { method: 'POST', body }),
  deleteOrchAgent: (id: number) => request(`/orch-agents/${id}`, { method: 'DELETE' }),
  pushOrchAgent: (id: number) => request(`/orch-agents/${id}/sync-cloud`, { method: 'POST' }),
  pullOrchAgents: (modes?: string[]) =>
    request('/orch-agents/pull-cloud', { method: 'POST', body: { modes }, timeout: 120000 }),

  // connectors
  connectors: () => request<{ items: any[] }>('/connectors'),
  saveConnector: (body: any) => request('/connectors', { method: 'POST', body }),
  deleteConnector: (id: number) => request(`/connectors/${id}`, { method: 'DELETE' }),
  syncCloudConnectors: () => request('/connectors/sync-cloud', { method: 'POST' }),
  // CLI 托管认证：桌面端把本地连接器 id 映射到云端 mcp_id，代理到云端沙箱
  /** 云端 MCP 认证状态快照：cloudId → {authorized, expired, expiresAt} */
  cliStates: () => request<Record<string, { authorized: boolean; expired: boolean;
    expiresAt?: string | null }>>('/connectors/cli-states', { method: 'POST' }),
  cliConnect: (id: number, body: { sessionId?: string; force?: boolean } = {}) =>
    request<any>(`/connectors/${id}/cli-connect`, { method: 'POST', body, timeout: 90000 }),
  cliPoll: (id: number, body: { sessionId?: string } = {}) =>
    request<any>(`/connectors/${id}/cli-poll`, { method: 'POST', body, timeout: 30000 }),
  cliLogout: (id: number, body: { sessionId?: string } = {}) =>
    request<any>(`/connectors/${id}/cli-logout`, { method: 'POST', body, timeout: 30000 }),
  // MCP 连接器：测试连接（表单参数/已保存）、保存并同步到云端、5 种认证代理
  /** 按表单当前参数测一次（未保存也能测；STATIC 可带本次 authValues） */
  testConnector: (body: any) =>
    request<any>('/connectors/test', { method: 'POST', body, timeout: 45000 }),
  /** 按已保存的连接测一次（云端连接先走云端，本地连接本地直连） */
  testSavedConnector: (id: number) =>
    request<any>(`/connectors/${id}/test`, { method: 'POST', timeout: 45000 }),
  /** 已保存连接的工具清单（本身就是一次真握手：初始化 + tools/list，含耗时） */
  connectorTools: (id: number) =>
    request<{ items: any[]; total: number; responseTime?: number }>(
      `/connectors/${id}/tools`, { timeout: 60000 }),
  /** 调用连接器的一个工具（云端连接走云端 call-tool，本地连接本地直连） */
  callConnectorTool: (id: number, toolName: string, args: Record<string, any>) =>
    request<any>(`/connectors/${id}/call-tool`,
      { method: 'POST', body: { toolName, arguments: args }, timeout: 150000 }),
  /** 把本地连接器保存到云端（无 cloudId 走 create，有走 modify） */
  pushConnector: (id: number) =>
    request<{ cloudId: number }>(`/connectors/${id}/push-cloud`, { method: 'POST', timeout: 60000 }),
  /** 按连接声明的认证方式发起现场认证（STATIC 回字段声明 / OAUTH 回授权链接 / DEVICE 回设备码） */
  authConnect: (id: number, body: { redirectUri?: string } = {}) =>
    request<any>(`/connectors/${id}/auth-connect`, { method: 'POST', body, timeout: 60000 }),
  authStatus: (id: number) =>
    request<any>(`/connectors/${id}/auth-status`, { timeout: 30000 }),
  authPoll: (id: number) =>
    request<any>(`/connectors/${id}/auth-poll`, { method: 'POST', timeout: 60000 }),
  /** 保存静态凭证取值（SHARED 写连接配置、USER 写本人凭证） */
  authValues: (id: number, values: Record<string, string>) =>
    request<any>(`/connectors/${id}/auth-values`, { method: 'POST', body: { values } }),
  /** 断开认证（清本人凭证；云端连接走云端 revoke） */
  authLogout: (id: number) =>
    request<any>(`/connectors/${id}/auth-logout`, { method: 'POST', timeout: 30000 }),
  /** 保存前探授权服务器端点（OAuth / 设备码表单用） */
  discoverConnectorAuth: (body: { url?: string; authType?: string; authConfig?: any }) =>
    request<any>('/connectors/auth-discover', { method: 'POST', body, timeout: 40000 }),

  // workspace
  runtimeInfo: () => request<any>('/workspace/info'),
  /** 图片 / PDF / 音视频的原始字节地址：renderer webSecurity 开着，file:// 读不进来。
   * version 传 mtime-size：文件一边写一边换 URL，绕过缓存重新拉流。 */
  workspaceRawUrl: (path: string, version?: string | number) =>
    `${localBase}/workspace/raw?path=${encodeURIComponent(path)}`
    + (version !== undefined && version !== '' ? `&v=${encodeURIComponent(String(version))}` : ''),
  workspaceFiles: (path = '') => request<any>(`/workspace/files?path=${encodeURIComponent(path)}`),
  workspaceFile: (path: string, maxBytes?: number) =>
    request<any>(`/workspace/file?path=${encodeURIComponent(path)}`
      + (maxBytes ? `&maxBytes=${maxBytes}` : ''), maxBytes && maxBytes > 200000 ? { timeout: 60000 } : {}),
  workspaceWrite: (path: string, content: string) =>
    request('/workspace/file', { method: 'POST', body: { path, content } }),
  workspaceDelete: (path: string) =>
    request(`/workspace/file?path=${encodeURIComponent(path)}`, { method: 'DELETE' }),
  workspaceExec: (language: string, code: string) =>
    request('/workspace/exec', { method: 'POST', body: { language, code }, timeout: 90000 }),
  uploadAttachment: (file: File) => {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('folder', 'attachments');
    return request<{ name: string; path: string; size: number }>('/workspace/upload',
      { method: 'POST', formData: fd, timeout: 120000 });
  },

  // scheduled tasks
  tasks: () => request<{ items: any[] }>('/tasks'),
  saveTask: (body: any) => request('/tasks', { method: 'POST', body }),
  deleteTask: (id: number) => request(`/tasks/${id}`, { method: 'DELETE' }),
  toggleTask: (id: number, enabled: boolean) =>
    request(`/tasks/${id}/toggle`, { method: 'POST', body: { enabled } }),
  runTaskNow: (id: number) => request(`/tasks/${id}/run`, { method: 'POST' }),
  stopTask: (id: number) => request(`/tasks/${id}/stop`, { method: 'POST' }),
  taskRuns: (id: number) => request<{ items: any[] }>(`/tasks/${id}/runs`),
};
