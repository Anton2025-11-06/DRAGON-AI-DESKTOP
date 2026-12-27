import React, { useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  Plus, Send, Square, Mic, MicOff, Sparkles, Paperclip, Plug, BookOpen,
  Bot, Blocks, Wrench, ShieldAlert, FileText, ChevronDown, ChevronRight,
  CheckCircle2, XCircle, Activity, X, GripVertical, Pencil, Trash2,
  CornerDownRight, Check, ListOrdered, RotateCcw, AlertTriangle, Link2,
  Loader2, Brain, Settings2, Cloud, ArrowUpRight, CircleCheck, CircleX,
  Copy, MessageCircleQuestion, HardDrive, ShieldCheck,
  Package, ExternalLink, FolderOpen,
  Boxes, GripHorizontal, Cpu, ThumbsUp, ThumbsDown, Volume2, VolumeX,
  Route,
} from 'lucide-react';
import { useAppStore, legacyToSegments, renderUserMessage, copyText,
  openExternal, TOOL_KIND_LABELS, unwrapReminder, type ViewKey }
  from '../store/useAppStore';
import { api, openLocalPath,
  type ComposerChip, type HarnessMessage, type PendingQuestion, type Segment } from '../api/client';
import remarkBreaks from '../api/remarkBreaks';
import ResourceSummon from '../components/ResourceSummon';
import ArtifactWorkbench from '../components/ArtifactWorkbench';
import FileTypeIcon from '../components/artifacts/FileTypeIcon';
import TraceDrawer from '../components/TraceDrawer';
import BrandMark from '../components/BrandMark';
import { VoiceRecorder, fmtElapsed, MAX_VOICE_MS, describeVoiceResult, fmtSec } from '../api/voice';
import {
  dropChipNode, insertChipNode, insertPlainText, normalizeCaret, placeCaretEnd, placePendingCaret,
  readEditorText, removeAdjacentChip, syncEditorText, CHIP_ICONS,
} from './composerEditor';
import {
  chipToken, chipTokensToNames, extractChipKeys, registerChipMounter, removeChipToken,
  splitChipTokens, stripChipTokens, stripTrailingTrigger,
} from '../store/chipTokens';

const SUGGESTIONS = [
  { icon: FileText, title: '分析本地数据', desc: '读取 CSV / Excel 并生成可视化报告',
    prompt: '请分析我稍后拖入的 CSV / Excel 数据文件：先说明数据结构，再给出关键统计与一张可视化图表，结论写成报告放到 output 目录并登记交付。' },
  { icon: Wrench, title: '写脚本并运行', desc: 'Python / Node.js 直接在工作区验证',
    prompt: '请写一个 Python 脚本：统计当前工作区 output 目录下各类文件的数量与大小，实际运行验证后把结果整理成表格给我。' },
  { icon: BookOpen, title: '检索云端知识库', desc: '挂载知识库后回答并给出来源',
    prompt: '请挂载我的云端知识库，检索与「项目交付规范」相关的内容，总结要点并标注来源文档。' },
  { icon: Blocks, title: '用技能整理纪要', desc: '调用本地技能仓库完成周报',
    prompt: '请使用本地技能仓库里的纪要/周报技能，把我接下来粘贴的会议记录整理成一份结构化周报。' },
];

function enhancePrompt(text: string): string {
  const t = text.trim();
  if (!t) return '';
  if (t.includes('【目标】')) return t;
  return `【目标】${t}\n【要求】\n1. 先拆解任务并给出可核对的执行步骤；\n2. 需要写代码或文件时，直接在本地工作区创建并实际运行验证；\n3. 结论先行，给出关键依据、文件路径与可复核结果；\n4. 最终交付物统一放到 output 目录并登记给我。`;
}

const clip = (s: string, n: number) => (s || '').length > n ? (s || '').slice(0, n) + '…' : (s || '');

/** 工具行的标题：purpose 优先，其次中文动作名，最后技术名 */
function toolTitle(s: Segment): string {
  if (s.purpose) return clip(s.purpose, 80);
  return TOOL_KIND_LABELS[s.tool || ''] || s.tool || '工具调用';
}

const toolFailed = (s: Segment) => !!s.state && s.state !== 'success' && s.state !== 'SUCCESS';

/** 系统提醒的摘要行（提醒行与折叠组标题共用） */
function nudgeHint(s: Segment): string {
  return s.unfinished
    ? `任务清单还有 ${s.unfinished} 项未完成，已推回去继续${s.nudge && s.maxNudges ? `（第 ${s.nudge}/${s.maxNudges} 次提醒）` : ''}`
    : clip(unwrapReminder(s.text || '').split('\n')[0], 120);
}

/** 正文 markdown：流式时每帧只改末段文本，memo 住才不会把已渲染的段落重新解析一遍 */
const MdText = React.memo(function MdText({ text }: { text: string }) {
  return <div className="tl-text">
    <ReactMarkdown remarkPlugins={[remarkGfm, remarkBreaks]}>{text}</ReactMarkdown>
  </div>;
});

const ToolSegment = React.memo(function ToolSegment({ seg, streaming }: {
  seg: Segment; streaming?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const failed = toolFailed(seg);
  // 转圈只在流式期间（云端 index.vue 的 !seg.done && msg.running 同口径）：
  // 本轮中断/挂起后这条没跑完，但也不能让它永远转下去
  const running = !seg.done && !!streaming;
  return (
    <div className={`tl-tool ${failed ? 'failed' : ''}`}>
      <div className="tl-tool-head" onClick={() => setOpen(!open)}>
        {running ? <Loader2 size={14} className="tl-icon spin" />
          : failed ? <CircleX size={14} className="tl-icon err" />
            : <CircleCheck size={14} className="tl-icon ok" />}
        <span className="tl-tool-title">{toolTitle(seg)}</span>
        <span className="tl-tool-name mono">{seg.tool}</span>
        {seg.durationMs != null && <span className="tl-meta">{seg.durationMs}ms</span>}
        {failed && !running && <span className="tl-state">{seg.state}</span>}
        {(seg.arguments || seg.resultPreview) &&
          (open ? <ChevronDown size={13} /> : <ChevronRight size={13} />)}
      </div>
      {open && (seg.arguments || seg.resultPreview) &&
        <div className="tl-tool-detail">
          {seg.arguments && <><div className="tl-detail-label">调用入参</div>
            <pre>{seg.arguments}</pre></>}
          {seg.resultPreview && <><div className="tl-detail-label">执行结果{seg.state ? ` · ${seg.state}` : ''}</div>
            <pre>{seg.resultPreview}</pre></>}
        </div>}
    </div>
  );
});

const ThinkingSegment = React.memo(function ThinkingSegment({ seg }: { seg: Segment }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="tl-thinking">
      <div className="tl-thinking-head" onClick={() => setOpen(!open)}>
        <Brain size={13} />
        <span>{seg.active ? '正在思考…' : '深度思考'}</span>
        {open ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
      </div>
      {open && <div className="tl-thinking-body">{clip(seg.text || '', 4000)}</div>}
    </div>
  );
});

const NudgeSegment = React.memo(function NudgeSegment({ seg }: { seg: Segment }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="tl-nudge" onClick={() => setOpen(!open)}>
      <CornerDownRight size={13} />
      <span>{nudgeHint(seg) || '系统提醒已注入上下文'}</span>
      {seg.text && (open ? <ChevronDown size={12} /> : <ChevronRight size={12} />)}
      {open && seg.text && <div className="tl-nudge-body">{unwrapReminder(seg.text)}</div>}
    </div>
  );
});

const LinkSegment = React.memo(function LinkSegment({ seg }: { seg: Segment }) {
  const { notify } = useAppStore();
  return (
    <div className="tl-links">
      <div className="tl-links-title">
        <Link2 size={13} /> {seg.autoOk
          ? '已在本机浏览器打开第一个链接，去那边完成这一步'
          : '需要你打开链接完成一步操作'}
      </div>
      {seg.autoTried && seg.autoOk === false && (
        <div className="tl-links-note">自动打开没成功，点链接或复制手动访问</div>
      )}
      {(seg.links || []).map((l, i) => (
        <div className="tl-link" key={l.url || i}>
          <a className="tl-link-name" href={l.url} target="_blank" rel="noreferrer"
            title={l.url}>{l.name || l.url}</a>
          {l.description && <span className="tl-link-desc">{clip(l.description, 60)}</span>}
          <button className="icon-btn" title="用系统浏览器打开"
            onClick={() => { void openExternal(l.url).then((ok) => { if (!ok) notify('打不开该链接，请复制后手动访问'); }); }}>
            <ArrowUpRight size={13} /></button>
          <button className="icon-btn" title="复制链接"
            onClick={() => { void copyText(l.url).then((ok) => notify(ok ? '链接已复制' : '复制失败，请手动选中')); }}>
            <Copy size={13} /></button>
        </div>
      ))}
    </div>
  );
});

