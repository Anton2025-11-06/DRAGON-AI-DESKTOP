import React, { useEffect, useState } from 'react';
import {
  Clock, Plus, Play, Trash2, RefreshCw, Loader2, Inbox, Pencil, Square,
  CheckCircle2, XCircle, Ban,
} from 'lucide-react';
import { api } from '../api/client';
import { useAppStore } from '../store/useAppStore';
import TraceDrawer from '../components/TraceDrawer';

const PRESETS = [
  { label: '每 30 分钟', value: 'every:30m' },
  { label: '每 2 小时', value: 'every:2h' },
  { label: '每天 09:00', value: 'daily:09:00' },
  { label: '每天 18:00', value: 'daily:18:00' },
  { label: '每整点 (cron)', value: '0 * * * *' },
  { label: '工作日 09:30 (cron)', value: '30 9 * * 1,2,3,4,5' },
];

const EMPTY = { name: '', prompt: '', cron: 'every:2h', enabled: true, mode: 'local' };

/** 冷启动模板：点一下预填表单，不用对着空表单发呆 */
const TASK_TEMPLATES = [
  { name: '每日晨报', prompt: '整理今天的工作重点：读取工作区 output 目录最新报告，结合昨日遗留事项，输出一份晨报要点。', cron: 'daily:09:00' },
  { name: '每周周报', prompt: '汇总本周工作区产出与任务记录，整理成周报：本周完成、关键成果、风险、下周计划。', cron: '30 17 * * 5' },
  { name: '磁盘清理提醒', prompt: '检查工作区 tmp 目录超过 7 天的临时文件，列出可清理清单并给出总大小，不要直接删除。', cron: 'daily:18:00' },
  { name: '知识库巡检', prompt: '检索云端知识库最近更新的文档，总结新增要点并标注来源。', cron: 'every:6h' },
  { name: '竞品动态追踪', prompt: '检索知识库中与竞品相关的资料，整理最近的变化与值得关注的动作。', cron: '0 10 * * 1' },
  { name: '定时提醒', prompt: '提醒我：该站起来活动一下了，顺便回顾今天还没完成的任务清单。', cron: 'every:2h' },
];

const WEEKDAYS = ['一', '二', '三', '四', '五', '六', '日'];

/** 运行记录状态 → 中文徽章与图标 */
const RUN_STATUS: Record<string, { label: string; cls: string }> = {
  RUNNING: { label: '运行中', cls: 'wait' },
  COMPLETED: { label: '已完成', cls: 'ok' },
  FAILED: { label: '失败', cls: 'err' },
  INTERRUPTED: { label: '已中止', cls: '' },
};

function runIcon(status: string) {
  if (status === 'RUNNING') return <Loader2 size={12} className="spin" style={{ color: 'var(--accent)' }} />;
  if (status === 'COMPLETED') return <CheckCircle2 size={12} style={{ color: 'var(--green)' }} />;
  if (status === 'INTERRUPTED') return <Ban size={12} style={{ color: 'var(--text-faint)' }} />;
  return <XCircle size={12} style={{ color: 'var(--red)' }} />;
}

/** 从 cron 串反解出可视化控件状态 */
function parseCron(cron: string): { freq: string; every: string; time: string; days: number[] } {
  const c = (cron || '').trim();
  if (c.startsWith('every:')) return { freq: 'every', every: c.slice(6), time: '09:00', days: [] };
  if (c.startsWith('daily:')) return { freq: 'daily', every: '2h', time: c.slice(6), days: [] };
  const p = c.split(/\s+/);
  if (p.length === 5 && p[0].match(/^\d+$/) && p[1].match(/^\d+$/) && p[2] === '*' && p[3] === '*' && p[4] !== '*') {
    return { freq: 'weekly', every: '2h',
      time: `${p[1].padStart(2, '0')}:${p[0].padStart(2, '0')}`,
      days: p[4].split(',').map((x) => Number(x)).filter((x) => x >= 1 && x <= 7) };
  }
  return { freq: 'cron', every: '2h', time: '09:00', days: [] };
}

