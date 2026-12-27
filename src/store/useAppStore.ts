import { create } from 'zustand';
import { api, ensureWorkspaceRoot, initClient, setAuthLostHandler, setCloud,
  type CloudAuth, type ComposerChip,
  type HarnessFrame, type HarnessMessage, type Mode, type Mounts,
  type PermissionMode, type QueueItem, type QueueSnapshot, type Segment, type Session,
  queueSubscribeUrl, subscribeUrl } from '../api/client';
import { addChip, chipToken, chipTokensToNames, hasChipMounter, removeChipToken } from './chipTokens';

export type ViewKey = 'chat' | 'agents' | 'skills' | 'knowledge' | 'models'
  | 'connectors' | 'workspace' | 'tasks' | 'settings';

/** 与云端深度探索 ChatMsg 同源的流式状态：按帧到达顺序维护时间线片段 */
interface StreamState {
  turnId: string | null;
  segments: Segment[];
  /** 正文纯文本（落库用；时间线渲染走 segments） */
  content: string;
  artifacts: any[];
  /** model.completed 的累计快照 / turn.usage 的定稿汇总 */
  usage: any;
  error: string | null;
  question?: string;
  pendingQuestions?: any[];
  resumable?: boolean;
  /** 已下达停止、等 worker 发终态帧：期间增量帧不再写进气泡 */
  stopping?: boolean;
  running: boolean;
}

/** 右侧产物工作台的标签：对齐 WorkBuddy artifacts-workbench 的「打开的文档」 */
export interface ArtifactTab {
  path: string;
  name: string;
  description?: string;
  /** 云端模式的产物：文件在云端沙箱，本机磁盘没有 */
  remote?: boolean;
  /** 轮内自动发现、还在生成中的产物 */
  live?: boolean;
}

/** 标签上限：超出后淘汰最老的非当前标签（WorkBuddy tabLimit evict-oldest 同口径） */
export const ARTIFACT_TAB_LIMIT = 10;

/** 全局确认弹窗（删除/切换模式等不可逆或高影响操作统一走这里，不用原生 confirm） */
export interface ConfirmOptions {
  title: string;
  message?: string;
  confirmLabel?: string;
  danger?: boolean;
  onConfirm: () => void | Promise<void>;
}

/** Toast：纯文本或带一个动作按钮（如「撤销」） */
export interface ToastState {
  text: string;
  actionLabel?: string;
  onAction?: () => void;
}

interface AppState {
  booted: boolean;
  /** 本地 harness 引导进度：未 ready 前由 BootGate 遮挡，别让用户对着黑屏干等 */
  runtime: RuntimeStage;
  view: ViewKey;
  mode: Mode;
  permissionMode: PermissionMode;
  theme: 'dark' | 'light';
  auth: CloudAuth;
  sessions: Session[];
  activeSessionId: number | null;
  messages: HarnessMessage[];
  /** 切换会话时历史消息还在加载：渲染「正在加载会话」占位，不把上一会话残留或空态当结果 */
  messagesLoading: boolean;
  stream: StreamState;
  /** 右侧产物工作台：打开的标签（对齐 WorkBuddy 多标签，上限 10） */
  artifactTabs: ArtifactTab[];
  activeArtifactPath: string | null;
  artifactPanelFullscreen: boolean;
  artifactPanelCollapsed: boolean;
  /** 工作台宽度（px）：0 表示用 CSS 默认宽度，拖拽后记住 */
  artifactPanelWidth: number;
  approvals: any[];
  chips: ComposerChip[];
  /** 按会话暂存的输入草稿：切菜单导致 ChatView 卸载时不丢内容 */
  drafts: Record<number, string>;
  /** 对话框可拖拽高度（px）：跨会话/跨视图记住 */
  composerHeight: number;
  /** 关闭询问弹窗：主进程发 window:close-ask 时置 true */
  closeDialogOpen: boolean;
  activeModelId: number | null;
  /** 本地与云端是两套各自自增的模型 id，切模式时必须各记各的 */
  modelIds: Record<Mode, number | null>;
  toast: ToastState | null;
  confirm: ConfirmOptions | null;
  /** 通知中心：toast 历史收敛，铃铛未读蓝点 */
  notices: { id: number; text: string; ts: number }[];
  noticesReadTs: number;
  // 连续发送对话队列
  queue: QueueItem[];
  activeTurnId: string | null;
  queueRunning: boolean;
  queueMode: Mode | null;
  /** AskUser 挂起：队列等人作答（答完自动接续） */
  queueWaiting: boolean;
  init: () => Promise<void>;
  /** 订阅主进程的运行时阶段；直到 ready 那一刻才真正 init() */
  watchRuntime: () => void;
  retryRuntime: () => Promise<void>;
  setView: (v: ViewKey) => void;
  setMode: (m: Mode) => Promise<void>;
  setPermissionMode: (p: PermissionMode) => Promise<void>;
  setTheme: (t: 'dark' | 'light') => void;
  setActiveModel: (id: number | null) => Promise<void>;
  refreshAuth: () => Promise<void>;
  refreshSessions: () => Promise<void>;
  openSession: (id: number) => Promise<void>;
  newSession: () => Promise<void>;
  deleteSession: (id: number) => Promise<void>;
  setChips: (chips: ComposerChip[]) => void;
  /** 新增资源：写 chips + 由编辑器插到光标处（ChatView 挂载时注册插入函数） */
  addChip: (chip: ComposerChip) => void;
  /** 移除一个资源：文本里的内联标记、当前会话草稿与 chips 一起摘掉 */
  removeChipFromDraft: (key: string, sessionId?: number) => void;
  setDraft: (sessionId: number, text: string) => void;
  setComposerHeight: (h: number) => void;
  setCloseDialogOpen: (v: boolean) => void;
  /** 手动点开产物（卡片/新标签列表）：激活对应标签，关掉过也能重新开 */
  openArtifact: (item: ArtifactTab) => void;
  /** 批量开产物（turn.artifacts 累积帧）：去重/补齐描述/上限淘汰，不抢当前选中 */
  openArtifacts: (items: ArtifactTab[]) => void;
  closeArtifactTab: (path: string) => void;
  closeAllArtifactTabs: () => void;
  setActiveArtifact: (path: string) => void;
  toggleArtifactFullscreen: (v?: boolean) => void;
  setArtifactPanelCollapsed: (v: boolean) => void;
  setArtifactPanelWidth: (w: number) => void;
  sendMessage: (text: string) => Promise<void>;
  stopTurn: () => Promise<void>;
  decideApproval: (id: string, allow: boolean) => Promise<void>;
  pollApprovals: () => Promise<void>;
  notify: (msg: string) => void;
  /** 带动作按钮的 toast（撤销等）：动作点击后自动收起 */
  notifyAction: (msg: string, actionLabel: string, onAction: () => void) => void;
  askConfirm: (o: ConfirmOptions) => void;
  closeConfirm: () => void;
  markNoticesRead: () => void;
  exportSession: () => void;
  // 队列操作
  attachQueue: (sessionId: number) => void;
  detachQueue: () => void;
  queueReorder: (ids: string[]) => Promise<void>;
  queueEdit: (id: string, message: string) => Promise<void>;
  queueRemove: (id: string) => Promise<void>;
  queueClear: () => Promise<void>;
  queueGuide: (id: string) => Promise<void>;
}

const EMPTY_STREAM: StreamState = {
  turnId: null, segments: [], content: '', artifacts: [],
  usage: null, error: null, running: false,
};