const McpAuthSegment = React.memo(function McpAuthSegment({ seg }: { seg: Segment }) {
  return (
    <div className="tl-mcp-auth">
      <Plug size={13} /> 有 {(seg.mcps || []).length} 个 MCP 连接需要认证后才能挂载
      <span className="small faint">{(seg.mcps || []).map((m) => m.name).join('、')}</span>
    </div>
  );
});

/** 单条时间线片段：过程类事件（文本走 MdText） */
function SegmentBody({ seg, streaming }: { seg: Segment; streaming?: boolean }) {
  switch (seg.kind) {
    case 'thinking': return <ThinkingSegment seg={seg} />;
    case 'tool': return <ToolSegment seg={seg} streaming={streaming} />;
    case 'nudge': return <NudgeSegment seg={seg} />;
    case 'link': return <LinkSegment seg={seg} />;
    case 'mcp-auth': return <McpAuthSegment seg={seg} />;
    case 'text': return <MdText text={seg.text || ''} />;
    default: return null;
  }
}

/**
 * 历史行的时间线按消息对象缓存：ChatView 每个 SSE 帧都重渲染，不缓存的话
 * 每条旧消息都会拿到一批新对象，行内 memo 全部失效（长会话下就是逐帧全量重排）。
 */
const segCache = new WeakMap<HarnessMessage, Segment[]>();
function segmentsOf(m: HarnessMessage): Segment[] {
  let v = segCache.get(m);
  if (!v) { v = legacyToSegments(m); segCache.set(m, v); }
  return v;
}

/** 过程事件的图标：跟随组内最新事件的状态（运行中转圈 / 完成 / 失败） */
function groupIcon(s: Segment, streaming?: boolean) {
  if (s.kind === 'tool') {
    if (!s.done && streaming) return <Loader2 size={14} className="tl-icon spin" />;
    if (toolFailed(s)) return <CircleX size={14} className="tl-icon err" />;
    return <CircleCheck size={14} className="tl-icon ok" />;
  }
  if (s.kind === 'thinking') {
    return s.active && streaming
      ? <Loader2 size={14} className="tl-icon spin" />
      : <Brain size={14} className="tl-icon" />;
  }
  if (s.kind === 'nudge') return <CornerDownRight size={14} className="tl-icon" />;
  if (s.kind === 'link') return <Link2 size={14} className="tl-icon" />;
  return <Plug size={14} className="tl-icon" />;
}

/** 折叠组标题：取组内最新事件（工具用途 / 深度思考 / 提醒…），流式时随最新事件实时变化 */
function groupTitle(s: Segment, streaming?: boolean): string {
  switch (s.kind) {
    case 'tool': return toolTitle(s);
    case 'thinking': return s.active && streaming ? '正在思考…' : '深度思考';
    case 'nudge': return nudgeHint(s) || '系统提醒已注入上下文';
    case 'link': return s.autoOk
      ? '已在本机浏览器打开链接，去那边完成这一步'
      : '需要你打开链接完成一步操作';
    case 'mcp-auth': return `有 ${(s.mcps || []).length} 个 MCP 连接需要认证后才能挂载`;
    default: return '执行过程';
  }
}

/**
 * 过程折叠组：一次回复前连续的思考/工具/提醒等事件合成一组，默认折叠，
 * 标题显示组内最新事件；点开才逐条展开内部事件。
 */
