import React, { useEffect, useState } from 'react';
import { Bot, Plus, Save, UploadCloud, Download, Trash2, MessageSquare, Users, ListOrdered, Target, User, Blocks, BookOpen, Plug, Wrench, LayoutTemplate, X, Check } from 'lucide-react';
import { api, type OrchMode } from '../api/client';
import { useAppStore } from '../store/useAppStore';

const MODES: { key: OrchMode; label: string; icon: any }[] = [
  { key: 'single', label: '单智能体', icon: User },
  { key: 'team', label: '团队', icon: Users },
  { key: 'goal', label: '目标', icon: Target },
  { key: 'sop', label: 'SOP', icon: ListOrdered },
];

function blankRole() {
  return { name: '', description: '', systemPrompt: '', mounts: { modelId: null, skillIds: [], kbIds: [], mcpIds: [], toolIds: [] } };
}
function blankConfig(mode: OrchMode) {
  const base = { name: '', purpose: '', status: true };
  if (mode === 'single') return { ...base, systemPrompt: '', mounts: { modelId: null, skillIds: [], kbIds: [], mcpIds: [], toolIds: [] } };
  if (mode === 'team') return { ...base, leader: blankRole(), members: [blankRole()], reset_members: true };
  if (mode === 'goal') return { ...base, executor: blankRole(), verifier: blankRole(), maxIters: 10, maxRetries: 3 };
  return { ...base, steps: [{ subject: '步骤1', description: '', maxAttempts: 3, executor: blankRole(), verifier: null }] };
}

/** 列表行摘要：从已拉取的完整 config 里提炼一句规模信息，证明同步没丢字段 */
function orchSummary(r: any): string {
  const c = r.config || {};
  if (r.mode === 'team') {
    const n = (c.members || []).length;
    return `${c.leader?.name || '未命名队长'} + ${n} 成员`;
  }
  if (r.mode === 'goal') return `${c.executor?.name || '执行者'} · 最多${c.maxIters || 10}轮`;
  if (r.mode === 'sop') return `${(c.steps || []).length} 个节点`;
  return c.systemPrompt ? '已配置提示词' : '';
}

function RoleEditor({ role, onChange, title }: { role: any; onChange: (r: any) => void; title: string }) {
  return (
    <div className="card" style={{ padding: 10, marginBottom: 8 }}>
      <div style={{ fontWeight: 600, marginBottom: 8 }}>{title}</div>
      <div className="grid grid-2">
        <div className="field"><label>角色名称</label>
          <input className="input" value={role.name || ''} placeholder="如 数据分析师"
            onChange={(e) => onChange({ ...role, name: e.target.value })} /></div>
        <div className="field"><label>职责描述（分派依据）</label>
          <input className="input" value={role.description || ''} placeholder="负责什么、交付什么"
            onChange={(e) => onChange({ ...role, description: e.target.value })} /></div>
      </div>
      <div className="field mt8"><label>系统提示词</label>
        <textarea className="textarea" value={role.systemPrompt || ''} placeholder="定义角色的工作方式、约束与输出标准"
          onChange={(e) => onChange({ ...role, systemPrompt: e.target.value })} /></div>
      <MountsEditor compact mounts={role.mounts}
        onChange={(m) => onChange({ ...role, mounts: { ...(role.mounts || {}), ...m } })} />
    </div>
  );
}