export default function TasksView() {
  const { notify, askConfirm } = useAppStore();
  const [items, setItems] = useState<any[]>([]);
  const [form, setForm] = useState<any>({ ...EMPTY });
  const [runs, setRuns] = useState<any[]>([]);
  // 记录面板归属的任务：删除任务时联动收起，避免孤儿记录
  const [runsTask, setRunsTask] = useState<any | null>(null);
  // 正在查看执行明细的运行记录：运行中实时刷新，结束后停在终态快照
  const [traceRun, setTraceRun] = useState<{
    runId: number; turnId: string; taskName: string; status: string;
  } | null>(null);
  const parsed = parseCron(form.cron);
  const setBuilder = (patch: Partial<{ freq: string; every: string; time: string; days: number[] }>) => {
    const next = { ...parsed, ...patch };
    let cron = form.cron;
    if (next.freq === 'every') cron = `every:${next.every}`;
    else if (next.freq === 'daily') cron = `daily:${next.time}`;
    else if (next.freq === 'weekly') {
      const [h, m] = next.time.split(':');
      cron = `${Number(m)} ${Number(h)} * * ${next.days.length ? next.days.join(',') : '1'}`;
    }
    setForm({ ...form, cron });
  };

  const load = async (silent = false) => {
    try { const res = await api.tasks(); setItems(res.items || []); }
    catch (e: any) { if (!silent) notify(e.message); }
  };
  useEffect(() => { void load(); }, []);

  const refreshRuns = async (taskId: number, silent = false) => {
    try {
      const r = await api.taskRuns(taskId);
      const list: any[] = r.items || [];
      setRuns(list);
      // 明细抽屉里的记录状态跟着运行记录走：终态后停止实时轮询链路
      setTraceRun((cur) => {
        if (!cur) return cur;
        const hit = list.find((x) => x.id === cur.runId);
        return hit && hit.status !== cur.status
          ? { ...cur, status: hit.status, turnId: hit.turn_id || cur.turnId }
          : cur;
      });
    } catch (e: any) { if (!silent) notify(e.message); }
  };

  // 有任务在运行就 2s 轮询：任务列表（runningRun 状态）+ 展开的运行记录面板
  const anyRunning = items.some((t) => !!t.runningRun);
  useEffect(() => {
    if (!anyRunning) return undefined;
    const timer = window.setInterval(() => {
      void load(true);
      if (runsTask) void refreshRuns(runsTask.id, true);
    }, 2000);
    return () => window.clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [anyRunning, runsTask?.id]);

  const save = async () => {
    if (!form.name?.trim()) { notify('请填写任务名称'); return; }
    if (!form.prompt?.trim()) { notify('请填写执行提示词'); return; }
    const editing = !!form.id;
    const editedId = form.id;
    try {
      await api.saveTask(form);
      setForm({ ...EMPTY });
      notify(editing ? '定时任务已更新，新规则立即生效' : '定时任务已保存，调度器自动按规则触发');
      void load();
      if (editing && runsTask?.id === editedId) void refreshRuns(editedId, true);
    } catch (e: any) { notify(e.message); }
  };

  const startEdit = (t: any) => {
    setForm({
      id: t.id, name: t.name || '', prompt: t.prompt || '', cron: t.cron || 'every:2h',
      enabled: !!t.enabled, mode: t.mode || 'local',
      // 保留表单未展示的字段：保存时不丢模型/挂载/编排/权限配置
      modelId: t.model_id ?? undefined, mounts: t.mounts || {},
      orchMode: t.orch_mode || 'single', orchConfigId: t.orch_config_id ?? undefined,
      permissionMode: t.permission_mode || 'bypass',
    });
  };

  const runNow = async (t: any) => {
    if (t.runningRun) return;
    try {
      await api.runTaskNow(t.id);
      notify(`「${t.name}」已开始执行，可在记录里查看执行明细`);
      void load(true);
      if (runsTask?.id === t.id) void refreshRuns(t.id, true);
    } catch (e: any) { notify(`触发失败：${e.message}`); }
  };

  const stopRun = async (t: any) => {
    try {
      await api.stopTask(t.id);
      notify(`已请求停止「${t.name}」，等待当前步骤收尾…`);
      void load(true);
      if (runsTask?.id === t.id) void refreshRuns(t.id, true);
    } catch (e: any) { notify(`停止失败：${e.message}`); }
  };

  const openTrace = (t: any, r: any) => {
    if (!r?.turn_id) { notify('执行尚未生成轮次，稍候再试'); return; }
    setTraceRun({ runId: r.id, turnId: r.turn_id, taskName: t.name, status: r.status });
  };

  const remove = (t: any) => {
    askConfirm({
      title: '删除定时任务',
      message: `将删除「${t.name}」，后续调度立即停止，历史运行记录一并清除。`,
      confirmLabel: '删除', danger: true,
      onConfirm: async () => {
        await api.deleteTask(t.id);
        if (runsTask?.id === t.id) { setRuns([]); setRunsTask(null); setTraceRun(null); }
        if (form.id === t.id) setForm({ ...EMPTY });
        void load();
      },
    });
  };

  const showRuns = async (t: any) => {
    setRunsTask(t);
    setRuns([]);
    setTraceRun(null);
    await refreshRuns(t.id);
  };

  return (
    <div className="page"><div className="page-narrow">
      <div className="row-between" style={{ marginBottom: 14 }}>
        <div>
          <div className="small muted"><span className="badge local">桌面端独有能力</span> 按间隔 / 每天定点 / cron 触发本地智能体执行任务，每次运行自动生成会话与执行记录。</div>
        </div>
        <button className="btn" onClick={() => load()}><RefreshCw size={14} /> 刷新</button>
      </div>
      <div className="grid" style={{ gridTemplateColumns: '1fr 380px' }}>
        <div className="card">
          <strong><Clock size={15} /> 任务列表 ({items.length})</strong>
          {items.length === 0 && <div style={{ padding: '10px 0' }}>
            <div className="muted small" style={{ textAlign: 'center', marginBottom: 10 }}>
              <div style={{ opacity: .55, marginBottom: 6 }}><Inbox size={22} /></div>
              暂无定时任务：从下面模板开始，或在右侧自定义
            </div>
            <div className="grid grid-3 task-tpls">
              {TASK_TEMPLATES.map((t) => (
                <button key={t.name} className="card tpl-card" onClick={() => {
                  setForm({ ...EMPTY, name: t.name, prompt: t.prompt, cron: t.cron });
                  notify(`已预填「${t.name}」，确认后保存`);
                }}>
                  <div style={{ fontWeight: 600, marginBottom: 4 }}>{t.name}</div>
                  <div className="small faint clamp2">{t.prompt}</div>
                  <div className="small faint mono mt8">{t.cron}</div>
                </button>
              ))}
            </div>
          </div>}
          {items.map((t) => {
            const running = t.runningRun;
            return (
              <div className="option-row mt8" key={t.id} style={{ alignItems: 'flex-start' }}>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontWeight: 600 }}>{t.name}
                    <span className={`badge ${t.enabled ? 'ok' : ''}`} style={{ marginLeft: 8 }}>
                      {t.enabled ? '启用' : '停用'}</span>
                    {running && <span className="badge wait" style={{ marginLeft: 6 }}>
                      <Loader2 size={10} className="spin" /> 运行中</span>}
                    {form.id === t.id && <span className="badge" style={{ marginLeft: 6 }}>编辑中</span>}
                  </div>
                  <div className="small faint mono" style={{ marginTop: 3 }}>{t.cron}</div>
                  <div className="small muted clamp2" style={{ marginTop: 3 }} title={t.prompt}>{t.prompt}</div>
                  <div className="small faint" style={{ marginTop: 3 }}>
                    {t.enabled ? `下次：${t.next_run_at || '—'}` : '已暂停，不再触发'} · 上次：{t.last_run_at || '—'}
                  </div>
                </div>
                {running ? (
                  <>
                    <button className="btn sm danger" onClick={() => stopRun(t)}>
                      <Square size={11} /> 停止运行
                    </button>
                    <button className="btn sm" disabled={!running.turn_id}
                      title={running.turn_id ? '查看本次执行明细（运行中实时刷新）' : '执行启动中，稍候可查看'}
                      onClick={() => openTrace(t, running)}>明细</button>
                  </>
                ) : (
                  <button className="btn sm" onClick={() => runNow(t)}>
                    <Play size={12} /> 立即执行
                  </button>
                )}
                <button className="btn sm" onClick={async () => {
                  try { await api.toggleTask(t.id, !t.enabled); void load(); }
                  catch (e: any) { notify(e.message); }
                }}>{t.enabled ? '停用' : '启用'}</button>
                <button className="icon-btn" title="编辑任务" onClick={() => startEdit(t)}><Pencil size={13} /></button>
                <button className="icon-btn" title="删除任务" onClick={() => remove(t)}><Trash2 size={13} /></button>
                <button className="btn sm ghost" onClick={() => showRuns(t)}>记录</button>
              </div>
            );
          })}
          {runsTask && <div className="card mt12" style={{ background: 'var(--bg-2)' }}>
            <div className="row-between"><strong>「{runsTask.name}」最近运行记录</strong>
              <button className="btn ghost sm" onClick={() => { setRuns([]); setRunsTask(null); setTraceRun(null); }}>收起</button></div>
            {runs.length === 0 && <div className="small faint" style={{ padding: '10px 0' }}>
              暂无运行记录，点「立即执行」试跑一次
            </div>}
            {runs.map((r) => {
              const meta = RUN_STATUS[r.status] || { label: r.status, cls: '' };
              return (
                <div className="row small mt8" key={r.id} style={{ flexWrap: 'wrap' }}>
                  {runIcon(r.status)}
                  <span>{r.started_at}</span>
                  <span className={`badge ${meta.cls}`}>{meta.label}</span>
                  {r.status === 'RUNNING' && <span className="faint">正在执行…</span>}
                  {r.finished_at && r.status !== 'RUNNING' && <span className="faint">结束于 {r.finished_at}</span>}
                  {r.error && <span className="faint" title={r.error}
                    style={{ maxWidth: 240, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{r.error}</span>}
                  <span className="row" style={{ gap: 6, marginLeft: 'auto' }}>
                    {r.status === 'RUNNING' && (
                      <button className="btn sm danger" onClick={() => stopRun(runsTask)}>
                        <Square size={11} /> 停止
                      </button>
                    )}
                    <button className="btn sm ghost" disabled={!r.turn_id}
                      title={r.turn_id ? '查看本次执行明细' : '执行尚未生成轮次，稍候再试'}
                      onClick={() => openTrace(runsTask, r)}>执行明细</button>
                  </span>
                </div>
              );
            })}
          </div>}
        </div>
        <div className="card">
          <strong>{form.id ? <><Pencil size={15} /> 编辑定时任务</> : <><Plus size={15} /> 新建定时任务</>}</strong>
          {form.id && <div className="small faint" style={{ marginTop: 6 }}>
            正在编辑 #{form.id} 号任务「{form.name || ''}」，保存后调度规则立即更新
          </div>}
          <div className="col mt12">
            <div className="field"><label>任务名称</label>
              <input className="input" value={form.name} placeholder="如 每日晨报整理" onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
            <div className="field"><label>执行提示词</label>
              <textarea className="textarea" value={form.prompt} placeholder="到点后让智能体做什么？"
                onChange={(e) => setForm({ ...form, prompt: e.target.value })} /></div>
            <div className="field"><label>定时规则</label>
              <div className="row cron-builder">
                <div className="mode-switch">
                  {[['every', '按间隔'], ['daily', '每天'], ['weekly', '每周'], ['cron', '高级']].map(([k, label]) => (
                    <button key={k} className={parsed.freq === k ? 'active' : ''}
                      onClick={() => setBuilder({ freq: k })}>{label}</button>
                  ))}
                </div>
                {parsed.freq === 'every' && (
                  <div className="row" style={{ gap: 4, flexWrap: 'wrap' }}>
                    {['30m', '1h', '2h', '6h', '12h'].map((v) => (
                      <button key={v} className={`chip chip-action ${parsed.every === v ? 'chip-on' : ''}`}
                        onClick={() => setBuilder({ every: v })}>
                        {v === '30m' ? '30 分钟' : v === '1h' ? '1 小时' : v === '2h' ? '2 小时' : v === '6h' ? '6 小时' : '12 小时'}
                      </button>
                    ))}
                  </div>
                )}
                {(parsed.freq === 'daily' || parsed.freq === 'weekly') && (
                  <input className="input" type="time" style={{ width: 110 }} value={parsed.time}
                    onChange={(e) => setBuilder({ time: e.target.value || '09:00' })} />
                )}
              </div>
              {parsed.freq === 'weekly' && (
                <div className="row mt8" style={{ gap: 4 }}>
                  {WEEKDAYS.map((w, i) => (
                    <button key={w} className={`chip chip-action ${parsed.days.includes(i + 1) ? 'chip-on' : ''}`}
                      onClick={() => setBuilder({
                        days: parsed.days.includes(i + 1)
                          ? parsed.days.filter((x) => x !== i + 1) : [...parsed.days, i + 1].sort(),
                      })}>周{w}</button>
                  ))}
                </div>
              )}
              {parsed.freq === 'cron' && (
                <input className="input mono mt8" value={form.cron} onChange={(e) => setForm({ ...form, cron: e.target.value })}
                  placeholder="分 时 日 月 周，如 0 * * * *" />
              )}
              <div className="small faint mt8">当前规则：<span className="mono">{form.cron}</span></div>
            </div>
            <div className="row" style={{ flexWrap: 'wrap' }}>
              {PRESETS.map((p) => (
                <button key={p.value} className={`chip chip-action ${form.cron === p.value ? 'chip-on' : ''}`}
                  onClick={() => setForm({ ...form, cron: p.value })}>{p.label}</button>
              ))}
            </div>
            <label className="row small muted"><input type="checkbox" checked={form.enabled}
              onChange={(e) => setForm({ ...form, enabled: e.target.checked })} /> 保存后立即启用</label>
            <div className="row" style={{ gap: 8 }}>
              <button className="btn primary" onClick={save}>{form.id ? '保存修改' : '保存任务'}</button>
              {form.id && <button className="btn" onClick={() => setForm({ ...EMPTY })}>取消编辑</button>}
            </div>
          </div>
        </div>
      </div>
    </div>
      {traceRun && (
        <TraceDrawer turnId={traceRun.turnId} mode="local" live={traceRun.status === 'RUNNING'}
          onClose={() => setTraceRun(null)} />
      )}
    </div>
  );
}