// 会话级队列 SSE 与当前轮次订阅的模块级句柄（不进 React state）
let queueES: EventSource | null = null;
let subscribedTurnId: string | null = null;
let pendingTurnId: string | null = null;
/** 当前轮次 SSE 的关闭函数：切会话/切模式时必须关掉，否则每切一次泄漏一条长连接，
 *  浏览器同源 6 条连接很快被占满，所有 fetch 请求排队到 30s 超时 */
let activeStreamClose: (() => void) | null = null;
/** 打开的会话序号：切会话后旧的 sessionMessages 响应晚到，用它丢弃避免串内容 */
let openSeq = 0;

function stopActiveStream(): void {
  const close = activeStreamClose;
  activeStreamClose = null;
  if (close) {
    try { close(); } catch { /* ignore */ }
  }
}

/** watchRuntime 只允许放行一次 init：主进程既会推事件也可能被主动拉取 */
let runtimeBooted = false;

let segSeq = 0;
const nextSegId = () => `seg-${Date.now().toString(36)}-${++segSeq}`;

/** 本轮里用户手动关掉的产物：后续累积帧不再自动把它顶回来（新一轮清空） */
let closedAutoPaths = new Set<string>();
/** 本轮已弹过一次「已在右侧打开预览」的 toast，避免每个产物帧弹一次 */
let autoNotifiedTurn = '';

/** 工具技术名 → 中文动作名（云端 index.vue 同款 TOOL_KIND_LABELS 精简版） */
export const TOOL_KIND_LABELS: Record<string, string> = {
  AskUser: '向你提问', Bash: '执行命令', CompressContext: '压缩上下文',
  Edit: '编辑文件', Glob: '查找文件', Grep: '搜索内容', PowerShell: '执行命令',
  Read: '读取文件', Write: '写入文件', TaskCreate: '新建任务', TaskGet: '查看任务',
  TaskList: '查看任务清单', TaskUpdate: '更新任务', kb_search: '检索知识库',
  present_output: '登记交付文件', present_link: '登记外部链接',
  computer_use_list_windows: '查看窗口列表', computer_use_list_apps: '查看运行应用',
  computer_use_get_window_state: '查看窗口状态与截图', computer_use_screenshot: '截取屏幕',
  computer_use_activate_window: '激活窗口', computer_use_click: '点击鼠标',
  computer_use_move_mouse: '移动鼠标', computer_use_drag: '拖拽鼠标',
  computer_use_scroll: '滚动滚轮', computer_use_type_text: '输入文本',
  computer_use_press_key: '按下按键',
};

export function unwrapReminder(text: string): string {
  return (text || '')
    .replace(/<system-reminder>/gi, '')
    .replace(/<\/system-reminder>/gi, '')
    .trim();
}

/** 云端会话标题带内部自增 id（「1+1等于几 #15」）：展示层统一去掉尾缀 */
export function cleanSessionTitle(title?: string | null): string {
  return String(title || '').replace(/\s*#\d+\s*$/, '').trim();
}

/** 收尾仍在进行的思考段：遍历全部（云端 index.vue 同口径）
 *
 * 只封末段会漏：thinking -> tool -> thinking 交错时，若某次 started 帧丢了，
 * 前面那段思考永远挂着「正在思考…」转圈。
 */
function settleThinking(segs: Segment[]): void {
  // copy-on-write：只换真正变了的那几项的引用，没动的片段保持同一对象，
  // 行组件的 React.memo 才拦得住重渲染
  segs.forEach((s, i) => {
    if (s.kind === 'thinking' && s.active) segs[i] = { ...s, active: false };
  });
}

function appendText(segs: Segment[], delta: string): void {
  if (!delta) return;
  const i = segs.length - 1;
  const last = segs[i];
  if (last && last.kind === 'text') segs[i] = { ...last, text: (last.text || '') + delta };
  else {
    settleThinking(segs);
    segs.push({ kind: 'text', id: nextSegId(), text: delta });
  }
}

function appendThinking(segs: Segment[], delta: string): void {
  if (!delta) return;
  const i = segs.length - 1;
  const last = segs[i];
  // 只看末段是不是 thinking：断流重连回放到已收口的思考段时，条件里再叠 active
  // 会另开一段，同一次思考被拆成两行
  if (last && last.kind === 'thinking') {
    segs[i] = { ...last, text: (last.text || '') + delta, active: true };
  } else {
    settleThinking(segs);
    segs.push({ kind: 'thinking', id: nextSegId(), text: delta, active: true });
  }
}

function startTool(segs: Segment[], tool: string, toolCallId?: string): void {
  // 同一个 toolCallId 只开一行：sidecar 重连回放时 started 可能重复到达，
  // 重复行会让 tool.result.completed 只收口其中一行，另一行永远在转圈
  if (toolCallId && segs.some((s) => s.kind === 'tool' && s.id === toolCallId)) return;
  settleThinking(segs);
  segs.push({ kind: 'tool', id: toolCallId || nextSegId(), tool,
              arguments: '', done: false });
}

/** tool.completed 只补入参，不置 done（等 tool.result.completed 才判执行完成） */
function finishTool(segs: Segment[], tool: string, argsText: string,
                    toolCallId?: string, purpose?: string): void {
  let idx = toolCallId
    ? segs.findIndex((s) => s.kind === 'tool' && s.id === toolCallId)
    : -1;
  if (idx < 0) {
    for (let i = segs.length - 1; i >= 0; i -= 1) {
      const s = segs[i];
      if (s && s.kind === 'tool' && s.tool === tool && !s.done) { idx = i; break; }
    }
  }
  const hit = idx >= 0 ? segs[idx] : undefined;
  if (hit && hit.kind === 'tool') {
    segs[idx] = { ...hit, arguments: argsText, ...(purpose ? { purpose } : {}) };
  } else {
    settleThinking(segs);
    segs.push({ kind: 'tool', id: toolCallId || nextSegId(), tool,
                arguments: argsText, done: false, purpose });
  }
}

/** tool.result.completed 回填状态/摘要/耗时并置 done；命不中直接丢（不造重影行） */
function finishToolResult(segs: Segment[], f: HarnessFrame): void {
  if (!f.toolCallId) return;
  const idx = segs.findIndex((s) => s.kind === 'tool' && s.id === f.toolCallId);
  const hit = idx >= 0 ? segs[idx] : undefined;
  if (!hit || hit.kind !== 'tool') return;
  segs[idx] = { ...hit, durationMs: f.durationMs, state: f.state,
                resultPreview: f.resultPreview || '', done: true };
}

function pushNudge(segs: Segment[], f: HarnessFrame): void {
  segs.push({ kind: 'nudge', id: nextSegId(), text: unwrapReminder(f.text || ''),
              nudge: f.nudge, maxNudges: f.maxNudges, unfinished: f.unfinished });
}

/**
 * 打开外链：electron 侧 setWindowOpenHandler 拿到请求后一律 deny，web 版那套
 * 「window.open 返回 null 就算被拦」在桌面端恒为真，必须走 preload 的 openExternal。
 */
export async function openExternal(url: string): Promise<boolean> {
  if (!/^https?:\/\//i.test(url || '')) return false;
  const bridge = window.dragonDesktop;
  if (bridge?.openExternal) {
    try { await bridge.openExternal(url); return true; } catch { return false; }
  }
  // 浏览器里直接跑 vite（没注入 preload）时退回 window.open
  try { return !!window.open(url, '_blank'); } catch { return false; }
}

/** 复制兜底：clipboard 写不进去（非安全上下文）时退回 execCommand */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand('copy');
      ta.remove();
      return ok;
    } catch { return false; }
  }
}