/** 挂载编辑：MCP / 技能 / 知识库 / 工具 四类候选勾选，不再只有模型 */
function MountsEditor({ mounts, onChange, compact }: {
  mounts: any; onChange: (m: any) => void; compact?: boolean;
}) {
  const [opts, setOpts] = useState<Record<string, any[]>>({});
  useEffect(() => {
    let dead = false;
    void Promise.all(['mcp', 'skill', 'kb', 'tool'].map((k) =>
      api.options(k, 'local').then((r) => [k, r.items || []] as const).catch(() => [k, []] as const)))
      .then((entries) => { if (!dead) setOpts(Object.fromEntries(entries)); });
    return () => { dead = true; };
  }, []);
  const m = mounts || {};
  const groups = [
    { key: 'mcpIds', kind: 'mcp', label: '连接器 / MCP', icon: Plug },
    { key: 'skillIds', kind: 'skill', label: '技能', icon: Blocks },
    { key: 'kbIds', kind: 'kb', label: '知识库', icon: BookOpen },
    { key: 'toolIds', kind: 'tool', label: '平台工具', icon: Wrench },
  ];
  const toggle = (key: string, id: number) => {
    const cur: number[] = m[key] || [];
    onChange({ ...m, [key]: cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id] });
  };
  return (
    <div className={`mounts-editor ${compact ? 'compact' : ''}`}>
      {groups.map((g) => {
        const list = opts[g.kind] || [];
        const sel: number[] = m[g.key] || [];
        return (
          <div key={g.key} className="mounts-group">
            <div className="mounts-label"><g.icon size={12} /> {g.label}
              <span className="small faint">{sel.length ? `已选 ${sel.length}` : '未挂载'}</span></div>
            <div className="mounts-chips">
              {list.length === 0 && <span className="small faint">暂无可选项</span>}
              {list.map((it: any) => (
                <button key={it.id} className={`chip chip-action ${sel.includes(it.id) ? 'chip-on' : ''}`}
                  title={it.description || it.name}
                  onClick={() => toggle(g.key, it.id)}>
                  {sel.includes(it.id) && <Check size={10} />}{it.name}
                </button>
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}

/** 模板库：冷启动不用手写提示词，一键克隆再编辑 */
const TEMPLATES = [
  { name: '周报助手', purpose: '把会议记录与工作条目整理成结构化周报',
    systemPrompt: '你是周报整理专家。把用户提供的会议记录/工作条目整理成周报：本周完成、关键成果（带数据）、风险与卡点、下周计划。结论先行，条目化，不编造未提供的事实。' },
  { name: '数据分析师', purpose: '读取 CSV/Excel 产出统计与可视化报告',
    systemPrompt: '你是数据分析师。先读数据说明结构，再给关键统计与一张可视化图表；脚本写到工作区并实际运行验证；报告放 output 目录并登记交付。Windows 环境：长代码写脚本文件再跑，不用 python -c 长串。' },
  { name: '代码审查员', purpose: '审查工作区脚本的质量与 Windows 兼容性',
    systemPrompt: '你是代码审查员。逐文件指出 bug、边界问题与 Windows 兼容隐患（路径/引号/Unix 命令），给出修改建议与优先级；不顺手重构未被要求的部分。' },
  { name: '知识库问答', purpose: '挂载知识库检索并标注来源回答',
    systemPrompt: '你是知识库问答助手。优先用 kb_search 检索挂载的知识库，回答标注来源文档与切片；检索不到时明说，不编造。' },
];

export default function AgentsView() {
  const { notify, addChip, setView, askConfirm } = useAppStore();
  const [mode, setMode] = useState<OrchMode>('single');
  const [items, setItems] = useState<any[]>([]);
  const [selected, setSelected] = useState<any>(null);
  const [cfg, setCfg] = useState<any>(blankConfig('single'));
  const [models, setModels] = useState<any[]>([]);
  const [tplOn, setTplOn] = useState(false);

  const load = async () => {
    try {
      const [a, m] = await Promise.all([api.orchAgents(), api.models()]);
      setItems((a.items || []).filter((r: any) => r.mode === mode));
      setModels(m.items || []);
    } catch (e: any) { notify(e.message); }
  };
  useEffect(() => { load(); }, [mode]);

  const select = (r: any) => {
    setSelected(r);
    setCfg({ ...blankConfig(r.mode), ...r.config, name: r.name, purpose: r.purpose });
  };
  const createNew = () => {
    setSelected(null);
    setCfg(blankConfig(mode));
  };
  const save = async () => {
    if (!cfg.name?.trim()) { notify('请填写智能体名称'); return; }
    try {
      const res = await api.saveOrchAgent({
        id: selected?.id, mode, name: cfg.name, purpose: cfg.purpose,
        status: cfg.status !== false, config: cfg,
      });
      setSelected(res);
      notify('编排配置已保存到本地 SQLite');
      load();
    } catch (e: any) { notify(e.message); }
  };
  const pushCloud = async () => {
    if (!selected?.id) { notify('请先保存编排配置'); return; }
    try {
      const r = await api.pushOrchAgent(selected.id);
      notify(`已同步到云端 #${r.cloudId}，同账号在云端立即可见`);
      load();
    } catch (e: any) { notify(`同步失败：${e.message}`); }
  };
  const pullCloud = async () => {
    try {
      const r = await api.pullOrchAgents(['single', 'team', 'goal', 'sop']);
      const skipped = r.skipped ? `，${r.skipped} 条详情获取失败已跳过` : '';
      notify(`已从云端拉取 ${r.pulled} 条编排${skipped}（含完整提示词/成员配置），切标签页即可查看`);
      load();
    } catch (e: any) { notify(`拉取失败：${e.message}`); }
  };
  const useInChat = () => {
    if (!selected) { notify('请先保存'); return; }
    // 一轮只跟一个智能体说话：旧的连输入框里的内联标签一起摘掉，再挂新的
    useAppStore.getState().chips
      .filter((c) => c.source === 'agent')
      .forEach((c) => useAppStore.getState().removeChipFromDraft(c.key));
    // 走 addChip 而不是只写 chips：资源作为内联标签落进输入文本，前后能接着写字、退格整块删
    addChip({ key: `agent:${mode}:${selected.id}`, name: selected.name,
      source: 'agent', id: selected.id, mode });
    setView('chat');
    notify(`已将「${selected.name}」放进对话输入框，可直接编辑或删除`);
  };
  const remove = async (id: number) => {
    const target = items.find((r) => r.id === id);
    askConfirm({
      title: '删除编排配置',
      message: `将删除「${target?.name || id}」及其提示词/成员配置，不可恢复；已同步云端的副本不受影响。`,
      confirmLabel: '删除', danger: true,
      onConfirm: async () => {
        await api.deleteOrchAgent(id);
        if (selected?.id === id) createNew();
        load();
      },
    });
  };

  return (
    <div className="page page-fixed"><div className="page-narrow fixed-col">
      <div className="row-between" style={{ marginBottom: 14 }}>
        <div>
          <div className="small muted">单 / 团队 / 目标 / SOP 四模式：桌面端创建后同步到云端共享；云端创建的智能体拉到桌面端即可用本地运行时执行。</div>
        </div>
        <div className="row">
          <button className="btn" onClick={() => setTplOn(true)}><LayoutTemplate size={14} /> 模板库</button>
          <button className="btn" onClick={pullCloud}><Download size={14} /> 从云端拉取</button>
          <button className="btn primary" onClick={createNew}><Plus size={14} /> 新建编排</button>
        </div>
      </div>
      <div className="tabs sticky-tabs">
        {MODES.map((m) => <button key={m.key} className={`tab ${mode === m.key ? 'active' : ''}`}
          onClick={() => { setMode(m.key); setSelected(null); setCfg(blankConfig(m.key)); }}>
          <m.icon size={13} style={{ verticalAlign: -2, marginRight: 5 }} />{m.label}
        </button>)}
      </div>

      <div className="split">
        <div className="list-panel">
          <div className="small faint" style={{ padding: '4px 6px 8px' }}>{MODES.find((m) => m.key === mode)?.label}列表 ({items.length})</div>
          {items.map((r) => (
            <div className={`option-row ${selected?.id === r.id ? 'selected' : ''}`}
              key={r.id} onClick={() => select(r)} style={{ padding: 8 }}>
              <Bot size={14} className="muted" />
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{r.name}</div>
                {r.purpose && <div className="small faint" style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{r.purpose}</div>}
                <div className="row" style={{ gap: 6, marginTop: 2 }}>
                  <span className="badge" style={{ fontSize: 11 }}>
                    {r.sync_state === 'synced' ? '已同步云端' :
                      r.sync_state === 'cloud' ? `来自云端 #${r.cloud_id}` : '仅本地'}
                  </span>
                  {orchSummary(r) && <span className="small faint">{orchSummary(r)}</span>}
                </div>
              </div>
              <button className="icon-btn" onClick={(e) => { e.stopPropagation(); remove(r.id); }}><Trash2 size={12} /></button>
            </div>
          ))}
          {items.length === 0 && <div className="small faint" style={{ padding: 12, textAlign: 'center' }}>
            <div style={{ opacity: .6, marginBottom: 4 }}><Bot size={22} /></div>
            暂无配置，点右上角新建或从云端拉取
          </div>}
        </div>

        <div className="card">
          <div className="row-between" style={{ marginBottom: 12 }}>
            <strong>{selected ? `编辑：${selected.name}` : `新建${MODES.find((m) => m.key === mode)?.label}`}</strong>
            <div className="row">
              {selected && <button className="btn sm" onClick={useInChat}><MessageSquare size={12} /> 去对话使用</button>}
              {selected && <button className="btn sm" onClick={pushCloud}><UploadCloud size={12} /> 同步云端</button>}
              <button className="btn primary sm" onClick={save}><Save size={12} /> 保存</button>
            </div>
          </div>
          <div className="grid grid-2">
            <div className="field"><label>名称</label>
              <input className="input" value={cfg.name || ''} onChange={(e) => setCfg({ ...cfg, name: e.target.value })} /></div>
            <div className="field"><label>用途</label>
              <input className="input" value={cfg.purpose || ''} onChange={(e) => setCfg({ ...cfg, purpose: e.target.value })} /></div>
          </div>

          {mode === 'single' && <div className="mt12">
            <div className="field"><label>系统提示词</label>
              <textarea className="textarea" style={{ minHeight: 160 }} value={cfg.systemPrompt || ''}
                onChange={(e) => setCfg({ ...cfg, systemPrompt: e.target.value })} /></div>
            <div className="field mt12"><label>默认模型</label>
              <select className="select" value={cfg.mounts?.modelId || ''}
                onChange={(e) => setCfg({ ...cfg, mounts: { ...cfg.mounts, modelId: Number(e.target.value) || null } })}>
                <option value="">跟随对话选择</option>
                {models.map((m) => <option key={m.id} value={m.id}>{m.name}{m.modelName && m.modelName !== m.name ? ` (${m.modelName})` : ''}</option>)}
              </select></div>
            <div className="field mt12"><label>挂载能力（连接器 / 技能 / 知识库 / 工具）</label>
              <MountsEditor mounts={cfg.mounts}
                onChange={(m) => setCfg({ ...cfg, mounts: { ...cfg.mounts, ...m } })} /></div>
          </div>}

          {mode === 'team' && <div className="mt12">
            <RoleEditor title="队长（主智能体）" role={cfg.leader || blankRole()}
              onChange={(r) => setCfg({ ...cfg, leader: r })} />
            <div className="row-between" style={{ margin: '10px 0 6px' }}>
              <strong>成员列表 ({cfg.members?.length || 0})</strong>
              <button className="btn sm" onClick={() => setCfg({ ...cfg, members: [...(cfg.members || []), blankRole()] })}>
                <Plus size={12} /> 添加成员</button>
            </div>
            {(cfg.members || []).map((m: any, i: number) => (
              <RoleEditor key={i} title={`成员 #${i + 1}`} role={m}
                onChange={(r) => {
                  const next = [...cfg.members]; next[i] = r; setCfg({ ...cfg, members: next });
                }} />
            ))}
          </div>}

          {mode === 'goal' && <div className="mt12">
            <RoleEditor title="执行者" role={cfg.executor || blankRole()}
              onChange={(r) => setCfg({ ...cfg, executor: r })} />
            <RoleEditor title="检查者（验证目标是否达成）" role={cfg.verifier || blankRole()}
              onChange={(r) => setCfg({ ...cfg, verifier: r })} />
            <div className="grid grid-2">
              <div className="field"><label>最大迭代轮数</label>
                <input className="input" type="number" value={cfg.maxIters || 10}
                  onChange={(e) => setCfg({ ...cfg, maxIters: Number(e.target.value) })} /></div>
              <div className="field"><label>最大重试次数</label>
                <input className="input" type="number" value={cfg.maxRetries || 3}
                  onChange={(e) => setCfg({ ...cfg, maxRetries: Number(e.target.value) })} /></div>
            </div>
          </div>}

          {mode === 'sop' && <div className="mt12">
            {(cfg.steps || []).map((s: any, i: number) => (
              <div className="card" key={i} style={{ marginBottom: 10, padding: 10 }}>
                <div className="row-between" style={{ marginBottom: 8 }}>
                  <strong>节点 #{i + 1}</strong>
                  <button className="icon-btn" onClick={() => setCfg({ ...cfg, steps: cfg.steps.filter((_: any, j: number) => j !== i) })}>
                    <Trash2 size={12} /></button>
                </div>
                <div className="grid grid-3">
                  <div className="field"><label>节点名称</label>
                    <input className="input" value={s.subject || ''}
                      onChange={(e) => { const n = [...cfg.steps]; n[i] = { ...s, subject: e.target.value }; setCfg({ ...cfg, steps: n }); }} /></div>
                  <div className="field"><label>流程定义</label>
                    <input className="input" value={s.description || ''}
                      onChange={(e) => { const n = [...cfg.steps]; n[i] = { ...s, description: e.target.value }; setCfg({ ...cfg, steps: n }); }} /></div>
                  <div className="field"><label>最大驳回次数</label>
                    <input className="input" type="number" value={s.maxAttempts || 3}
                      onChange={(e) => { const n = [...cfg.steps]; n[i] = { ...s, maxAttempts: Number(e.target.value) }; setCfg({ ...cfg, steps: n }); }} /></div>
                </div>
                <RoleEditor title="节点执行者" role={s.executor || blankRole()}
                  onChange={(r) => { const n = [...cfg.steps]; n[i] = { ...s, executor: r }; setCfg({ ...cfg, steps: n }); }} />
                <label className="row small muted">
                  <input type="checkbox" checked={!!s.verifier}
                    onChange={(e) => { const n = [...cfg.steps]; n[i] = { ...s, verifier: e.target.checked ? blankRole() : null }; setCfg({ ...cfg, steps: n }); }} />
                  启用节点检查者
                </label>
                {s.verifier && <RoleEditor title="节点检查者" role={s.verifier}
                  onChange={(r) => { const n = [...cfg.steps]; n[i] = { ...s, verifier: r }; setCfg({ ...cfg, steps: n }); }} />}
              </div>
            ))}
            <button className="btn sm" onClick={() => setCfg({ ...cfg, steps: [...(cfg.steps || []),
              { subject: `步骤${(cfg.steps || []).length + 1}`, description: '', maxAttempts: 3, executor: blankRole(), verifier: null }] })}>
              <Plus size={12} /> 添加 SOP 节点
            </button>
          </div>}
        </div>
      </div>

      {tplOn && (
        <div className="modal-mask" onClick={() => setTplOn(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              <strong>智能体模板库</strong>
              <button className="icon-btn" onClick={() => setTplOn(false)}><X size={16} /></button>
            </div>
            <div className="modal-body">
              <div className="grid grid-2">
                {TEMPLATES.map((t) => (
                  <button key={t.name} className="card tpl-card" onClick={() => {
                    setMode('single');
                    setSelected(null);
                    setCfg({ ...blankConfig('single'), name: t.name, purpose: t.purpose, systemPrompt: t.systemPrompt });
                    setTplOn(false);
                    notify(`已载入模板「${t.name}」，可直接保存或继续编辑`);
                  }}>
                    <div style={{ fontWeight: 600, marginBottom: 4 }}><Bot size={14} style={{ verticalAlign: -2, marginRight: 6 }} />{t.name}</div>
                    <div className="small faint">{t.purpose}</div>
                  </button>
                ))}
              </div>
            </div>
            <div className="modal-foot"><button className="btn" onClick={() => setTplOn(false)}>关闭</button></div>
          </div>
        </div>
      )}
    </div></div>
  );
}