function ProcessGroup({ segs, streaming }: { segs: Segment[]; streaming?: boolean }) {
  const [open, setOpen] = useState(false);
  const latest = segs[segs.length - 1];
  const failCount = segs.filter((s) => s.kind === 'tool' && toolFailed(s)).length;
  return (
    <div className={`tl-group ${failCount ? 'has-fail' : ''}`}>
      <div className="tl-group-head" onClick={() => setOpen(!open)}
        title={`共 ${segs.length} 条过程记录，点击${open ? '收起' : '展开'}`}>
        {groupIcon(latest, streaming)}
        <span className="tl-group-title">{groupTitle(latest, streaming)}</span>
        {failCount > 0 && <span className="tl-group-fail">{failCount} 失败</span>}
        {segs.length > 1 && <span className="tl-group-count">{segs.length} 步</span>}
        {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
      </div>
      {open && (
        <div className="tl-group-body">
          {segs.map((s) => <SegmentBody seg={s} streaming={streaming} key={s.id} />)}
        </div>
      )}
    </div>
  );
}

const TURN_LABELS: Record<string, string> = {
  COMPLETED: '已完成', FAILED: '执行失败', INTERRUPTED: '已中断',
};

/** 一轮任务耗时：<60s 按秒，往上是 1m10s / 1h5m（WorkBuddy 的「已完成 1m10s」同款） */
function fmtTurnDuration(ms: number): string {
  const total = Math.round(ms / 1000);
  if (total < 60) return `${Math.max(1, total)}s`;
  const m = Math.floor(total / 60);
  const s = total % 60;
  if (m < 60) return s ? `${m}m${s}s` : `${m}m`;
  const h = Math.floor(m / 60);
  const rem = m % 60;
  return rem ? `${h}h${rem}m` : `${h}h`;
}

/**
 * 结束态外层折叠：任务结束后，最后一次回复之前的全部内容（中间回复 + 各事件组）
 * 收进「已完成 1m10s」一行，默认折叠，只把最后回复留在外面。
 */
function TurnProcess({ status, waiting, durationMs, children }: {
  status: string; waiting?: boolean; durationMs?: number; children: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const failed = status === 'FAILED';
  const interrupted = status !== 'COMPLETED' && !failed;
  const label = waiting ? '等待答复' : (TURN_LABELS[status] || '已完成');
  return (
    <div className={`tl-turn ${failed ? 'failed' : ''}`}>
      <div className="tl-turn-head" onClick={() => setOpen(!open)}
        title={`点击${open ? '收起' : '展开'}本轮执行过程`}>
        {failed ? <CircleX size={14} className="tl-icon err" />
          : waiting ? <MessageCircleQuestion size={14} className="tl-icon warn" />
            : interrupted ? <AlertTriangle size={14} className="tl-icon warn" />
              : <CircleCheck size={14} className="tl-icon ok" />}
        <span className="tl-turn-label">{label}</span>
        {durationMs != null && Number.isFinite(durationMs) && (
          <span className="tl-turn-dur">{fmtTurnDuration(durationMs)}</span>
        )}
        {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
      </div>
      {open && <div className="tl-turn-body">{children}</div>}
    </div>
  );
}

/** 时间线分区：文本回复 vs 连续的过程事件（思考/工具/提醒/链接/授权） */
type TimelineRun =
  | { kind: 'text'; seg: Segment }
  | { kind: 'events'; key: string; segs: Segment[] };

const EVENT_KINDS = new Set<Segment['kind']>(['thinking', 'tool', 'nudge', 'link', 'mcp-auth']);

function toRuns(segments: Segment[]): TimelineRun[] {
  const runs: TimelineRun[] = [];
  for (const s of segments) {
    if (s.kind === 'text') { runs.push({ kind: 'text', seg: s }); continue; }
    if (!EVENT_KINDS.has(s.kind)) continue;
    const last = runs[runs.length - 1];
    if (last && last.kind === 'events') last.segs.push(s);
    // key 取组内首段：组随流式继续长事件时，用户手动展开的状态不被重置
    else runs.push({ kind: 'events', key: `grp-${s.id}`, segs: [s] });
  }
  return runs;
}

const TERMINAL_TURN_STATUSES = ['COMPLETED', 'FAILED', 'INTERRUPTED'];

/** 时间线：与云端深度探索页 segments 同源，按到达顺序交错渲染；过程事件自动折叠 */
const Timeline = React.memo(function Timeline({ segments, streaming, status, waiting, durationMs }: {
  segments: Segment[]; streaming?: boolean; status?: string;
  waiting?: boolean; durationMs?: number;
}) {
  const runs = toRuns(segments);
  const renderRun = (r: TimelineRun) => r.kind === 'text'
    ? <MdText key={r.seg.id} text={r.seg.text || ''} />
    : r.segs.length === 1
      // 只有一条事件时直接铺该行：它的标题就是最新事件，同样默认折叠、点开展开
      ? <SegmentBody key={r.key} seg={r.segs[0]} streaming={streaming} />
      : <ProcessGroup key={r.key} segs={r.segs} streaming={streaming} />;

  // 结束态：最后一次回复之前的过程整体折叠，只把最后一次回复展开留在外面
  let foldBefore = -1;
  if (!streaming && status && TERMINAL_TURN_STATUSES.includes(status)) {
    for (let i = runs.length - 1; i >= 0; i -= 1) {
      const r = runs[i];
      if (r.kind === 'text' && (r.seg.text || '').trim()) { foldBefore = i; break; }
    }
    // 最后回复之前没有别的内容就不包一层空壳
    if (foldBefore <= 0) foldBefore = -1;
  }

  return (
    <div className="timeline">
      {foldBefore > 0 ? (
        <>
          <TurnProcess status={status!} waiting={waiting} durationMs={durationMs}>
            {runs.slice(0, foldBefore).map(renderRun)}
          </TurnProcess>
          {runs.slice(foldBefore).map(renderRun)}
        </>
      ) : runs.map(renderRun)}
      {streaming && <span className="streaming-dot" />}
    </div>
  );
});

function UsageBar({ usage, fallbackTools }: { usage: any; fallbackTools?: number }) {
  if (!usage || !Object.keys(usage).length) return null;
  const fmt = (n: any) => Number(n ?? 0).toLocaleString();
  // 汇总口径偶尔漏计工具数：用消息自带的 toolCalls 行数兜底，与链路抽屉对齐
  const tools = (usage.toolCalls ?? 0) || (fallbackTools || 0);
  // 默认只露耗时/调用数/失败数；Token 明细收进 tooltip 与链路抽屉，不堆砌小灰字
  return (
    <div className="usage-bar"
      title={`Token 输入 ${fmt(usage.inputTokens)} · 输出 ${fmt(usage.outputTokens)}`}>
      {usage.durationMs != null && <span><Activity size={11} /> {(usage.durationMs / 1000).toFixed(1)}s</span>}
      <span>模型 {usage.modelCalls ?? 0}</span>
      <span>工具 {tools}</span>
      {usage.toolFailures ? <span className="err">失败 {usage.toolFailures}</span> : null}
    </div>
  );
}

/**
 * 交付文件卡片（turn.artifacts / ASSISTANT 行 artifacts）：点开右侧产物工作台对应标签，
 * 另给「系统默认程序打开 / 资源管理器定位 / 复制路径」三条出口；图标按格式着色分派。
 *
 * remote = 云端模式：present_output 登记的是云端沙箱路径，本机磁盘上没有这个文件，
 * 于是只留复制路径 —— 摆一个点了必然失败的按钮比不摆更糟。
 */
function Artifacts({ items, remote }: { items: any[]; remote?: boolean }) {
  const { notify, openArtifact } = useAppStore();
  if (!items?.length) return null;
  return <div className="artifact-wrap">
    <div className="artifact-title"><Package size={12} /> 最终输出物 · {items.length} 个</div>
    <div className="artifact-row">
      {items.map((a, i) => {
        const path = String(a.path || '');
        const name = String(a.name || '').trim()
          || path.replace(/\\/g, '/').split('/').pop() || path;
        return (
          <div className="artifact-card" key={path || i} title={path}
            onClick={() => openArtifact({ path, name,
              description: String(a.description || ''), remote, live: !!a.live })}>
            <span className="artifact-icon"><FileTypeIcon name={name || path} size={15} /></span>
            <div className="artifact-meta">
              <div className="artifact-name">{name}</div>
              <div className="small faint mono">{clip(path, 56)}</div>
              {a.description && <div className="small faint">{clip(a.description, 80)}</div>}
            </div>
            <div className="artifact-acts" onClick={(e) => e.stopPropagation()}>
              {!remote && <button className="icon-btn" title="用系统默认程序打开"
                onClick={() => {
                  void openLocalPath(path).then((r) => { if (!r.ok) notify(r.message || '打开失败'); });
                }}><ExternalLink size={13} /></button>}
              {!remote && <button className="icon-btn" title="在资源管理器中显示"
                onClick={() => {
                  void openLocalPath(path, true).then((r) => { if (!r.ok) notify(r.message || '定位失败'); });
                }}><FolderOpen size={13} /></button>}
              <button className="icon-btn" title="复制路径"
                onClick={() => {
                  void copyText(path).then((ok) => notify(ok ? '路径已复制' : '复制失败，请手动选中'));
                }}><Copy size={13} /></button>
            </div>
          </div>
        );
      })}
    </div>
  </div>;
}

/** 失败/中断提示卡：模型类错误给可操作入口；裸堆栈折叠进详情，不直接甩给用户 */
function ErrorCard({ error, status }: { error?: string | null; status?: string }) {
  const { setView, setMode, notify } = useAppStore();
  if (!error && !status) return null;
  const modelIssue = /模型|API Key|api_key|工具调用能力|不支持的供应商|通道需要/.test(error || '');
  const raw = error || '';
  const looksRaw = /Traceback|Error:|error:|keyword argument|validation error|File "|line \d+/.test(raw);
  const friendly = looksRaw
    ? (status === 'INTERRUPTED' ? '本轮已中断，已生成的内容保留在上方。'
      : '本轮执行遇到问题，可重试或查看下方详情排查。')
    : raw;
  return (
    <div className={`error-card ${status === 'FAILED' ? 'failed' : ''}`}>
      <div className="error-head"><AlertTriangle size={14} /> {status === 'FAILED' ? '本轮执行失败' : status === 'INTERRUPTED' ? '本轮已中断' : '提示'}</div>
      {friendly && <div className="error-text">{friendly}</div>}
      {looksRaw && raw !== friendly && (
        <details className="diag mt8">
          <summary>查看技术详情</summary>
          <pre className="tool-details mt8">{raw}</pre>
        </details>
      )}
      {modelIssue && <div className="error-actions">
        <button className="btn primary sm" onClick={() => setView('models')}><Settings2 size={12} /> 去模型配置</button>
        <button className="btn sm" onClick={async () => { await setMode('cloud'); notify('已切换到云端模式，可直接用云端已授权模型'); }}>
          <Cloud size={12} /> 切到云端模式</button>
      </div>}
    </div>
  );
}

/** AskUser 答题卡：把挂起的结构化问题渲染成可点选表单（对齐云端 hermes-askuser） */
function AskUserCard({ msgId, questions, resumable, onSubmitted }: {
  msgId: number;
  questions: PendingQuestion[];
  resumable?: boolean;
  onSubmitted: () => void;
}) {
  const { sendMessage, notify } = useAppStore();
  const [draft, setDraft] = useState<Record<string, { selected: string[]; other: string }>>({});
  const [busy, setBusy] = useState(false);

  const pick = (q: PendingQuestion, label: string) => {
    const cur = draft[q.question] || { selected: [], other: '' };
    // 多选切换该 label，单选整题替换（云端 toggleAskOption 同逻辑）
    const next = q.multiSelect
      ? (cur.selected.includes(label)
        ? cur.selected.filter((x) => x !== label) : [...cur.selected, label])
      : [label];
    setDraft({ ...draft, [q.question]: { ...cur, selected: next } });
  };
  const setOther = (q: PendingQuestion, other: string) => {
    const cur = draft[q.question] || { selected: [], other: '' };
    setDraft({ ...draft, [q.question]: { ...cur, other } });
  };

  const ready = questions.every((q) => {
    const a = draft[q.question];
    return !!a && (a.selected.length > 0 || !!a.other.trim());
  });

  const submit = async () => {
    if (busy || !ready) return;
    const answers = questions.map((q) => {
      const a = draft[q.question] || { selected: [], other: '' };
      return {
        question: q.question,
        selected: a.selected || [],
        other: (a.other || '').trim() || null,
      };
    });
    setBusy(true);
    try {
      // 走普通发送口：runtime 侧识别 {"answers":[...]} 后转成恢复事件回灌挂起点
      await sendMessage(JSON.stringify({ answers }));
      onSubmitted();
    } catch (e: any) {
      setBusy(false);
      notify(`提交失败：${e.message}`);
    }
  };

  return (
    <div className="ask-card">
      <div className="ask-head">
        <MessageCircleQuestion size={15} />
        <strong>智能体在等你答复</strong>
        <span className="badge">{resumable === false ? '答复后开启新一轮' : '回答后自动继续'}</span>
      </div>
      {questions.map((q, qi) => {
        const cur = draft[q.question];
        return (
          <div className="ask-q" key={q.question || qi}>
            <div className="ask-title">
              {q.header && <span className="badge accent">{q.header}</span>}
              <span>{q.question}</span>
              {q.multiSelect && <span className="small faint">（可多选）</span>}
            </div>
            {q.context && <div className="ask-context">{q.context}</div>}
            {(q.options || []).length > 0 && (
              <div className="ask-opts">
                {q.options.map((opt) => {
                  const checked = !!cur?.selected.includes(opt.label);
                  return (
                    <label className={`ask-opt ${checked ? 'checked' : ''}`} key={opt.label}>
                      <input type={q.multiSelect ? 'checkbox' : 'radio'}
                        name={`ask-${msgId}-${qi}`}
                        checked={checked}
                        onChange={() => pick(q, opt.label)} />
                      <span className="ask-opt-label">{opt.label}</span>
                      {opt.description && <small className="ask-opt-desc">{opt.description}</small>}
                    </label>
                  );
                })}
              </div>
            )}
            <textarea className="textarea ask-other" rows={1}
              placeholder="其他（可选，自由补充）"
              value={cur?.other || ''}
              onChange={(e) => setOther(q, e.target.value)} />
          </div>
        );
      })}
      <button className="btn primary sm" disabled={!ready || busy} onClick={() => { void submit(); }}>
        {busy ? <Loader2 size={12} className="spin" /> : <Check size={12} />} 提交答复
      </button>
    </div>
  );
}

/** 连续发送对话的排队浮层：拖动排序 / 编辑 / 删除 / 引导会话 */
/** 落库状态是英文枚举，界面上不能直接甩给用户看 */
const STATUS_LABELS: Record<string, string> = {
  FAILED: '执行失败', INTERRUPTED: '已中断', RUNNING: '执行中', PENDING: '排队中',
};

function QueuePanel({ onClose }: { onClose: () => void }) {
  const { queue, queueRunning, queueMode, queueWaiting, queueReorder, queueEdit,
    queueRemove, queueClear, queueGuide, notify } = useAppStore();
  const [dragId, setDragId] = useState<string | null>(null);
  const [editId, setEditId] = useState<string | null>(null);
  const [editText, setEditText] = useState('');
  if (queue.length === 0) return null;

  const queued = queue.filter((q) => q.status === 'QUEUED');
  const canGuide = queueRunning && queueMode === 'local';

  const dropOn = (targetId: string) => {
    if (!dragId || dragId === targetId) return;
    const ids = queued.map((q) => q.id);
    const from = ids.indexOf(dragId);
    const to = ids.indexOf(targetId);
    if (from < 0 || to < 0) return;
    ids.splice(from, 1);
    ids.splice(to, 0, dragId);
    setDragId(null);
    queueReorder(ids);
  };

  return (
    <div className="queue-panel">
      <div className="queue-head">
        <span className="queue-title"><ListOrdered size={13} /> 对话队列 · 排队 {queued.length} 条
          {queueRunning && <span className="pill accent">执行中</span>}</span>
        <span className="small faint">{queueWaiting
          ? '智能体在等你作答，答完自动继续出队'
          : '可拖动排序，当前轮次结束后自动继续'}</span>
        {queued.length > 1 &&
          <button className="btn ghost sm" onClick={queueClear}><RotateCcw size={11} /> 清空</button>}
        <button className="icon-btn" title="收起队列" onClick={onClose}><X size={14} /></button>
      </div>
      {queue.map((q) => {
        const running = q.status === 'RUNNING';
        return (
          <div key={q.id} className={`queue-item ${running ? 'running' : ''} ${dragId === q.id ? 'dragging' : ''}`}
            draggable={!running}
            onDragStart={() => setDragId(q.id)}
            onDragEnd={() => setDragId(null)}
            onDragOver={(e) => { if (!running) e.preventDefault(); }}
            onDrop={() => !running && dropOn(q.id)}>
            {!running && <GripVertical size={14} className="queue-grip" />}
            {running && <Activity size={13} className="queue-grip" />}
            <span className="queue-idx mono">{q.position}</span>
            <div className="queue-text">
              {editId === q.id ? (
                <textarea className="textarea" value={editText} autoFocus
                  onChange={(e) => setEditText(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.shiftKey) {
                      e.preventDefault(); queueEdit(q.id, editText); setEditId(null);
                    }
                    if (e.key === 'Escape') setEditId(null);
                  }} />
              ) : <span className="queue-msg">{q.message}</span>}
            </div>
            {running && <span className="badge local">执行中</span>}
            {!running && (
              <div className="queue-actions">
                {editId === q.id ? (
                  <>
                    <button className="icon-btn" title="保存" onClick={() => { queueEdit(q.id, editText); setEditId(null); }}>
                      <Check size={13} /></button>
                    <button className="icon-btn" title="取消" onClick={() => setEditId(null)}><X size={13} /></button>
                  </>
                ) : (
                  <>
                    <button className="icon-btn" title="编辑排队内容"
                      onClick={() => { setEditId(q.id); setEditText(q.message); }}><Pencil size={13} /></button>
                    <button className="icon-btn" title={canGuide
                      ? '引导会话：作为新增信息注入当前模型上下文（system-reminder）'
                      : '需要本地模式下有正在执行的轮次才能引导'}
                      disabled={!canGuide}
                      onClick={() => { queueGuide(q.id); if (!canGuide) notify('引导会话仅在本地模式且有运行中轮次时可用'); }}>
                      <CornerDownRight size={13} /></button>
                    <button className="icon-btn" title="删除排队对话" onClick={() => queueRemove(q.id)}>
                      <Trash2 size={13} /></button>
                  </>
                )}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

/** 自定义模型下拉：深色浮层 + 每模型一句定位 + 底部管理入口 */
const PROVIDER_DESC: Record<string, string> = {
  openai: 'OpenAI / 兼容网关', dashscope: '通义千问', deepseek: 'DeepSeek',
  zhipu: '智谱 GLM', moonshot: 'Kimi', ollama: '本机 Ollama', custom: '自建网关',
};
function ModelPicker({ value, options, onChange }: {
  value: number | null; options: any[]; onChange: (id: number | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const setView = useAppStore((s) => s.setView);
  useEffect(() => {
    if (!open) return undefined;
    const onDoc = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', onDoc);
    window.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDoc);
      window.removeEventListener('keydown', onKey);
    };
  }, [open]);
  const cur = options.find((m) => m.id === value);
  return (
    <div className="model-picker" ref={ref}>
      <button className={`composer-tag ${open ? 'on' : ''}`} title="本轮使用的模型"
        onClick={() => setOpen(!open)}>
        <Cpu size={13} /> {cur ? (cur.name || cur.modelName) : '默认模型'}
        <ChevronDown size={11} />
      </button>
      {open && (
        <div className="model-pop">
          <div className={`summon-item ${value == null ? 'on' : ''}`}
            onClick={() => { onChange(null); setOpen(false); }}>
            <span className="summon-name">默认模型</span>
            <span className="summon-desc">跟随当前模式的默认选择</span>
            {value == null && <Check size={13} className="model-check" />}
          </div>
          {options.map((m) => (
            <div key={m.id} className={`summon-item ${value === m.id ? 'on' : ''}`}
              onClick={() => { onChange(m.id); setOpen(false); }}>
              <span className={`prov-ic p-${m.provider}`}>{String(m.provider || '?')[0].toUpperCase()}</span>
              <span className="summon-name">{m.name || m.modelName}</span>
              <span className="summon-desc">{PROVIDER_DESC[m.provider] || m.modelName || ''}</span>
              {value === m.id && <Check size={13} className="model-check" />}
            </div>
          ))}
          {options.length === 0 &&
            <div className="small faint" style={{ padding: '6px 9px' }}>当前模式暂无可选模型</div>}
          <div className="model-pop-foot">
            <button className="btn ghost sm" onClick={() => { setOpen(false); setView('models'); }}>
              <Settings2 size={12} /> 管理模型
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export default function ChatView() {
  const {
    messages, messagesLoading, stream, chips, setChips, removeChipFromDraft, sendMessage,
    stopTurn, queue,
    approvals, decideApproval, notify, notifyAction, permissionMode, setPermissionMode,
    mode, setMode, activeModelId, setActiveModel, askConfirm,
    activeSessionId, drafts, setDraft, composerHeight, setComposerHeight,
    artifactTabs, artifactPanelFullscreen, booted, runtime, auth,
  } = useAppStore();
  // 草稿按会话暂存在 store（模块级），切到别的菜单页 ChatView 卸载也不丢
  const draftKey = activeSessionId ?? 0;
  // 资源插入回调（registerChipMounter）只注册一次，必须用 ref 拿最新草稿 key：
  // 否则闭包里还是首渲染的 draftKey，切会话后资源被写进旧会话草稿、当前输入框被清空
  const draftKeyRef = useRef(draftKey);
  draftKeyRef.current = draftKey;
  const text = drafts[draftKey] ?? '';
  const setText = (v: string) => setDraft(draftKey, v);
  const fileRef = useRef<HTMLInputElement>(null);
  // 输入区是 contenteditable：资源要作为原子标签插在文字之间，textarea 做不到
  const edRef = useRef<HTMLDivElement>(null);
  // closeSummon 清掉触发词会改草稿并重建编辑器 DOM：等同步 effect 跑完再聚焦放光标，
  // 否则 rAF 先放好的选区会被随后的整块 rebuild 抹掉
  const focusAfterSyncRef = useRef(false);
  // 未手动拖高时输入框随内容自适应（封顶 180px），多行草稿不再被裁底
  const [autoH, setAutoH] = useState(0);
  // 统一资源面板：@ / 触发与「添加资源」按钮共用
  const [summonOpen, setSummonOpen] = useState(false);
  const [summonQuery, setSummonQuery] = useState('');
  // 执行链路抽屉
  const [traceTurn, setTraceTurn] = useState<string | null>(null);
  // 流式计时与阶段文案
  const [elapsed, setElapsed] = useState(0);
  // 消息反馈（赞/踩）与朗读
  const [feedback, setFeedback] = useState<Record<number, 'up' | 'down'>>({});
  const [speakingId, setSpeakingId] = useState<number | null>(null);
  // 语音三段：idle 没录 / recording 正在录 / busy 已停、在等模型回话
  const [voice, setVoice] = useState<'idle' | 'recording' | 'busy'>('idle');
  const [voiceMs, setVoiceMs] = useState(0);
  const [queueOpen, setQueueOpen] = useState(false);
  // 模型选择器搬到底栏后，候选项要跟随当前模式：本地取自建模型，云端取已授权模型
  const [modelOptions, setModelOptions] = useState<any[]>([]);
  useEffect(() => {
    // 首启竞态：ChatView 一挂载就跑，此时本地 sidecar 还没 ready / 云端 token 还没就位，
    // 失败被 catch 吞成 [] 且永不重试，于是首次打开模型下拉永远是空的（模型配置页是
    // 用户点进去才挂载所以正常）。等运行时就绪 + init 完成后再拉，瞬时失败退避重试
    if (!booted || runtime.state !== 'ready') return undefined;
    let dead = false;
    let tries = 0;
    let timer = 0;
    const load = () => {
      void api.models(mode)
        .then((r) => { if (!dead) setModelOptions(r.items || []); })
        .catch(() => {
          if (dead) return;
          if (tries < 8) {
            tries += 1;
            timer = window.setTimeout(load, 800);
          } else setModelOptions([]);
        });
    };
    load();
    return () => { dead = true; window.clearTimeout(timer); };
  }, [mode, booted, runtime.state, auth.token]);
  // 已提交过答复的轮次：新消息落到队列快照之前先据此收起答题卡，防重复提交
  const [answeredTurns, setAnsweredTurns] = useState<string[]>([]);
  const scrollRef = useRef<HTMLDivElement>(null);
  const recorderRef = useRef<VoiceRecorder | null>(null);
  const voiceTimerRef = useRef(0);

  /**
   * 贴底跟随：只有“当前看着就是底部”时新内容才把页面带着往下走。
   * 之前是每个 SSE 帧都 smooth 滚一次：滚动动画目标准点一直在变，浏览器反复重启动画，
   * 看起来就是隔一下闪一下；而且用户上滚去看前面的内容会被下一帧硬拽回底部
   * （AskUser 好几个问题、正要点第一个时最明显）。
   */
  const stickRef = useRef(true);
  const followRaf = useRef(0);
  const [atBottom, setAtBottom] = useState(true);
  const scrollToBottom = (smooth = false) => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: smooth ? 'smooth' : 'auto' });
  };
  useEffect(() => {
    if (!stickRef.current) return undefined;
    // 一帧内多到的增量只滚一次，并且用瞬时滚动（不排队动画）
    if (followRaf.current) return undefined;
    followRaf.current = window.requestAnimationFrame(() => {
      followRaf.current = 0;
      scrollToBottom(false);
    });
    return undefined;
  }, [messages, stream]);
  useEffect(() => () => {
    if (followRaf.current) window.cancelAnimationFrame(followRaf.current);
  }, []);
  // 切会话从底部看起（上一会话停在中间不该把新会话也顶在上面）
  useEffect(() => {
    stickRef.current = true;
    setAtBottom(true);
    const id = window.requestAnimationFrame(() => scrollToBottom(false));
    return () => window.cancelAnimationFrame(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeSessionId]);
  const onChatScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const bottom = el.scrollHeight - el.scrollTop - el.clientHeight <= 24;
    if (bottom === stickRef.current) return;
    stickRef.current = bottom;
    setAtBottom(bottom);
  };
  // 滚轮向上当场取消跟随：不等 scroll 事件，否则这一帧的跟随会抢先滚回去
  const onChatWheel = (e: React.WheelEvent) => {
    if (e.deltaY >= 0) return;
    stickRef.current = false;
    setAtBottom(false);
  };

  // 编辑器 DOM 是唯一输入源：文本、自适应高度、/@ 触发词都以它为准
  const syncFromEditor = () => {
    const el = edRef.current;
    if (!el) return '';
    const v = readEditorText(el);
    setText(v);
    if (!composerHeight) {
      el.style.height = 'auto';
      setAutoH(Math.min(el.scrollHeight, 180));
    }
    // 删空后编辑器可能残留占位换行（文本末尾是 \n）：先去掉尾空白再判行尾触发词
    const m = stripChipTokens(v).trimEnd().match(/([/@])([^\s@/]*)$/);
    if (m) openSummon(m[2]);
    else if (summonOpen) setSummonOpen(false);
    return v;
  };

  const send = () => {
    const t = text.trim();
    if (!t) return;
    // 只写了资源没写任务时，用资源名兜一句，别让发送键看着像坏了
    const hasWords = stripChipTokens(t).trim().length > 0;
    const payload = hasWords ? t : `请使用${extractChipKeys(t)
      .map((k) => `「${chips.find((c) => c.key === k)?.name || k}」`).join('、')}`;
    edRef.current && (edRef.current.innerHTML = '');
    setText('');
    setAutoH(0);
    setSummonOpen(false);
    // 自己刚发的话当然要看得到：重新开启贴底跟随
    stickRef.current = true;
    setAtBottom(true);
    sendMessage(payload);  // 连续发送：运行中自动进入对话队列
  };

  // 收起资源面板时去掉行尾的 /xxx 或 @xxx 触发词：只清裸触发词，⟦…⟧ 资源标记必须保住
  // （@ 召唤后勾选的资源草稿是「@⟦kb::5⟧」，按行尾一直吞会把刚选的资源一起删掉）
  const closeSummon = () => {
    setSummonOpen(false);
    const cleaned = stripTrailingTrigger(text);
    if (cleaned !== text) {
      const stripped = cleaned.replace(/\s$/, '');
      const next = stripped ? stripped + ' ' : '';
      if (next !== text) {
        // 改草稿会触发 effect 重建编辑器 DOM：标记一下，等重建完再在 effect 里聚焦放光标
        focusAfterSyncRef.current = true;
        setDraft(draftKey, next);
        return;
      }
    }
    requestAnimationFrame(() => {
      const el = edRef.current;
      if (!el) return;
      el.focus();
      // 面板占焦点期间可能刚插入过资源标签（落到标签之后）；没有可用标签时
      // （用按钮打开面板 / 取消勾选后关闭 / 原样关闭），focus() 会把光标丢回开头，
      // 接着打字或打 /@ 就插到句首、行尾也没有触发词打不开面板。统一落回末尾。
      if (!placePendingCaret(el)) placeCaretEnd(el);
    });
  };

  // 流式计时：每轮重置
  useEffect(() => {
    if (!stream.turnId) { setElapsed(0); return undefined; }
    setElapsed(0);
    const t = window.setInterval(() => setElapsed((s) => s + 1), 1000);
    return () => window.clearInterval(t);
  }, [stream.turnId]);

  const copyMsg = (m: HarnessMessage) => {
    void copyText(m.content || '').then((ok) => notify(ok ? '已复制回复内容' : '复制失败'));
  };
  const retryMsg = (idx: number) => {
    for (let i = idx - 1; i >= 0; i--) {
      if (messages[i].role === 'USER') {
        sendMessage(messages[i].content);
        notify('已重新发送上一条任务');
        return;
      }
    }
    notify('找不到可重试的上条消息');
  };
  const speak = (m: HarnessMessage) => {
    if (!('speechSynthesis' in window)) { notify('当前环境不支持朗读'); return; }
    if (speakingId === m.id) {
      window.speechSynthesis.cancel();
      setSpeakingId(null);
      return;
    }
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance((m.content || '').slice(0, 4000));
    u.lang = 'zh-CN';
    u.onend = () => setSpeakingId(null);
    u.onerror = () => setSpeakingId(null);
    setSpeakingId(m.id);
    window.speechSynthesis.speak(u);
  };
  // 模式切换是全局上下文切换（换会话列表+换模型），不能像权限一样单击静默 toggle
  const switchMode = () => {
    const next = mode === 'local' ? 'cloud' : 'local';
    askConfirm({
      title: next === 'cloud' ? '切换到云端模式' : '切换到本地模式',
      message: next === 'cloud'
        ? '会话列表与模型将换成云端 AI 中台的一套。当前本地会话不会丢失，可随时切回。'
        : '会话列表与模型将换成本机的一套。云端会话不会丢失，可随时切回。',
      confirmLabel: '切换',
      onConfirm: () => setMode(next),
    });
  };

  const enhance = () => {
    const before = text;
    if (!before.trim()) { notify('先输入任务内容，再点提示词增强'); return; }
    const enhanced = enhancePrompt(before);
    if (enhanced === before) { notify('这段提示词已经是增强结构'); return; }
    setText(enhanced);
    notifyAction('已按目标/要求结构增强提示词', '撤销', () => setText(before));
  };

  // 选本地文件 / 粘贴 都汇到这一条：上传后作为内联附件标签插进文本
  const uploadFiles = async (files: FileList | File[] | null) => {
    if (!files) return;
    const arr = Array.from(files);
    for (const f of arr) {
      try {
        const res = await api.uploadAttachment(f);
        const cur = useAppStore.getState().chips;
        const chip = {
          key: `attachment:${res.path}`, name: res.name, source: 'attachment' as const, path: res.path,
        };
        setChips([...cur, chip]);
        mountChipInEditor(chip);
      } catch (e: any) {
        notify(`附件上传失败：${e.message}`);
      }
    }
    if (arr.length) notify(`已添加 ${arr.length} 个附件`);
  };

  // 拖拽调高：向上拖变高，向下拖变矮（0 = 回到默认自适应）
  const startResize = (e: React.MouseEvent) => {
    e.preventDefault();
    const startY = e.clientY;
    const ta = edRef.current;
    const startH = ta ? ta.offsetHeight : 120;
    const onMove = (ev: MouseEvent) => setComposerHeight(startH + (startY - ev.clientY));
    const onUp = () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };

  // /@ 触发统一资源面板：数据源与「添加资源」完全一致
  const openSummon = (q: string) => {
    setSummonQuery(q);
    setSummonOpen(true);
  };

  /**
   * 把资源作为内联标签插进输入文本（ResourceSummon / 附件上传都走这一条）。
   * 先改 chips 再动 DOM：insertChipNode 的删除回调要能在 store 里查到这个资源。
   */
  const mountChipInEditor = (chip: ComposerChip) => {
    const st = useAppStore.getState();
    if (!st.chips.some((c) => c.key === chip.key)) st.setChips([...st.chips, chip]);
    const el = edRef.current;
    if (!el) return;
    // 标签节点自己带 name/source，不依赖 store 是否已经重渲染
    if (!readEditorText(el).includes(chipToken(chip.key))) insertChipNode(el, chip);
    // 用当前草稿 key 直接写 store，不走首渲染闭包里的 setText
    st.setDraft(draftKeyRef.current, readEditorText(el));
  };

  // 面板勾选/取消资源 → 同步到编辑器；store.addChip 走的就是这一个入口
  useEffect(() => {
    registerChipMounter(mountChipInEditor);
    return () => registerChipMounter(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 草稿/chips 由外部改变（切会话、编辑重发、清空、撤销）后回灌编辑器
  useEffect(() => {
    const el = edRef.current;
    if (!el) return;
    syncEditorText(el, text, chips, {
      removable: true,
      // 先进 store 再就地摘节点：只改 state 会让下面的 effect 整块重建，光标弹回开头
      onRemove: (k) => { removeChipFromDraft(k); dropChipNode(el, k); },
    });
    el.classList.toggle('is-empty', !text);
    if (!composerHeight) {
      el.style.height = 'auto';
      setAutoH(Math.min(el.scrollHeight, 180));
    }
    // 面板关闭时清过触发词：DOM 已重建，这里再把焦点和光标交回输入框末尾（资源之后）
    if (focusAfterSyncRef.current) {
      focusAfterSyncRef.current = false;
      el.focus();
      placeCaretEnd(el);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text, chips, composerHeight]);

  const stopVoiceTimer = () => {
    if (voiceTimerRef.current) {
      window.clearInterval(voiceTimerRef.current);
      voiceTimerRef.current = 0;
    }
  };
  // 切走页面/卸载时把麦克风放掉：留着轨道会一直占着设备，别的应用就录不了了
  useEffect(() => () => { stopVoiceTimer(); recorderRef.current?.cancel(); }, []);

  const finishVoice = async () => {
    const rec = recorderRef.current;
    recorderRef.current = null;
    stopVoiceTimer();
    setVoice('busy');
    if (!rec) { setVoice('idle'); return; }
    try {
      const r = await rec.stop();
      if (!r.text) {
        // 空文本不是「转写失败」：端点跑完了，只是没听到声音（静音或环境噪音）。
        // 把实际用的型号带上，才能说明「没配 ASR 也能语音」这条路是通的；
        // 时长也带上：录了 0.0s 说明根本没采到音，录了 8s 还空才是设备没出声
        notify(`没听清：${r.model || r.modelName || '转写引擎'} 没收到语音`
          + `（录了 ${fmtSec(r.voiceMs)}s，全程 ${fmtSec(r.totalMs)}s），再说一次试试`);
      } else {
        const cur = useAppStore.getState().drafts[draftKey] ?? '';
        setText(cur.trim() ? `${cur.trim()} ${r.text}` : r.text);
        // 分段数走 describeVoiceResult：模型段 vs 解码+上行段，慢在哪一头一眼可见
        notify(describeVoiceResult(r));
      }
    } catch (e: any) {
      // 转写失败必须说清是哪一段失败：没 key、网关没这个口、还是本地模型没下
      notify(String(e?.message || e) || '语音转写失败');
    } finally {
      setVoice('idle');
      setVoiceMs(0);
    }
  };

  const toggleVoice = async () => {
    if (voice === 'busy') return;
    if (voice === 'recording') { void finishVoice(); return; }
    const rec = new VoiceRecorder();
    try {
      await rec.start();
    } catch (e: any) {
      notify(String(e?.message || e) || '无法开始录音');
      return;
    }
    recorderRef.current = rec;
    setVoice('recording');
    setVoiceMs(0);
    voiceTimerRef.current = window.setInterval(() => {
      const ms = rec.elapsed();
      setVoiceMs(ms);
      // 到点自己收尾去转写：让人挂着麦克风不放，比多问一句更糟
      if (ms >= MAX_VOICE_MS) void finishVoice();
    }, 1000);
  };

  const streaming = !!stream.turnId;

  // 模式切换后资源面板收起（候选随模式变化，面板重开会重拉）
  useEffect(() => { setSummonOpen(false); }, [mode]);

  const isEmpty = messages.length === 0 && !streaming;
  // 切换会话时历史还在加载：先显示加载占位，不把空列表当空态推出品牌引导页
  const loadingHistory = messagesLoading && messages.length === 0 && !streaming;
  const lastAssistant = [...messages].reverse().find((m) => m.role === 'ASSISTANT');
  const showFollowups = !streaming && !!lastAssistant
    && lastAssistant.status === 'COMPLETED' && messages.length > 0;
  // 流式阶段文案：思考 / 执行工具 / 输出
  const stageText = (() => {
    if (stream.stopping) return '正在收尾';
    const segs = stream.segments;
    if (segs.some((s) => s.kind === 'thinking' && s.active)) return '思考中';
    const lastTool = [...segs].reverse().find((s) => s.kind === 'tool');
    if (lastTool && !lastTool.done) return `执行工具 · ${toolTitle(lastTool)}`;
    return '输出中';
  })();

  const FOLLOWUPS = [
    { label: '继续深入', prompt: '请继续深入分析刚才的结论，补充依据与边界情况。' },
    { label: '换个角度', prompt: '请换一个角度重新审视刚才的问题，给出不同方案与取舍。' },
    { label: '总结要点', prompt: '请把本轮对话的结论整理成要点清单，便于我直接转发。' },
  ];

  // 输入区整体作为一个节点：空态时居中在品牌标题下，有消息后沉底
  const composer = (
    <div className="composer-inner">
      {queueOpen && <QueuePanel onClose={() => setQueueOpen(false)} />}
      <div className="composer-box">
        <div className="composer-resize" onMouseDown={startResize}
          title="拖动调整输入框高度"><GripHorizontal size={13} /></div>
        <ResourceSummon open={summonOpen} initialQuery={summonQuery} onClose={closeSummon} />
        {/* 已选资源是输入文本里的内联原子标签：随文字排布，退格整块删，前后可继续打字 */}
        <div
          ref={edRef}
          className="composer-editor"
          contentEditable
          suppressContentEditableWarning
          spellCheck={false}
          role="textbox"
          aria-multiline="true"
          data-placeholder={streaming ? '继续问，消息会排队发送…' : '下达任务，/ 或 @ 召唤资源'}
          onInput={() => { syncFromEditor(); }}
          onKeyDown={(e) => {
            const el = edRef.current;
            if (!el) return;
            if (e.key === 'Enter' && !e.shiftKey && !summonOpen) { e.preventDefault(); send(); return; }
            if ((e.key === 'Backspace' || e.key === 'Delete') && !e.nativeEvent.isComposing) {
              // 光标紧贴标签时一次删掉整块（浏览器自己只会啃掉半个标记）
              if (removeAdjacentChip(el, e.key, (k) => {
                removeChipFromDraft(k);
                dropChipNode(el, k);
              })) {
                e.preventDefault();
                requestAnimationFrame(() => normalizeCaret(el));
              }
              return;
            }
            if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
              requestAnimationFrame(() => normalizeCaret(el));
            }
          }}
          onPaste={(e) => {
            const el = edRef.current;
            if (!el) return;
            const files = Array.from(e.clipboardData?.items || [])
              .filter((it) => it.kind === 'file')
              .map((it) => it.getAsFile())
              .filter(Boolean) as File[];
            if (files.length) {
              e.preventDefault();
              void uploadFiles(files);
              return;
            }
            const clipText = e.clipboardData?.getData('text/plain') || '';
            e.preventDefault();
            // 粘贴文本里若带 ⟦…⟧：能对上已挂载资源的还原成标签，对不上的当普通字符留下
            const keys = extractChipKeys(clipText).filter((k) => chips.some((c) => c.key === k));
            if (!keys.length) { insertPlainText(el, clipText); syncFromEditor(); return; }
            let rest = clipText;
            for (const k of keys) rest = removeChipToken(rest, k);
            insertPlainText(el, stripChipTokens(rest).trim());
            for (const k of keys) insertChipNode(el, chips.find((c) => c.key === k)!);
            syncFromEditor();
          }}
          onKeyUp={() => { const el = edRef.current; if (el) normalizeCaret(el); }}
          onClick={() => { const el = edRef.current; if (el) normalizeCaret(el); }}
          // 面板里的搜索框占过焦点：重新拿到焦点时把光标放到刚插入的标签后面
          onFocus={() => { const el = edRef.current; if (el) placePendingCaret(el); }}
        />
        <div className="composer-tools">
          <div className="row">
            <button className="icon-btn" title="添加资源：智能体 / 技能 / 连接器 / 知识库"
              onClick={() => { setSummonQuery(''); setSummonOpen(true); }}><Boxes size={15} /></button>
            <button className="icon-btn" title="添加附件（也可直接 Ctrl+V 粘贴图片 / 文件）"
              onClick={() => fileRef.current?.click()}><Paperclip size={15} /></button>
            <button className="icon-btn" disabled={voice === 'busy'}
              title={voice === 'busy' ? '正在转写…'
                : voice === 'recording' ? '结束录音并转写' : '语音输入（说完再点一次）'}
              onClick={() => { void toggleVoice(); }}>
              {voice === 'recording'
                ? <MicOff size={15} style={{ color: 'var(--red)' }} /> : <Mic size={15} />}
            </button>
            <button className="icon-btn" disabled={!text.trim()}
              title={text.trim() ? '提示词增强：按目标/要求结构改写，可撤销' : '先输入内容再增强'}
              onClick={enhance}><Sparkles size={15} /></button>
            <span className="tool-sep" />
            <button className="composer-tag" title="切换执行链路：本地智能体 / 云端 AI 中台（会切换会话列表）"
              onClick={switchMode}>
              {mode === 'local' ? <HardDrive size={13} /> : <Cloud size={13} />}
              {mode === 'local' ? '本地' : '云端'}
            </button>
            <button className={`composer-tag ${permissionMode === 'bypass' ? 'warn' : ''}`}
              title={permissionMode === 'bypass'
                ? '当前全部放开：工具执行不再逐次确认，点击改为每次询问'
                : '当前每次询问：工具执行前会请求确认'}
              onClick={() => setPermissionMode(permissionMode === 'ask' ? 'bypass' : 'ask')}>
              <ShieldCheck size={13} /> {permissionMode === 'ask' ? '每次询问' : '全部放开'}
            </button>
            <ModelPicker value={activeModelId} options={modelOptions}
              onChange={(id) => { void setActiveModel(id); }} />
            {queue.filter((q) => q.status === 'QUEUED').length > 0 && (
              <button className={`composer-tag ${queueOpen ? 'on' : ''}`}
                title="连续发送的排队消息：当前轮次结束后自动继续，可展开排序/编辑"
                onClick={() => setQueueOpen(!queueOpen)}>
                <ListOrdered size={13} /> 排队 {queue.filter((q) => q.status === 'QUEUED').length}
              </button>
            )}
          </div>
          <div className="row">
            {voice === 'recording' && (
              <span className="composer-hint">正在录音 {fmtElapsed(voiceMs)}，再点一次结束</span>
            )}
            {voice === 'busy' && (
              <span className="composer-hint"><Loader2 size={11} className="spin" /> 正在转写…</span>
            )}
            {/* 发送↔停止同位切换：流式时原位变停止方块 */}
            {streaming && !stream.stopping ? (
              <button className="send-btn stop" onClick={stopTurn} title="停止本轮">
                <Square size={14} />
              </button>
            ) : (
              <button className="send-btn" onClick={send} disabled={!text.trim() || stream.stopping}
                title={streaming ? '连续发送（加入队列）' : '发送（Enter）'}>
                <Send size={15} />
              </button>
            )}
          </div>
        </div>
      </div>
      <input ref={fileRef} type="file" multiple hidden
        onChange={(e) => { void uploadFiles(e.target.files); e.target.value = ''; }} />
      <div className="composer-foot">内容由 AI 生成，请核对关键信息</div>
    </div>
  );

  const hero = (
    <div className="empty-hero">
      <div className="hero-logo"><BrandMark size={44} /></div>
      <h1>今天想做点什么？</h1>
      <p>帮你分析数据、写脚本、查资料、整理文档</p>
      <div className="suggestions">
        {SUGGESTIONS.map((s) => {
          const Icon = s.icon;
          return <button key={s.title} className="suggestion" onClick={() => setText(s.prompt)}>
            <span className="suggestion-icon"><Icon size={15} /></span>
            <span className="suggestion-text"><strong>{s.title}</strong><small>{s.desc}</small></span>
          </button>;
        })}
      </div>
    </div>
  );

  const workbenchOpen = artifactTabs.length > 0;
  return (
    <div className={`chat-wrap ${workbenchOpen ? 'has-workbench' : ''} ${workbenchOpen && artifactPanelFullscreen ? 'workbench-full' : ''}`}>
      <div className="chat-main">
      {loadingHistory ? (
        <div className="chat-scroll">
          <div className="chat-inner">
            <div className="small faint" style={{ padding: '48px 0', textAlign: 'center' }}>
              正在加载会话…
            </div>
          </div>
        </div>
      ) : isEmpty ? (
        <div className="chat-scroll empty-scroll">
          <div className="empty-stage">
            {hero}
            {composer}
          </div>
        </div>
      ) : (
        <>
          <div className="chat-scroll" ref={scrollRef} onScroll={onChatScroll} onWheel={onChatWheel}>
            <div className="chat-inner">
              {messages.map((m: HarnessMessage, idx: number) => m.role === 'USER' ? (
                <div key={m.id} className="msg-user" title={m.createTime || ''}>
                  {/* 附件是这条输入内容的一部分，收进气泡内部，不再单独悬浮一行 */}
                  <div className="msg-user-body">
                    {/* 内联资源标记还原成小标签，跟着正文排；历史消息查不到资源就显 key */}
                    {splitChipTokens(renderUserMessage(m.content), chips).map((p, i) => (
                      p.kind === 'text' ? <React.Fragment key={i}>{p.text}</React.Fragment>
                        : <span className={`inline-chip static${p.missing ? ' missing' : ''}`}
                          key={i} title={p.key}>
                          {React.createElement(CHIP_ICONS[p.chip?.source || ''] || Paperclip, { size: 11 })}
                          {p.chip?.name || p.key}
                        </span>
                    ))}
                    {(m.attachments?.length || 0) > 0 && (
                      <span className="msg-user-files">
                        {(m.attachments || []).map((a, i) => (
                          <span className="chip" key={i}><Paperclip size={11} /> {a.name}</span>
                        ))}
                      </span>
                    )}
                  </div>
                  <div className="msg-user-acts">
                    <button className="icon-btn" title="复制"
                      onClick={() => { void copyText(chipTokensToNames(m.content, chips)).then((ok) => notify(ok ? '已复制' : '复制失败')); }}>
                      <Copy size={12} /></button>
                    <button className="icon-btn" title="编辑后重发"
                      onClick={() => {
                        setText(m.content);
                        // 标记渲染成内联标签需要一次 effect，下一帧再把光标放到末尾接着改
                        requestAnimationFrame(() => {
                          const el = edRef.current;
                          if (el) placeCaretEnd(el);
                        });
                      }}>
                      <Pencil size={12} /></button>
                  </div>
                </div>
              ) : (
                <div key={m.id} className="msg-assistant">
                  <div className="msg-brand"><BrandMark size={18} /> <span>DRAGON-AI</span>
                    {m.modelName && <span className="badge">{m.modelName}</span>}
                    {m.status !== 'COMPLETED' && (m.pendingQuestions?.length
                      ? <span className="badge accent">等待答复</span>
                      : <span className="badge err">{STATUS_LABELS[m.status] || m.status}</span>)}
                  </div>
                  <Timeline segments={segmentsOf(m)} status={m.status}
                    waiting={!!m.pendingQuestions?.length}
                    durationMs={typeof m.traceSummary?.durationMs === 'number'
                      ? m.traceSummary.durationMs : undefined} />
                  <Artifacts items={m.artifacts || []} remote={mode === 'cloud'} />
                  {m.pendingQuestions?.length ? (
                    idx === messages.length - 1 && !streaming && !answeredTurns.includes(m.turnId) && (
                      <AskUserCard msgId={m.id} questions={m.pendingQuestions}
                        resumable={m.resumable}
                        onSubmitted={() => setAnsweredTurns((prev) => [...prev, m.turnId])} />
                    )
                  ) : m.error ? <ErrorCard error={m.error} status={m.status} /> : null}
                  <div className="msg-meta">
                    <UsageBar usage={m.traceSummary} fallbackTools={m.toolCalls?.length} />
                    <div className="msg-acts">
                      <button className="icon-btn" title="复制回复" onClick={() => copyMsg(m)}><Copy size={13} /></button>
                      <button className="icon-btn" title="重试上一条任务" onClick={() => retryMsg(idx)}><RotateCcw size={13} /></button>
                      <button className={`icon-btn ${feedback[m.id] === 'up' ? 'active' : ''}`} title="有帮助"
                        onClick={() => { setFeedback({ ...feedback, [m.id]: feedback[m.id] === 'up' ? undefined as any : 'up' }); notify('感谢反馈'); }}>
                        <ThumbsUp size={13} /></button>
                      <button className={`icon-btn ${feedback[m.id] === 'down' ? 'active' : ''}`} title="待改进"
                        onClick={() => { setFeedback({ ...feedback, [m.id]: feedback[m.id] === 'down' ? undefined as any : 'down' }); notify('感谢反馈，会持续改进'); }}>
                        <ThumbsDown size={13} /></button>
                      <button className="icon-btn" title={speakingId === m.id ? '停止朗读' : '朗读'}
                        onClick={() => speak(m)}>
                        {speakingId === m.id ? <VolumeX size={13} /> : <Volume2 size={13} />}</button>
                      {m.turnId && (
                        <button className="btn ghost sm" title="查看执行链路"
                          onClick={() => setTraceTurn(m.turnId)}>
                          <Route size={12} /> 链路</button>
                      )}
                    </div>
                  </div>
                </div>
              ))}

              {streaming && (
                <div className="msg-assistant streaming">
                  <div className="msg-head">
                    <span className="live-dot" />
                    <strong>{stageText}</strong>
                    <span className="trace-meta">已处理 {elapsed}s</span>
                  </div>
                  <Timeline segments={stream.segments} streaming={!stream.stopping} />
                  <Artifacts items={stream.artifacts} remote={mode === 'cloud'} />
                  {stream.error && <ErrorCard error={stream.error} status="FAILED" />}
                  <UsageBar usage={stream.usage} />
                </div>
              )}

              {showFollowups && (
                <div className="followups">
                  {FOLLOWUPS.map((f) => (
                    <button key={f.label} className="chip chip-action" onClick={() => sendMessage(f.prompt)}>
                      <ArrowUpRight size={11} /> {f.label}</button>
                  ))}
                </div>
              )}

              {approvals.map((a) => (
                <div className="approval-card" key={a.id}>
                  <div className="row-between">
                    <div className="row"><ShieldAlert size={16} /> <strong>工具权限确认</strong>
                      <span className="badge mono">{a.tool}</span></div>
                  </div>
                  <div className="mt8">{a.purpose || '智能体请求执行以下工具操作'}</div>
                  <div className="tool-details mt8">{JSON.stringify(a.arguments || {}, null, 2)}</div>
                  <div className="row mt12">
                    <button className="btn primary sm" onClick={() => decideApproval(a.id, true)}>
                      <CheckCircle2 size={13} /> 允许本次
                    </button>
                    <button className="btn danger sm" onClick={() => decideApproval(a.id, false)}>
                      <XCircle size={13} /> 拒绝
                    </button>
                    <button className="btn ghost sm" onClick={() => setPermissionMode('bypass')}>
                      全部放开（不再询问）
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>
          <div className="composer-dock">{composer}</div>
          {/* 上滚看过往内容时给个明确的回去入口，不留「下面还在动但我看不见」的悬空感 */}
          {!atBottom && (
            <button className="chat-bottom-btn" onClick={() => {
              stickRef.current = true;
              setAtBottom(true);
              scrollToBottom(true);
            }}><ChevronDown size={13} /> 回到底部</button>
          )}
        </>
      )}
      </div>
      <ArtifactWorkbench />
      {traceTurn && <TraceDrawer turnId={traceTurn} onClose={() => setTraceTurn(null)} />}
    </div>
  );
}