function pushLinks(segs: Segment[], f: HarnessFrame): void {
  const list = (f.links || []).filter((l) => !!l.url);
  if (!list.length) return;
  const idx = segs.findIndex((s) => s.kind === 'link');
  if (idx >= 0) segs[idx] = { ...segs[idx], links: list };
  else segs.push({ kind: 'link', id: nextSegId(), links: list });
}

/**
 * AskUser 答复轮的用户气泡：提交出去的是 {"answers":[...]} JSON，落库后原样回显
 * 是一串天书。这里把 JSON 还原成「问题：选项 / 补充」，实时与历史两条路径共用同一个
 * 纯函数（云端只在提交那一刻传了 display 文案，重开会话就露馅）。
 */
export function renderUserMessage(text: string): string {
  const raw = text || '';
  if (!raw.trim().startsWith('{')) return raw;
  let parsed: any;
  try { parsed = JSON.parse(raw); } catch { return raw; }
  const answers = Array.isArray(parsed?.answers) ? parsed.answers : null;
  if (!answers?.length) return raw;
  return answers.map((a: any) => {
    const picked = Array.isArray(a?.selected)
      ? a.selected.filter(Boolean).join('、') : '';
    const other = typeof a?.other === 'string' ? a.other.trim() : '';
    const val = [picked, other].filter(Boolean).join(' / ') || '（未作答）';
    return `${String(a?.question || '').trim() || '答复'}：${val}`;
  }).join('\n');
}

/** turn.links 首条尽力自动开进系统浏览器：只试一次，失败留给卡片上的人工入口 */
function maybeAutoOpenFirstLink(
  st: StreamState, set: (partial: any) => void, get: () => AppState,
) {
  const seg = st.segments.find((s) => s.kind === 'link');
  if (!seg || seg.autoTried) return;
  const url = (seg.links || [])[0]?.url;
  if (!url) return;
  const segId = seg.id;
  // 副作用不写在 applyFrame 纯函数里：先标 autoTried，再异步回填 autoOk
  set({ stream: { ...st,
        segments: st.segments.map((s) => (s.id === segId ? { ...s, autoTried: true } : s)) } });
  void openExternal(url).then((ok) => {
    const cur = get().stream;
    if (!cur.segments.some((s) => s.id === segId)) return;
    set({ stream: { ...cur,
          segments: cur.segments.map((s) => (s.id === segId ? { ...s, autoOk: ok } : s)) } });
    if (ok) get().notify('已在本机浏览器打开链接，去那边完成这一步');
  });
}

/**
 * turn.artifacts 首帧：自动把交付物预览开到第一条。
 *
 * 这是云端 home/index.vue「首个 artifacts 到达 → 展开工作区 + openPreview(first)」
 * 在桌面端的等价物，三条闸门一条都不能少：
 * - 只认本轮首帧。后续帧是累积快照，用户此刻可能已经手动切到别的产物，抢他视野
 *   的那一帧不该由模型决定（云端 had 判断同口径）。
 * - 只在看这个会话时弹。队列里后台跑完的轮次不该隔空把抽屉顶出来。
 * - 云端模式打 remote 标记：present_output 登记的是云端沙箱路径，本机没有对应文件，
 *   抽屉里只能给路径，否则会是一句「文件不存在」的假故障。
 */
/**
 * turn.artifacts 累积帧：把本轮交付物全部自动开进右侧工作台。
 *
 * 对齐 WorkBuddy：present_files / 轮内 artifact 事件一到，工作台自动展开对应标签，
 * 用户不用逐个点卡片；三条闸门仍然保留：
 * - 只在看这个会话时自动开。队列里后台跑完的轮次不该隔空把工作台顶出来。
 * - 本轮用户手动关掉的标签不再自动顶回（手动点卡片/新标签仍可重开）。
 * - 云端模式打 remote 标记：present_output 登记的是云端沙箱路径，本机没有对应文件。
 */
function artifactTabOf(a: any, remote: boolean): ArtifactTab {
  const path = String(a?.path || '');
  const name = String(a?.name || '').trim()
    || path.replace(/\\/g, '/').split('/').pop() || '交付文件';
  return {
    path, name,
    description: a?.description ? String(a.description) : undefined,
    remote, live: !!a?.live,
  };
}

function maybeAutoPreviewArtifact(
  prev: StreamState, next: StreamState, sessionId: number, get: () => AppState,
) {
  const list = next.artifacts || [];
  if (!list.length || prev.artifacts === next.artifacts) return;
  if (get().activeSessionId !== sessionId) return;
  const remote = get().mode === 'cloud';
  const items: ArtifactTab[] = [];
  for (const a of list) {
    const path = String(a?.path || '');
    if (!path || closedAutoPaths.has(path)) continue;
    items.push(artifactTabOf(a, remote));
  }
  if (!items.length) return;
  get().openArtifacts(items);
  const turnKey = next.turnId || String(sessionId);
  if (autoNotifiedTurn !== turnKey) {
    autoNotifiedTurn = turnKey;
    get().notify(remote ? '本轮有交付文件，已打开产物卡片' : '本轮有交付文件，已在右侧打开预览');
  }
}

function pushMcpAuth(segs: Segment[], f: HarnessFrame): void {
  const list = (f.mcps || []).filter((m) => Number(m.id) > 0);
  if (!list.length) return;
  const idx = segs.findIndex((s) => s.kind === 'mcp-auth');
  const hit = idx >= 0 ? segs[idx] : undefined;
  if (hit && hit.mcps) {
    const known = new Set(hit.mcps.map((m) => Number(m.id)));
    const added = list.filter((m) => !known.has(Number(m.id)));
    // 没有新增就不动引用：反复收到同一批 mcp_auth 不该让这行重渲染
    if (added.length) segs[idx] = { ...hit, mcps: [...hit.mcps, ...added] };
    return;
  }
  segs.push({ kind: 'mcp-auth', id: nextSegId(), mcps: list });
}

/** frame → 时间线增量渲染（帧口径与云端 index.vue applyFrame 一一对应） */
function applyFrame(prev: StreamState, f: HarnessFrame): StreamState {
  // 只复制数组本身：各 helper 就地换掉被改到的那一项，其余片段引用不变，
  // 行组件的 memo 才能真的拦住重渲染（逐帧全量重建是长回复闪烁感的来源）
  const segments = prev.segments.slice();
  let content = prev.content;
  let usage = prev.usage;
  let artifacts = prev.artifacts;
  let error = prev.error;
  let question = prev.question;
  let pendingQuestions = prev.pendingQuestions;
  let resumable = prev.resumable;
  let running = prev.running;

  const terminal = f.type === 'turn.completed' || f.type === 'turn.failed'
    || f.type === 'turn.interrupted';
  // 已点停止：worker 收尾前可能还在发最后几帧增量，那些帧不再写进气泡——
  // 否则页面判停了还在往下长，看着就像没停住（云端 applyFrame 同口径）
  if (prev.stopping && !terminal) return prev;
  switch (f.type) {
    case 'text.delta':
      appendText(segments, f.content || '');
      content += f.content || '';
      break;
    case 'thinking.delta': appendThinking(segments, f.content || ''); break;
    case 'tool.started': startTool(segments, f.tool || '', f.toolCallId); break;
    case 'tool.completed':
      finishTool(segments, f.tool || '', f.arguments || '', f.toolCallId, f.purpose);
      break;
    case 'tool.result.completed': finishToolResult(segments, f); break;
    case 'model.completed':
      if (f.usage) usage = { ...(usage || {}), ...f.usage };
      break;
    case 'turn.usage': if (f.summary) usage = f.summary; break;
    case 'turn.artifacts': artifacts = f.artifacts || []; break;
    case 'turn.links': pushLinks(segments, f); break;
    case 'turn.mcp_auth': pushMcpAuth(segments, f); break;
    case 'turn.nudge': pushNudge(segments, f); break;
    case 'turn.completed':
      // 终态不用整段 content 覆盖时间线，避免打乱与工具/思考交错的时序
      settleThinking(segments);
      running = false;
      break;
    case 'turn.failed':
      settleThinking(segments);
      running = false;
      error = f.error || '执行失败';
      break;
    case 'turn.interrupted':
      settleThinking(segments);
      running = false;
      error = f.question || f.reason || '本轮已中断';
      question = f.question;
      if (f.pendingQuestions?.length) pendingQuestions = f.pendingQuestions;
      if (f.resumable !== undefined) resumable = f.resumable;
      break;
    default: break;  // turn.started 不渲染
  }
  return { ...prev, segments, content, usage, artifacts,
           error, question, pendingQuestions, resumable, running };
}

