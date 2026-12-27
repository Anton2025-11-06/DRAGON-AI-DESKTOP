import React, { useEffect, useRef, useState } from 'react';
import {
  X, Activity, Bot, Brain, Wrench, CircleCheck, CircleX, Loader2, ChevronRight,
  ChevronDown, Filter, Clock,
} from 'lucide-react';
import { api, type Mode } from '../api/client';
import { useAppStore, TOOL_KIND_LABELS } from '../store/useAppStore';

/**
 * 执行链路查看器：统计行的「链路」入口打开右侧抽屉，
 * 按 span 顺序展示 思考 / 模型调用 / 工具调用 的入参、结果、耗时与状态，
 * 失败项红色高亮并可一键只看失败——工具失败排查不再靠猜。
 *
 * 可选 props：
 * - mode：不传时跟随全局 local/cloud 模式；定时任务固定传 local（轮次是本地 id）。
 * - live：运行中每 1.5s 静默刷新步骤，结束后自动停在终态快照。
 */
export default function TraceDrawer({ turnId, onClose, mode: modeProp, live = false }: {
  turnId: string;
  onClose: () => void;
  mode?: Mode;
  live?: boolean;
}) {
  const { mode: globalMode } = useAppStore();
  const mode = modeProp || globalMode;
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState('');
  const [onlyFailed, setOnlyFailed] = useState(false);
  const [openIds, setOpenIds] = useState<Record<string, boolean>>({});
  const prevLive = useRef(live);

  useEffect(() => {
    let dead = false;
    setData(null);
    setError('');
    api.trace(turnId, mode)
      .then((r) => { if (!dead) setData(r); })
      .catch((e: any) => { if (!dead) setError(e?.message || '读取链路失败'); });
    return () => { dead = true; };
  }, [turnId, mode]);

  // 运行中实时刷新：静默拉取不闪烁，失败也不打扰（下一拍再试）
  useEffect(() => {
    const wasLive = prevLive.current;
    prevLive.current = live;
    if (!live) {
      // 刚从运行中转为终态：补拉一次终态快照（终态 summary 含耗时/Token）
      if (wasLive) {
        api.trace(turnId, mode).then((r) => { if (r) setData(r); }).catch(() => undefined);
      }
      return undefined;
    }
    let dead = false;
    const timer = window.setInterval(() => {
      api.trace(turnId, mode)
        .then((r) => { if (!dead && r) setData(r); })
        .catch(() => undefined);
    }, 1500);
    return () => { dead = true; window.clearInterval(timer); };
  }, [turnId, mode, live]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const steps: any[] = data?.steps || [];
  /**
   * 只展真正能代表执行过程的步骤。旧版 runtime 会把 present_* 存成 TOOL、
   * 把 ReplyEnd 存成一条没有 kind 归属的记录，链路开头/结尾因此多出几条“假工具调用”；
   * 现在 runtime 不再写，但库里还可能有旧数据，这里一并过滤。
   */
  const isRealStep = (s: any) => {
    if (!s.kind || s.kind === 'REPLY_END' || s.kind === 'PRESENT') return false;
    // 运行中的工具步骤一开始只有 started_at：也要展示，否则看不到正在执行什么
    if (s.kind === 'TOOL') return !!(s.state || s.arguments || s.result_text || s.error || s.started_at);
    return true;
  };
  const real = steps.filter(isRealStep);
  // 只有真执行过东西的行才谈得上失败：曾经 finished_reason 被存进 state，
  // 于是「stop」被判成失败红色高亮，失败数与「只看失败」跟着全是假的
  const failed = (s: any) => (s.kind === 'TOOL' || s.kind === 'MODEL')
    && !!s.state && String(s.state).toLowerCase() !== 'success'
    && String(s.state).toLowerCase() !== 'completed';
  const shown = onlyFailed
    ? real.filter((s) => failed(s))
    : real;
  const failedCount = real.filter((s) => failed(s)).length;
  const summary = data?.summary || {};
  // 汇总与 span 口径对齐：summary 漏计时用步骤实数兜底
  const toolCount = summary.toolCalls || real.filter((s) => s.kind === 'TOOL').length;
  const modelCount = summary.modelCalls || real.filter((s) => s.kind === 'MODEL').length;

  const kindIcon = (s: any) => {
    if (s.kind === 'THINKING') return <Brain size={13} className="trace-ic think" />;
    if (s.kind === 'MODEL') return <Activity size={13} className="trace-ic model" />;
    if (s.kind === 'AGENT') return <Bot size={13} className="trace-ic" />;
    return <Wrench size={13} className="trace-ic tool" />;
  };
  const title = (s: any) => {
    if (s.kind === 'THINKING') return '深度思考';
    if (s.kind === 'MODEL') return `模型调用 · ${s.model_name || ''}`;
    if (s.kind === 'AGENT') return `智能体 · ${s.agent_label || s.agent || ''}`;
    return s.tool_label || TOOL_KIND_LABELS[s.tool] || s.tool || '工具调用';
  };

  return (
    <aside className="trace-dock">
      <div className="artifact-dock-head">
        <div className="artifact-dock-title">
          <Activity size={14} />
          <strong>执行链路</strong>
          {live && <span className="badge wait" style={{ marginLeft: 6 }}>
            <Loader2 size={10} className="spin" /> 运行中 · 实时
          </span>}
        </div>
        <div className="row">
          <button className={`btn sm ${onlyFailed ? 'primary' : ''}`}
            onClick={() => setOnlyFailed(!onlyFailed)}>
            <Filter size={12} /> 只看失败 {failedCount ? `(${failedCount})` : ''}
          </button>
          <button className="icon-btn" title="关闭（Esc）" onClick={onClose}><X size={15} /></button>
        </div>
      </div>
      <div className="trace-summary">
        <span><Clock size={11} /> 耗时 {live && !summary.durationMs ? '进行中' : `${((summary.durationMs || 0) / 1000).toFixed(1)}s`}</span>
        <span>模型 {modelCount}</span>
        <span>工具 {toolCount}</span>
        <span>Token 输入 {(summary.inputTokens ?? 0).toLocaleString()} · 输出 {(summary.outputTokens ?? 0).toLocaleString()}</span>
        {Array.isArray(summary.memoryFiles) && summary.memoryFiles.length > 0 && (
          <span title={`本轮写入/更新的记忆文件：${summary.memoryFiles.join('、')}`}>
            长期记忆 +{summary.memoryFiles.length}
          </span>
        )}
        {failedCount > 0 && <span className="err">失败 {failedCount}</span>}
      </div>
      <div className="trace-body">
        {error && <div className="artifact-note err">{error}</div>}
        {!data && !error && (
          <div className="artifact-note"><Loader2 size={14} className="spin" /> 正在读取链路…</div>
        )}
        {data && shown.length === 0 && (
          <div className="small faint" style={{ padding: 16, textAlign: 'center' }}>
            {onlyFailed ? '没有失败的步骤' : '本轮没有记录到链路步骤'}
          </div>
        )}
        {shown.map((s, i) => {
          const id = s.span_id || String(i);
          const open = !!openIds[id];
          const body = s.kind === 'THINKING' ? s.thinking
            : (s.result_text || s.error || '');
          return (
            <div key={id} className={`trace-step ${failed(s) ? 'failed' : ''}`}>
              <div className="trace-step-head"
                onClick={() => setOpenIds({ ...openIds, [id]: !open })}>
                {kindIcon(s)}
                <span className="trace-step-title">{title(s)}</span>
                {s.iteration != null && <span className="trace-meta">#{s.iteration}</span>}
                {s.duration_ms != null && <span className="trace-meta">{s.duration_ms}ms</span>}
                {s.state ? (failed(s)
                  ? <CircleX size={13} className="err" />
                  : <CircleCheck size={13} style={{ color: 'var(--green)' }} />)
                  : (live && (s.kind === 'TOOL' || s.kind === 'MODEL')
                    ? <Loader2 size={12} className="spin" /> : null)}
                {(body || s.arguments) && (open ? <ChevronDown size={12} /> : <ChevronRight size={12} />)}
              </div>
              {open && (
                <div className="trace-step-body">
                  {s.arguments && <>
                    <div className="tl-detail-label">调用入参</div>
                    <pre>{s.arguments}</pre>
                  </>}
                  {s.kind === 'THINKING' && s.thinking && <>
                    <div className="tl-detail-label">思考内容</div>
                    <pre>{String(s.thinking).slice(0, 4000)}</pre>
                  </>}
                  {s.result_text && <>
                    <div className="tl-detail-label">执行结果{s.state ? ` · ${s.state}` : ''}</div>
                    <pre>{String(s.result_text).slice(0, 4000)}</pre>
                  </>}
                  {s.error && <>
                    <div className="tl-detail-label err">错误</div>
                    <pre className="err">{s.error}</pre>
                  </>}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </aside>
  );
}