/** 历史行的数组字段兜底：runtime 早期把空列表存成 {}，直接 .forEach 会在 render 期抛错 */
export function normalizeMessages(rows: HarnessMessage[]): HarnessMessage[] {
  const arr = <T,>(v: unknown): T[] => (Array.isArray(v) ? v as T[] : []);
  return (rows || []).map((m) => ({
    ...m,
    toolCalls: arr(m.toolCalls),
    artifacts: arr(m.artifacts),
    attachments: arr(m.attachments),
    pendingQuestions: arr(m.pendingQuestions),
    segments: arr(m.segments),
  }));
}

/**
 * 历史行还原时间线：优先回放落库的 segments（保真保留思考/工具/回复的交错顺序，
 * 折叠分组才能按「每次回复前的事件」精确切分）；老数据与云端历史行没有 segments，
 * 回退近似时序（思考 → 各工具 → 正文，与云端 legacyToSegments 同款）。
 */
export function legacyToSegments(m: HarnessMessage): Segment[] {
  // id 全部取确定值：这个函数在 render 期调用，非稳定 id 会让每段的折叠态
  // 在任意一次重渲染后都跳回默认值（点开的入参下一帧就自己合上了）
  if (Array.isArray(m.segments) && m.segments.length) {
    return m.segments.map((s, i) => ({
      ...s,
      id: s.id || `${m.id}-s${i}`,
      ...(s.kind === 'thinking' ? { active: false } : {}),
    }));
  }
  const segs: Segment[] = [];
  if (m.thinking) {
    segs.push({ kind: 'thinking', id: `${m.id}-th`, text: m.thinking, active: false });
  }
  (Array.isArray(m.toolCalls) ? m.toolCalls : []).forEach((c, i) => {
    segs.push({ kind: 'tool', id: (c as any).toolCallId || `${m.id}-t${i}`,
                tool: (c as any).tool || 'tool',
                arguments: (c as any).arguments || '',
                purpose: (c as any).purpose, done: true });
  });
  if (m.content) segs.push({ kind: 'text', id: `${m.id}-tx`, text: m.content });
  return segs;
}

function snapshotOf(f: HarnessFrame): QueueSnapshot {
  return {
    items: f.items || [], activeTurnId: f.activeTurnId || null,
    running: !!f.running, mode: f.mode || null, waiting: !!f.waiting,
  };
}

function startTurn(
  turnId: string, snap: QueueSnapshot,
  set: (partial: any) => void, get: () => AppState,
) {
  const state = get();
  const sid = state.activeSessionId ?? 0;
  const mode: Mode = snap.mode === 'cloud' ? 'cloud' : 'local';
  const item = snap.items.find((i) => i.turnId === turnId);
  // 历史消息里已经带了这条用户消息（重开会话/队列快照晚到）就不要再补一条，
  // 否则同一条用户消息会出现两次
  const hasUser = state.messages.some((m) => m.role === 'USER' && m.turnId === turnId);
  const optimistic: HarnessMessage | null = hasUser ? null : {
    id: -Date.now(), sessionId: sid, turnId, role: 'USER',
    content: item?.message || '', toolCalls: [], status: 'COMPLETED',
    attachments: item?.attachments || [],
  };
  // 新一轮开始：上一轮手动关闭的产物允许重新自动打开
  closedAutoPaths = new Set();
  set({ messages: optimistic ? [...state.messages, optimistic] : state.messages,
        stream: { ...EMPTY_STREAM, turnId, running: true } });
  streamTurn(turnId, mode, sid, item?.message || '',
    { modelId: item?.modelId }, set, get,
    item?.mounts || { kbIds: [], mcpIds: [], toolIds: [], skillIds: [] },
    item?.attachments || []);
}

/** 应用会话级队列快照；旧轮次还在流式时把新轮次挂起，等 finish 再启动。 */
function applyQueueSnapshot(
  snap: QueueSnapshot, set: (partial: any) => void, get: () => AppState,
) {
  set({ queue: snap.items, queueRunning: snap.running,
        activeTurnId: snap.activeTurnId, queueMode: snap.mode,
        queueWaiting: !!snap.waiting });
  const tid = snap.activeTurnId;
  if (!tid || tid === subscribedTurnId) return;
  if (get().stream.turnId && get().stream.turnId !== tid) {
    pendingTurnId = tid;
    return;
  }
  subscribedTurnId = tid;
  startTurn(tid, snap, set, get);
}

export const useAppStore = create<AppState>((set, get) => ({
  booted: false,
  runtime: { state: 'booting', step: 'prepare', label: '正在准备本地运行时…', detail: '' },
  view: 'chat',
  mode: 'local',
  permissionMode: 'bypass',
  theme: (localStorage.getItem('dragon-theme') as 'dark' | 'light') || 'dark',
  auth: { cloudUrl: '', token: '', user: null, mode: 'local', permissionMode: 'bypass', activeModelId: null },
  sessions: [],
  activeSessionId: null,
  messages: [],
  messagesLoading: false,
  stream: EMPTY_STREAM,
  artifactTabs: [],
  activeArtifactPath: null,
  artifactPanelFullscreen: false,
  artifactPanelCollapsed: false,
  artifactPanelWidth: Number(localStorage.getItem('dragon-artifact-w') || 0) || 0,
  approvals: [],
  chips: [],
  drafts: {},
  composerHeight: Number(localStorage.getItem('dragon-composer-h') || 0) || 0,
  closeDialogOpen: false,
  activeModelId: null,
  modelIds: { local: null, cloud: null },
  toast: null,
  confirm: null,
  notices: [],
  noticesReadTs: Number(localStorage.getItem('dragon-notices-read') || 0),
  queue: [],
  activeTurnId: null,
  queueRunning: false,
  queueMode: null,
  queueWaiting: false,

  notify: (msg) => {
    const t: ToastState = { text: msg };
    const notice = { id: Date.now() + Math.random(), text: msg, ts: Date.now() };
    set({ toast: t, notices: [notice, ...get().notices].slice(0, 30) });
    setTimeout(() => {
      if (get().toast === t) set({ toast: null });
    }, 3800);
  },

  notifyAction: (msg, actionLabel, onAction) => {
    const t: ToastState = { text: msg, actionLabel, onAction };
    set({ toast: t });
    setTimeout(() => {
      if (get().toast === t) set({ toast: null });
    }, 6000);
  },

  askConfirm: (o) => set({ confirm: o }),
  closeConfirm: () => set({ confirm: null }),

  markNoticesRead: () => {
    const ts = Date.now();
    localStorage.setItem('dragon-notices-read', String(ts));
    set({ noticesReadTs: ts });
  },

  exportSession: () => {
    const { messages, activeSessionId } = get();
    if (!messages.length) { get().notify('当前会话还没有内容可导出'); return; }
    const lines = messages.map((m) => m.role === 'USER'
      // 内联资源标记导出成 [资源名]，别把 ⟦kb:cloud:12⟧ 这种内部 key 写进文档
      ? `## 我\n\n${chipTokensToNames(renderUserMessage(m.content), get().chips)}\n`
      : `## DRAGON-AI\n\n${m.content || ''}\n`);
    const blob = new Blob([`# 会话导出\n\n${lines.join('\n')}`], { type: 'text/markdown' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `dragon-session-${activeSessionId ?? 0}.md`;
    a.click();
    URL.revokeObjectURL(a.href);
    get().notify('会话已导出为 Markdown');
  },

  watchRuntime: () => {
    const bridge = window.dragonDesktop;
    // 浏览器里直接跑 vite（没注入 preload）时不设卡，否则界面永远进不去
    if (!bridge?.runtimeStage) {
      set({ runtime: { state: 'ready', step: 'ready', label: '' } });
      if (!runtimeBooted) {
        runtimeBooted = true;
        void get().init();
      }
      return;
    }
    const apply = (s: RuntimeStage) => {
      if (!s || !s.state) return;
      set({ runtime: s });
      if (s.state === 'ready' && !runtimeBooted) {
        runtimeBooted = true;
        void get().init();
      }
    };
    bridge.onRuntimeStage?.(apply);
    // 再主动拉一次快照：主进程可能在窗口建好之前就已经 ready，那条事件没人收
    void bridge.runtimeStage().then(apply).catch(() => undefined);
  },

  retryRuntime: async () => {
    const bridge = window.dragonDesktop;
    if (!bridge?.runtimeRetry) return;
    set({ runtime: { state: 'booting', step: 'probe', label: '正在重新准备本地运行时…', detail: '' } });
    try {
      await bridge.runtimeRetry();
    } catch (e: any) {
      get().notify(`重试失败：${e.message}`);
    }
  },

  init: async () => {
    await initClient();
    // 预热工作区根目录：HTML 预览要把绝对路径换算成 /workspace/site 相对路径
    void ensureWorkspaceRoot();
    const theme = get().theme;
    document.body.classList.toggle('light', theme === 'light');
    try {
      const auth = await api.authState();
      setCloud({ cloudUrl: auth.cloudUrl, token: auth.token });
      const mode: Mode = auth.mode || 'local';
      const modelIds: Record<Mode, number | null> = {
        local: auth.activeModelIdLocal ?? null,
        cloud: auth.activeModelIdCloud ?? null,
      };
      // 老版本只有一格 activeModelId：按当时的模式归位，别把云端 id 当成本地的
      if (modelIds[mode] === null && auth.activeModelId) modelIds[mode] = auth.activeModelId;
      set({
        auth, mode, permissionMode: auth.permissionMode || 'bypass',
        modelIds, activeModelId: modelIds[mode], booted: true,
      });
      await get().refreshSessions();
    } catch (e: any) {
      set({ booted: true });
      get().notify(`本地运行时未就绪：${e.message}`);
    }
  },

  setView: (view) => set({ view }),

  setMode: async (mode) => {
    const prev = get().mode;
    openSeq += 1;
    get().detachQueue();
    const modelId = get().modelIds[mode] ?? null;
    set({ mode, activeSessionId: null, messages: [], messagesLoading: false,
          stream: EMPTY_STREAM, chips: [],
          artifactTabs: [], activeArtifactPath: null, artifactPanelFullscreen: false,
          artifactPanelCollapsed: false, activeModelId: modelId });
    closedAutoPaths = new Set(); autoNotifiedTurn = '';
    try {
      await api.updateSettings({ mode, activeModelId: modelId });
    } catch (e: any) {
      set({ mode: prev });
      get().notify(`切换模式失败：${e.message}`);
      return;
    }
    await get().refreshSessions();
    get().notify(mode === 'cloud'
      ? '已切换到云端模式：会话与模型来自 AI 中台'
      : '已切换到本地模式：使用本机智能体与本地模型');
  },

  setPermissionMode: async (permissionMode) => {
    set({ permissionMode });
    await api.updateSettings({ permissionMode });
    get().notify(permissionMode === 'ask' ? '工具权限：每次询问' : '工具权限：全部放开');
  },

  setTheme: (theme) => {
    localStorage.setItem('dragon-theme', theme);
    document.body.classList.toggle('light', theme === 'light');
    set({ theme });
  },

  setActiveModel: async (activeModelId) => {
    const mode = get().mode;
    const modelIds = { ...get().modelIds, [mode]: activeModelId };
    set({ activeModelId, modelIds });
    // 三格一起写：后端按 allowed 覆盖，缺哪格就会把已记住的选择抹掉
    await api.updateSettings({
      activeModelId,
      activeModelIdLocal: modelIds.local,
      activeModelIdCloud: modelIds.cloud,
    });
  },

  refreshAuth: async () => {
    const auth = await api.authState();
    setCloud({ cloudUrl: auth.cloudUrl, token: auth.token });
    set({ auth });
  },

  refreshSessions: async () => {
    try {
      const data = await api.sessionPage(get().mode);
      const sessions = data.records || data.items || [];
      set({ sessions });
      if (get().activeSessionId === null && sessions.length > 0 && get().messages.length === 0) {
        await get().openSession(sessions[0].id);
      }
    } catch (e: any) {
      get().notify(`会话加载失败：${e.message}`);
    }
  },

  openSession: async (id) => {
    const seq = ++openSeq;
    closedAutoPaths = new Set(); autoNotifiedTurn = '';
    // 先关掉上一个会话的轮次流与队列流：旧流再往全局 stream/messages 写就会出现
    // A 会话的内容错位到 B 会话里
    get().detachQueue();
    set({ activeSessionId: id, view: 'chat', messages: [], messagesLoading: true,
          stream: EMPTY_STREAM,
          artifactTabs: [], activeArtifactPath: null, artifactPanelFullscreen: false,
          artifactPanelCollapsed: false });
    get().attachQueue(id);
    try {
      const rows = await api.sessionMessages(id, get().mode);
      // 加载期间用户又切了会话/新建/删除：这份响应已过期，丢弃
      if (seq !== openSeq || get().activeSessionId !== id) return;
      // 运行中的空 ASSISTANT 占位行没有可展示内容，实时气泡会接管，不留在历史里
      const history = normalizeMessages(rows || []).filter((m) => !(
        m.role === 'ASSISTANT' && !m.content
        && !(m.segments && m.segments.length)
        && (m.status === 'RUNNING' || m.status === 'INTERRUPTING')));
      // 加载期间进行中的轮次可能已通过队列快照插入乐观 USER 消息：
      // 历史里已有同 turnId 的行就去重，没有则保留拼在末尾
      const histTurns = new Set(history
        .filter((m) => m.role === 'USER' && m.turnId).map((m) => m.turnId as string));
      const keep = get().messages.filter((m) => m.role === 'USER' && m.id < 0
        && !!m.turnId && !histTurns.has(m.turnId));
      set({ messages: [...history, ...keep], messagesLoading: false });
    } catch (e: any) {
      if (seq !== openSeq || get().activeSessionId !== id) return;
      set({ messagesLoading: false });
      get().notify(`消息加载失败：${e.message}`);
    }
  },

  newSession: async () => {
    const seq = ++openSeq;
    try {
      const s = await api.sessionCreate('新会话', get().mode);
      if (seq !== openSeq) return;
      closedAutoPaths = new Set(); autoNotifiedTurn = '';
      get().detachQueue();
      set({ activeSessionId: s.id, messages: [], messagesLoading: false,
            stream: EMPTY_STREAM, view: 'chat',
            chips: [], artifactTabs: [], activeArtifactPath: null,
            artifactPanelFullscreen: false, artifactPanelCollapsed: false });
      get().attachQueue(s.id);
      await get().refreshSessions();
    } catch (e: any) {
      get().notify(`新建会话失败：${e.message}`);
    }
  },

  deleteSession: async (id) => {
    await api.sessionDelete(id, get().mode);
    if (get().activeSessionId === id) {
      openSeq += 1;
      get().detachQueue();
      set({ activeSessionId: null, messages: [], messagesLoading: false,
            stream: EMPTY_STREAM, artifactTabs: [],
            activeArtifactPath: null, artifactPanelFullscreen: false,
            artifactPanelCollapsed: false });
    }
    await get().refreshSessions();
  },

  setChips: (chips) => set({ chips }),
  /** 新增一个资源：写 chips，并由 ChatView 登记的插入函数把它落到输入文本的光标处 */
  addChip: (chip) => {
    // 编辑器在场（深度探索页）：插到光标处，前后都能继续打字。
    // 不在场（知识库页「对话挂载」、编排页「去对话使用」）：直接把标记写进当前会话
    // 草稿，回到深度探索时 syncEditorText 会渲染成同样的内联标签——看得见、退格删得掉，
    // 不会出现「挂载了但输入框里找不到」的隐形资源。
    if (hasChipMounter()) { addChip(chip); return; }
    const cur = get().chips;
    if (cur.some((c) => c.key === chip.key)) return;
    const sid = get().activeSessionId ?? 0;
    const draft = get().drafts[sid] ?? '';
    const token = chipToken(chip.key);
    // 标在前、话在后：读起来就是「用这个资源，帮我……」
    const next = draft.includes(token) ? draft : `${token}${draft ? ` ${draft}` : ' '}`;
    set({ chips: [...cur, chip], drafts: { ...get().drafts, [sid]: next } });
  },

  // 资源是输入文本里的内联标记，所以删除要同时动两处：草稿里那段 ⟦key⟧、chips 列表。
  // 只清 chips 会在文本里留下裸标记，只删文本则挂载关系还挂着下一轮照样带出去。
  removeChipFromDraft: (key, sessionId) => {
    const sid = sessionId ?? get().activeSessionId ?? 0;
    const cur = get().drafts[sid] ?? '';
    const next = removeChipToken(cur, key);
    if (next !== cur) set({ drafts: { ...get().drafts, [sid]: next } });
    set({ chips: get().chips.filter((c) => c.key !== key) });
  },

  // 草稿写入不触发重渲染风暴：只更新当前会话那格
  setDraft: (sessionId, text) => set({ drafts: { ...get().drafts, [sessionId]: text } }),

  setComposerHeight: (h) => {
    const clamped = Math.max(0, Math.min(520, Math.round(h)));
    localStorage.setItem('dragon-composer-h', String(clamped));
    set({ composerHeight: clamped });
  },

  setCloseDialogOpen: (closeDialogOpen) => set({ closeDialogOpen }),

  openArtifacts: (items) => {
    const incoming = (items || []).filter((i) => i && i.path);
    if (!incoming.length) return;
    const state = get();
    const tabs = state.artifactTabs.slice();
    let active = state.activeArtifactPath;
    let changed = false;
    let added = false;
    for (const raw of incoming) {
      const item: ArtifactTab = {
        path: raw.path,
        name: String(raw.name || '').trim()
          || raw.path.replace(/\\/g, '/').split('/').pop() || '交付文件',
        description: raw.description ? String(raw.description) : undefined,
        remote: !!raw.remote,
        live: !!raw.live,
      };
      const idx = tabs.findIndex((t) => t.path === item.path);
      if (idx >= 0) {
        const prev = tabs[idx];
        const next: ArtifactTab = {
          ...prev, ...item,
          description: item.description || prev.description,
          live: item.live ?? prev.live,
        };
        if (next.name !== prev.name || next.description !== prev.description
          || !!next.remote !== !!prev.remote || !!next.live !== !!prev.live) {
          tabs[idx] = next;
          changed = true;
        }
      } else {
        tabs.push(item);
        changed = true;
        added = true;
        if (!active) active = item.path;
      }
    }
    // 超出上限：淘汰最老的非当前标签（WorkBuddy tabLimit evict-oldest 同口径）
    while (tabs.length > ARTIFACT_TAB_LIMIT) {
      const evict = tabs.findIndex((t) => t.path !== active);
      if (evict < 0) break;
      tabs.splice(evict, 1);
      changed = true;
    }
    if (!changed) return;
    const activeOk = active && tabs.some((t) => t.path === active)
      ? active : (tabs[0]?.path || null);
    set({
      artifactTabs: tabs,
      activeArtifactPath: activeOk,
      // 新产物到达时自动展开工作台（对齐 WorkBuddy 收尾时右栏自动展开）
      artifactPanelCollapsed: added ? false : state.artifactPanelCollapsed,
    });
  },

  openArtifact: (item) => {
    if (!item?.path) return;
    closedAutoPaths.delete(item.path);
    get().openArtifacts([item]);
    set({ activeArtifactPath: item.path, artifactPanelCollapsed: false });
  },

  closeArtifactTab: (path) => {
    const tabs = get().artifactTabs;
    const idx = tabs.findIndex((t) => t.path === path);
    if (idx < 0) return;
    // 用户主动关掉：本轮后续累积帧不再自动顶回来
    closedAutoPaths.add(path);
    const next = tabs.filter((t) => t.path !== path);
    let active = get().activeArtifactPath;
    if (active === path) {
      const neighbor = next[Math.min(idx, next.length - 1)];
      active = neighbor?.path || null;
    }
    set({
      artifactTabs: next,
      activeArtifactPath: active,
      artifactPanelFullscreen: next.length ? get().artifactPanelFullscreen : false,
      artifactPanelCollapsed: next.length ? get().artifactPanelCollapsed : false,
    });
  },

  closeAllArtifactTabs: () => {
    for (const t of get().artifactTabs) closedAutoPaths.add(t.path);
    set({ artifactTabs: [], activeArtifactPath: null,
          artifactPanelFullscreen: false, artifactPanelCollapsed: false });
  },

  setActiveArtifact: (path) => {
    if (get().artifactTabs.some((t) => t.path === path)) {
      set({ activeArtifactPath: path });
    }
  },

  toggleArtifactFullscreen: (v) => {
    const next = v === undefined ? !get().artifactPanelFullscreen : v;
    set({ artifactPanelFullscreen: next });
  },

  setArtifactPanelCollapsed: (v) => set({ artifactPanelCollapsed: v }),

  setArtifactPanelWidth: (w) => {
    const clamped = Math.max(320, Math.min(1400, Math.round(w)));
    localStorage.setItem('dragon-artifact-w', String(clamped));
    set({ artifactPanelWidth: clamped });
  },

  // ---------------- 连续发送对话队列 ----------------

  detachQueue: () => {
    if (queueES) { queueES.close(); queueES = null; }
    stopActiveStream();
    subscribedTurnId = null;
    pendingTurnId = null;
    set({ queue: [], activeTurnId: null, queueRunning: false,
          queueMode: null, queueWaiting: false });
  },

  attachQueue: (sessionId) => {
    get().detachQueue();
    const es = new EventSource(queueSubscribeUrl(sessionId));
    queueES = es;
    es.onmessage = (ev) => {
      // 已切走/已被新连接替换：旧连接迟到的帧不能写进当前会话
      if (queueES !== es || get().activeSessionId !== sessionId) return;
      try {
        const f: HarnessFrame = JSON.parse(ev.data);
        if (f.type === 'queue.changed') {
          applyQueueSnapshot(snapshotOf(f), set, get);
        } else if (f.type === 'queue.guided') {
          get().notify('已把排队消息注入当前会话上下文（system-reminder）');
        } else if (f.type === 'queue.error') {
          get().notify(f.error || '队列执行失败');
        }
      } catch { /* ignore malformed frame */ }
    };
  },

  sendMessage: async (text) => {
    const { mode, activeSessionId, chips, activeModelId } = get();
    if (!text.trim()) return;
    // 本地模式发出去之前先自检：没有可用本地模型时 runtime 只会回一句天书般的
    // 「模型不存在或已停用」，不如直接把用户带到「模型配置」去
    if (mode === 'local' && !activeModelId) {
      const hint = '本地模式还没有可用模型：请在「模型配置」添加并选用，或切到云端模式';
      const stored = await api.models('local').then((r) => r.items || []).catch(() => []);
      const usable = stored.find((m: any) => m.status && m.supportsFunctionCall);
      if (usable) {
        await get().setActiveModel(usable.id);
        get().notify(`已自动选用本地模型「${usable.name}」`);
      } else {
        get().notify(hint);
        set({ view: 'models' });
        return;
      }
    }
    let sid: number = activeSessionId ?? 0;
    if (!sid) {
      const s = await api.sessionCreate(text.slice(0, 24), mode);
      sid = s.id;
      set({ activeSessionId: sid });
      get().attachQueue(sid);
    }
    const mounts: Mounts = { kbIds: [], mcpIds: [], toolIds: [], skillIds: [] };
    const attachments: any[] = [];
    let orchMode: string | undefined;
    let orchConfigId: number | undefined;
    for (const c of chips) {
      if (c.source === 'kb' && c.id) mounts.kbIds.push(c.id);
      if (c.source === 'mcp' && c.id) mounts.mcpIds.push(c.id);
      if (c.source === 'tool' && c.id) mounts.toolIds.push(c.id);
      if (c.source === 'skill' && c.id) mounts.skillIds.push(c.id);
      if (c.source === 'agent' && c.id) {
        orchMode = c.mode || 'single';
        orchConfigId = c.id;
      }
      if (c.source === 'attachment') attachments.push({ name: c.name, path: c.path });
    }
    const body: any = {
      sessionId: sid, message: text, mounts, attachments,
      mode, cloudSessionId: mode === 'cloud' ? sid : null,
    };
    if (activeModelId) body.modelId = activeModelId;
    if (orchMode) body.orchMode = orchMode;
    if (orchConfigId) body.orchConfigId = orchConfigId;
    try {
      await api.queueEnqueue(body);
      // 挂载类资源（智能体/技能/连接器/知识库/工具）是会话级上下文，发送后保留，
      // 后续对话继续复用；附件已随本轮消息带出去，只清这一格，否则下一轮会重复上传同一文件。
      set({ chips: get().chips.filter((c) => c.source !== 'attachment') });
      // 首轮消息自动给会话命名：侧栏一堆「新会话」会让历史列表失去导航价值。
      // AskUser 答复 JSON 不算用户意图，不参与命名。
      const sess = get().sessions.find((s) => s.id === sid);
      if (sess && (!sess.title || sess.title === '新会话')
        && !text.trim().startsWith('{"answers"')) {
        const title = text.replace(/\s+/g, ' ').trim().slice(0, 24);
        if (title) {
          void api.sessionUpdate(sid, { title }, mode)
            .then(() => get().refreshSessions()).catch(() => undefined);
        }
      }
    } catch (e: any) {
      get().notify(`发送失败：${e.message}`);
    }
  },

  queueReorder: async (ids) => {
    const sid = get().activeSessionId;
    if (!sid) return;
    try {
      const snap = await api.queueReorder(sid, ids);
      set({ queue: snap.items });
    } catch (e: any) { get().notify(`排序失败：${e.message}`); }
  },

  queueEdit: async (id, message) => {
    const sid = get().activeSessionId;
    if (!sid || !message.trim()) return;
    try {
      await api.queueEdit(sid, id, message.trim());
    } catch (e: any) { get().notify(`编辑失败：${e.message}`); }
  },

  queueRemove: async (id) => {
    const sid = get().activeSessionId;
    if (!sid) return;
    try {
      await api.queueRemove(sid, id);
    } catch (e: any) { get().notify(`删除失败：${e.message}`); }
  },

  queueClear: async () => {
    const sid = get().activeSessionId;
    if (!sid) return;
    try {
      const snap = await api.queueClear(sid);
      set({ queue: snap.items });
    } catch (e: any) { get().notify(`清空失败：${e.message}`); }
  },

  queueGuide: async (id) => {
    const sid = get().activeSessionId;
    if (!sid) return;
    try {
      const res = await api.queueGuide(sid, id);
      if (res?.ok) get().notify('已引导会话：新增信息将在下一次模型推理进入上下文');
    } catch (e: any) { get().notify(`引导失败：${e.message}`); }
  },

  stopTurn: async () => {
    const turnId = get().stream.turnId;
    if (!turnId) return;
    try {
      await api.interrupt(turnId, get().mode);
    } catch (e: any) {
      // 命令没下达就不判停：否则是拿一个没生效的「已停止」把用户闲住
      get().notify(`停止失败：${e.message}`);
      return;
    }
    // 当场判停但保留气泡：worker 还要取消在跑的调用、把已生成内容落库才发终态帧
    const st = get().stream;
    const segments = st.segments.map((s) => (s.kind === 'thinking' ? { ...s, active: false } : s));
    set({ stream: { ...st, segments, running: false, stopping: true } });
    get().notify('已停止，正在收尾本轮已生成的内容');
  },

  decideApproval: async (id, allow) => {
    try {
      await api.decideApproval(id, allow);
      set({ approvals: get().approvals.filter((a) => a.id !== id) });
    } catch (e: any) {
      get().notify(`审批处理失败：${e.message}`);
    }
  },

  pollApprovals: async () => {
    try {
      const res = await api.approvals();
      set({ approvals: res.items || [] });
    } catch {
      // cloud mode has no local approvals
    }
  },
}));

// 云端登录失效（JWT 过期 / 被踢下线）：后端已清掉陈旧 token，这里立刻刷新登录态
// （界面从「已登录」回到登录表单），并指引去设置页重新登录。4 秒内只提示一次，
// 避免弹出一串并发请求各发一条 toast。
let cloudAuthLostAt = 0;
setAuthLostHandler(() => {
  const now = Date.now();
  if (now - cloudAuthLostAt < 4000) return;
  cloudAuthLostAt = now;
  const st = useAppStore.getState();
  void st.refreshAuth().catch(() => undefined);
  st.notify('云端登录已过期，请到「设置与账号」重新登录云端账号');
});

async function streamTurn(
  turnId: string, mode: Mode, sessionId: number, text: string, body: any,
  set: (partial: any) => void,
  get: () => AppState,
  mounts: Mounts, attachments: any[],
) {
  // 同一时刻只保留一条轮次订阅连接：旧轮次（若还在）先关掉，避免连接泄漏
  stopActiveStream();
  set({ stream: { ...EMPTY_STREAM, turnId, running: true } });
  const url = subscribeUrl(turnId, mode);
  const es = new EventSource(url);
  let finished = false;
  // EventSource 自动重连时本地 sidecar 会回放全量帧：按「帧序号 + 内容签名」精确去重
  const applied: string[] = [];
  let frameIdx = 0;
  let replaying = false;
  es.onopen = () => {
    if (applied.length) replaying = true;
    frameIdx = 0;
  };
  let lastFrameAt = Date.now();
  let idleNotified = false;
  const idleTimer = window.setInterval(() => {
    if (finished) return;
    const quiet = Date.now() - lastFrameAt;
    // 连接已不在 OPEN 且静默了一拍以上：EventSource 的自动重连一直没成功
    // （sidecar 挂了/端口没监听），再等下去气泡只会永远挂着「正在执行」
    // 点过停止后 worker 迟迟没发终态帧（进程暴毙）：按已停收口，别报成断流
    if (quiet > 20000 && get().stream.stopping) {
      finish('INTERRUPTED', '已停止，本轮结果以已生成的内容为准');
      return;
    }
    if (quiet > 45000 && es.readyState !== EventSource.OPEN) {
      finish('INTERRUPTED', '事件连接已断开，本轮结果稍后刷新查看');
      return;
    }
    // 只提醒一次：这个 timer 每 30s 跑一拍，不加 flag 会在超时后反复弹 toast
    if (quiet > 120000 && !idleNotified) {
      idleNotified = true;
      get().notify('事件流长时间无响应，可点停止后重试');
    }
  }, 30000);

  // 切会话/切模式/切新轮次时同步关掉：只收连接和定时器，不落库、不改 messages/stream
  const closeSilently = () => {
    if (finished) return;
    finished = true;
    window.clearInterval(idleTimer);
    es.close();
    if (activeStreamClose === closeSilently) activeStreamClose = null;
  };
  activeStreamClose = closeSilently;

  const finish = async (status: string, error?: string) => {
    if (finished) return;
    finished = true;
    window.clearInterval(idleTimer);
    es.close();
    if (activeStreamClose === closeSilently) activeStreamClose = null;
    const sameSession = get().activeSessionId === sessionId && get().mode === mode;
    if (!sameSession) {
      // 已经切走别的会话/模式：收口结果不能写进当前会话；云端模式仍要上报终态
      // 让队列继续出队（本地模式由 TurnRunner 自动上报）
      if (mode === 'cloud') {
        try { await api.queueComplete(sessionId, turnId, status, false); } catch { /* ignore */ }
      }
      return;
    }
    const st = get().stream;
    // 收口时把最后仍在进行的思考落定：历史行回放不会再收到终态帧替它收尾
    const segments = st.segments.map((s) => (s.kind === 'thinking' && s.active
      ? { ...s, active: false } : s));
    const thinking = segments
      .filter((s) => s.kind === 'thinking')
      .map((s) => s.text || '').join('\n') || null;
    const toolCalls = segments
      .filter((s) => s.kind === 'tool')
      .map((s) => ({ tool: s.tool || 'tool', toolCallId: s.id, arguments: s.arguments || '',
                      purpose: s.purpose || '', state: s.state,
                      durationMs: s.durationMs, resultPreview: s.resultPreview }));
    const msg: HarnessMessage = {
      id: Date.now(), sessionId, turnId, role: 'ASSISTANT',
      content: st.content || '', thinking,
      toolCalls, status, error: error || st.error || null,
      // 答题卡要活到落库这一行：只把 question 塞进 error，重开会话表单就没了
      question: st.question ?? null, pendingQuestions: st.pendingQuestions,
      resumable: st.resumable,
      artifacts: st.artifacts, traceSummary: st.usage || {},
      // 交错时序随消息带走：结束态的「最后一次回复前全部折叠」要靠它切分
      segments,
      modelId: body.modelId, mounts,
    };
    // 同一 turnId 的占位/重复助手行先摘掉再落这条，避免消息重复
    const others = get().messages.filter(
      (m) => !(m.role === 'ASSISTANT' && m.turnId === turnId));
    set({ messages: [...others, msg], stream: EMPTY_STREAM });
    // 轮次收口：还在生成中的标签摘掉实时徽标（文件内容由 /workspace/watch 自己停）
    const openTabs = get().artifactTabs;
    if (openTabs.some((t) => t.live)) {
      set({ artifactTabs: openTabs.map((t) => (t.live ? { ...t, live: false } : t)) });
    }
    // 云端模式轮次终态由前端上报，本地模式由 TurnRunner 自动上报
    if (mode === 'cloud') {
      // AskUser 挂起要带上 waiting：这条消息已消费，但后续排队项得等你答完才出队
      const waiting = !!st.pendingQuestions?.length;
      try { await api.queueComplete(sessionId, turnId, status, waiting); } catch { /* ignore */ }
    }
    try { await get().refreshSessions(); } catch { /* ignore */ }
    // await 期间用户可能又切了会话：不再续跑旧会话的待启动轮次
    if (get().activeSessionId !== sessionId || get().mode !== mode) return;
    subscribedTurnId = null;
    const pending = pendingTurnId;
    pendingTurnId = null;
    if (pending) {
      subscribedTurnId = pending;
      const snap: QueueSnapshot = {
        items: get().queue, activeTurnId: pending,
        running: get().queueRunning, mode: get().queueMode,
      };
      startTurn(pending, snap, set, get);
    }
  };

  es.onmessage = (ev) => {
    if (finished) return;
    let f: HarnessFrame;
    try {
      f = JSON.parse(ev.data);
    } catch {
      return;
    }
    // 已切走会话/已被新流替换：旧流迟到帧不能写进当前会话的 stream
    const cur = get();
    if (cur.activeSessionId !== sessionId || cur.stream.turnId !== turnId) return;
    lastFrameAt = Date.now();
    // 服务端空闲心跳：只用来重置 lastFrameAt、撤销超时提醒，不参与帧去重也不写进气泡
    if (f.type === 'turn.keepalive') {
      idleNotified = false;
      return;
    }
    idleNotified = false;
    const sig = `${frameIdx}|${f.ts ?? ''}|${f.type}|${(f.content || f.text || '').slice(0, 64)}|${f.toolCallId || ''}`;
    frameIdx++;
    if (replaying) {
      if (frameIdx - 1 < applied.length && sig === applied[frameIdx - 1]) return;
      replaying = false;  // 已追上回放，后续都是新帧
    }
    if (!replaying) applied.push(sig);
    if (f.type === 'permission.request') {
      set({ approvals: [...get().approvals, f] });
      return;
    }
    const prev = get().stream;
    const next = applyFrame(prev, f);
    set({ stream: next });
    if (f.type === 'turn.links') maybeAutoOpenFirstLink(next, set, get);
    if (f.type === 'turn.artifacts') maybeAutoPreviewArtifact(prev, next, sessionId, get);
    if (f.type === 'turn.completed') finish('COMPLETED');
    else if (f.type === 'turn.interrupted') finish('INTERRUPTED', f.question || f.reason);
    else if (f.type === 'turn.failed') finish('FAILED', f.error);
  };
  // 断流不立即判失败：EventSource 自带重连，云端/本地都可能短暂断开（网关超时、
  // sidecar 重启）。只有终态帧或用户主动停止才收口，避免误报 FAILED。
  es.onerror = () => {
    lastFrameAt = Date.now();
    // CLOSED 是 EventSource 自己放弃了重连（证书/网络致命错），当场收口；
    // CONNECTING 说明它还在重试，回放侧有帧去重，不用管
    if (es.readyState === EventSource.CLOSED && !finished) {
      finish('INTERRUPTED', '事件连接已断开，本轮结果稍后刷新查看');
    }
  };
}
