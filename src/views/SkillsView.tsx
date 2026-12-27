import React, { useEffect, useRef, useState } from 'react';
import {
  Blocks, RefreshCw, UploadCloud, Download, Plus, Trash2, Check, Cloud, Bot,
  Search, Pencil, Upload, Sparkles, Loader2, X, Save, FileText, Folder, FolderOpen,
  FilePlus, FolderPlus, ChevronRight, ChevronDown,
} from 'lucide-react';
import { api } from '../api/client';
import { useAppStore } from '../store/useAppStore';

type SkillFileItem = { rel: string; name: string; size: number; mtime: number };
type SkillTreeNode = { name: string; rel: string; dir: boolean; children: SkillTreeNode[] };

/** 扁平清单 → 目录树：目录在前、文件在后，SKILL.md 固定在根层首位 */
function buildSkillTree(files: SkillFileItem[], dirs: string[]): SkillTreeNode[] {
  const root: SkillTreeNode = { name: '', rel: '', dir: true, children: [] };
  const map = new Map<string, SkillTreeNode>([['', root]]);
  const ensureDir = (rel: string): SkillTreeNode => {
    const hit = map.get(rel);
    if (hit) return hit;
    const parts = rel.split('/');
    const parent = ensureDir(parts.slice(0, -1).join('/'));
    const node: SkillTreeNode = { name: parts[parts.length - 1], rel, dir: true, children: [] };
    parent.children.push(node);
    map.set(rel, node);
    return node;
  };
  [...dirs].sort().forEach((d) => { ensureDir(d); });
  for (const f of files) {
    const cut = f.rel.lastIndexOf('/');
    ensureDir(cut >= 0 ? f.rel.slice(0, cut) : '').children.push(
      { name: f.name, rel: f.rel, dir: false, children: [] });
  }
  const sortNodes = (n: SkillTreeNode) => {
    n.children.sort((a, b) => {
      if (a.dir !== b.dir) return a.dir ? -1 : 1;
      if (!a.dir && !b.dir && (a.rel === 'SKILL.md' || b.rel === 'SKILL.md')) {
        return a.rel === 'SKILL.md' ? -1 : 1;
      }
      return a.name.localeCompare(b.name);
    });
    n.children.forEach(sortNodes);
  };
  sortNodes(root);
  return root.children;
}

const fmtSize = (n: number) => (n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)}MB`
  : n >= 1024 ? `${Math.round(n / 1024)}KB` : `${n}B`);

export default function SkillsView() {
  const { notify, askConfirm } = useAppStore();
  const [local, setLocal] = useState<any[]>([]);
  const [cloud, setCloud] = useState<any[]>([]);
  const [form, setForm] = useState({ code: '', name: '', description: '', content: '' });
  const [showForm, setShowForm] = useState(false);
  const [busy, setBusy] = useState('');
  const [refreshing, setRefreshing] = useState(false);
  // 最近一次与云端技能仓库对齐的时间（后端 synced_at）
  const [syncedAt, setSyncedAt] = useState('');
  const [lq, setLq] = useState('');
  const [cq, setCq] = useState('');
  // 编辑抽屉：技能目录整棵树（SKILL.md 之外还有 scripts/、references/ 等文件）
  const [edit, setEdit] = useState<any | null>(null);
  const [optimizing, setOptimizing] = useState(false);
  const [loadingFile, setLoadingFile] = useState(false);
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [creating, setCreating] = useState<'' | 'file' | 'dir'>('');
  const [newRel, setNewRel] = useState('');
  const zipRef = useRef<HTMLInputElement>(null);

  const load = async (refreshCloud = false) => {
    try {
      const [l, c] = await Promise.all([api.localSkills(), api.cloudSkills(refreshCloud)]);
      setLocal(l.items || []);
      setCloud(c.items || []);
      if (c.syncedAt) setSyncedAt(c.syncedAt);
    } catch (e: any) { notify(`加载技能失败：${e.message}`); }
  };
  useEffect(() => { load(); }, []);

  /** 刷新云端技能仓库：真拉云端（全量对齐缓存），带加载态与成功/失败反馈 */
  const refreshCloud = async () => {
    if (refreshing) return;
    setRefreshing(true);
    try {
      const c = await api.cloudSkills(true);
      setCloud(c.items || []);
      setSyncedAt(c.syncedAt || '');
      notify(`云端技能仓库已刷新（${(c.items || []).length} 个）`);
    } catch (e: any) { notify(`刷新云端失败：${e.message}`); }
    finally { setRefreshing(false); }
  };

  const create = async () => {
    if (!form.code.trim() || !form.name.trim()) { notify('请填写技能标识与名称'); return; }
    try {
      await api.createSkill(form);
      setForm({ code: '', name: '', description: '', content: '' });
      setShowForm(false);
      notify('本地技能已创建，已种入工作区');
      load();
    } catch (e: any) { notify(e.message); }
  };

  const push = async (id: number) => {
    setBusy(`push-${id}`);
    try { await api.pushSkill(id); notify('已上传同步到云端技能仓库'); load(true); }
    catch (e: any) { notify(`同步失败：${e.message}`); }
    finally { setBusy(''); }
  };
  const pull = async (cloudId: number) => {
    setBusy(`pull-${cloudId}`);
    try { await api.pullSkill(cloudId); notify('已下载到本地技能仓库'); load(); }
    catch (e: any) { notify(`下载失败：${e.message}`); }
    finally { setBusy(''); }
  };
  const remove = async (id: number) => {
    const target = local.find((s) => s.id === id);
    askConfirm({
      title: '删除本地技能',
      message: `将删除「${target?.name || id}」的本地技能目录，云端副本不受影响。`,
      confirmLabel: '删除', danger: true,
      onConfirm: async () => { await api.deleteSkill(id); load(); },
    });
  };

  const listToTree = (list: any) => ({
    files: (list.items || []) as SkillFileItem[],
    dirs: (list.dirs || []).map((d: any) => d.rel as string),
  });

  const openEdit = async (s: any) => {
    try {
      const list = await api.skillFiles(s.id);
      const files: SkillFileItem[] = list.items || [];
      const first = files.find((f) => f.rel === 'SKILL.md') || files[0];
      if (!first) { notify('技能目录为空'); return; }
      const f = await api.skillFile(s.id, first.rel);
      setCollapsed({});
      setCreating('');
      setNewRel('');
      setEdit({
        id: s.id, code: s.code, name: s.name, description: s.description,
        ...listToTree(list),
        active: first.rel,
        content: f.content || '', original: f.content || '',
        binary: !!f.binary, truncated: !!f.truncated, size: f.size || 0,
        drafts: {},
      });
    } catch (e: any) { notify(e.message); }
  };

  const activeDirty = !!edit && !edit.binary && !edit.truncated
    && edit.content !== edit.original;
  const dirtyCount = edit ? (activeDirty ? 1 : 0) + Object.keys(edit.drafts).length : 0;

  const openFile = async (rel: string) => {
    if (!edit || rel === edit.active) return;
    // 切走前把当前未保存内容暂存进 drafts，切回来还能接着改
    const drafts = { ...edit.drafts };
    if (activeDirty) drafts[edit.active] = edit.content;
    setLoadingFile(true);
    try {
      const f = await api.skillFile(edit.id, rel);
      const draft = drafts[rel];
      setEdit({
        ...edit, active: rel, drafts,
        content: draft !== undefined ? draft : (f.content || ''),
        original: f.content || '',
        binary: !!f.binary, truncated: !!f.truncated, size: f.size || 0,
      });
    } catch (e: any) { notify(e.message); }
    finally { setLoadingFile(false); }
  };

  const closeEdit = () => {
    if (!edit) return;
    if (dirtyCount > 0) {
      askConfirm({
        title: '有未保存的修改',
        message: `还有 ${dirtyCount} 个文件没保存，关闭后修改会丢失。`,
        confirmLabel: '放弃修改', danger: true,
        onConfirm: () => setEdit(null),
      });
      return;
    }
    setEdit(null);
  };

  /** 保存全部修改：当前编辑框 + 切走时暂存的 drafts */
  const saveEdit = async () => {
    if (!edit) return;
    const pending: [string, string][] = [];
    if (activeDirty) pending.push([edit.active, edit.content]);
    Object.entries(edit.drafts).forEach(([rel, c]) => pending.push([rel, c as string]));
    if (!pending.length) { notify('没有需要保存的修改'); return; }
    try {
      for (const [rel, content] of pending) {
        if (rel === 'SKILL.md') {
          await api.updateSkill(edit.id, {
            name: edit.name, description: edit.description, content,
          });
        } else {
          await api.skillWriteFile(edit.id, rel, content);
        }
      }
      const list = await api.skillFiles(edit.id);
      const cur = pending.find(([rel]) => rel === edit.active);
      const rest = { ...edit.drafts };
      pending.forEach(([rel]) => { delete rest[rel]; });
      setEdit({
        ...edit, ...listToTree(list),
        original: cur ? cur[1] : edit.original,
        drafts: rest,
      });
      notify(`已保存 ${pending.length} 个文件`);
      load();
    } catch (e: any) { notify(`保存失败：${e.message}`); }
  };

  const optimize = async () => {
    if (!edit?.content?.trim()) { notify('请先填写技能内容'); return; }
    setOptimizing(true);
    try {
      const r = await api.optimizeSkill(edit.content);
      setEdit({ ...edit, content: r.content });
      notify(`已生成优化稿（${r.modelName}），预览后保存`);
    } catch (e: any) { notify(`AI 优化失败：${e.message}`); }
    finally { setOptimizing(false); }
  };

  const submitCreate = async () => {
    if (!edit || !creating) return;
    const rel = newRel.trim();
    if (!rel) { notify('请输入文件名或路径'); return; }
    const isDir = creating === 'dir';
    try {
      const r = await api.skillCreateFile(edit.id, rel, isDir);
      const list = await api.skillFiles(edit.id);
      setEdit({ ...edit, ...listToTree(list) });
      setCreating('');
      setNewRel('');
      if (!isDir && r?.rel) {
        const f = await api.skillFile(edit.id, r.rel);
        setEdit((e: any) => (e ? {
          ...e, ...listToTree(list), active: r.rel,
          content: f.content || '', original: f.content || '',
          binary: false, truncated: false, size: f.size || 0,
        } : e));
      }
      notify(isDir ? '目录已创建' : '文件已创建');
    } catch (e: any) { notify(e.message); }
  };

  const deleteEntry = (rel: string, isDir: boolean) => {
    if (!edit) return;
    askConfirm({
      title: isDir ? '删除目录' : '删除文件',
      message: `将从技能目录删除「${rel}」${isDir ? '及其中的全部内容' : ''}，操作不可撤销。`,
      confirmLabel: '删除', danger: true,
      onConfirm: async () => {
        try {
          await api.skillDeleteFile(edit.id, rel);
          const drafts = { ...edit.drafts };
          Object.keys(drafts).forEach((k) => {
            if (k === rel || k.startsWith(`${rel}/`)) delete drafts[k];
          });
          const list = await api.skillFiles(edit.id);
          const gone = edit.active === rel || edit.active.startsWith(`${rel}/`);
          let next: any = { ...edit, ...listToTree(list), drafts };
          if (gone) {
            const f = await api.skillFile(edit.id, 'SKILL.md');
            next = { ...next, active: 'SKILL.md', content: f.content || '',
              original: f.content || '', binary: !!f.binary,
              truncated: !!f.truncated, size: f.size || 0 };
          }
          setEdit(next);
          notify('已删除');
        } catch (e: any) { notify(e.message); }
      },
    });
  };

  const uploadZip = async (f: File | undefined) => {
    if (!f) return;
    try {
      await api.uploadSkillZip(f);
      notify('技能包已安装到本地仓库');
      load();
    } catch (e: any) { notify(`安装失败：${e.message}`); }
    finally { if (zipRef.current) zipRef.current.value = ''; }
  };

  const lf = local.filter((s) => !lq
    || (s.name || '').toLowerCase().includes(lq.toLowerCase())
    || (s.code || '').toLowerCase().includes(lq.toLowerCase())
    || (s.description || '').toLowerCase().includes(lq.toLowerCase()));
  const cf = cloud.filter((s) => !cq
    || (s.name || '').toLowerCase().includes(cq.toLowerCase())
    || (s.description || s.raw?.description || '').toLowerCase().includes(cq.toLowerCase()));

  // 递归渲染技能目录树（edit 为空时不会调用）
  const renderTree = (nodes: SkillTreeNode[], depth: number): React.ReactNode => nodes.map((n) => {
    const pad = { paddingLeft: 8 + depth * 14 };
    if (n.dir) {
      const closed = !!collapsed[n.rel];
      return (
        <React.Fragment key={n.rel}>
          <div className="skill-tree-row dir" style={pad}
            onClick={() => setCollapsed({ ...collapsed, [n.rel]: !closed })}>
            {closed ? <ChevronRight size={11} /> : <ChevronDown size={11} />}
            {closed ? <Folder size={13} /> : <FolderOpen size={13} />}
            <span className="skill-tree-name" title={n.rel}>{n.name}</span>
            <button className="icon-btn skill-tree-del" title="删除目录"
              onClick={(e) => { e.stopPropagation(); deleteEntry(n.rel, true); }}>
              <Trash2 size={11} /></button>
          </div>
          {!closed && renderTree(n.children, depth + 1)}
        </React.Fragment>
      );
    }
    const dirty = n.rel === edit.active ? activeDirty : edit.drafts[n.rel] !== undefined;
    return (
      <div key={n.rel} className={`skill-tree-row ${edit.active === n.rel ? 'active' : ''}`}
        style={pad} title={n.rel} onClick={() => { void openFile(n.rel); }}>
        <FileText size={13} />
        <span className="skill-tree-name">{n.name}</span>
        {dirty && <span className="skill-tree-dirty" title="未保存" />}
        {n.rel !== 'SKILL.md' && (
          <button className="icon-btn skill-tree-del" title="删除文件"
            onClick={(e) => { e.stopPropagation(); deleteEntry(n.rel, false); }}>
            <Trash2 size={11} /></button>
        )}
      </div>
    );
  });

  return (
    <div className="page page-fixed"><div className="page-narrow fixed-col">
      <div className="row-between" style={{ marginBottom: 12 }}>
        <div>
          <div className="small muted">技能是智能体的可复用工作指引：本地创建、编辑，与云端仓库互相同步。</div>
        </div>
        <div className="row">
          <button className="btn" onClick={() => zipRef.current?.click()}><Upload size={14} /> 上传 zip 包</button>
          <input ref={zipRef} type="file" accept=".zip" hidden
            onChange={(e) => { void uploadZip(e.target.files?.[0]); }} />
          <button className="btn" disabled={refreshing} onClick={() => { void refreshCloud(); }}
            title="重新拉取云端技能仓库（云端新增/修改/删除同步到本地缓存）">
            {refreshing ? <Loader2 size={14} className="spin" /> : <RefreshCw size={14} />}
            {refreshing ? '刷新中…' : '刷新云端'}
          </button>
          <button className="btn primary" onClick={() => setShowForm(!showForm)}><Plus size={14} /> 新建技能</button>
        </div>
      </div>

      {showForm && <div className="card mb12" style={{ marginBottom: 12 }}>
        <div className="grid grid-3">
          <div className="field"><label>技能标识 code</label>
            <input className="input" value={form.code} placeholder="my-skill" onChange={(e) => setForm({ ...form, code: e.target.value })} /></div>
          <div className="field"><label>名称</label>
            <input className="input" value={form.name} placeholder="我的技能" onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
          <div className="field"><label>一句话描述</label>
            <input className="input" value={form.description} placeholder="这个技能能做什么" onChange={(e) => setForm({ ...form, description: e.target.value })} /></div>
        </div>
        <div className="field mt12"><label>SKILL.md 内容（留空自动生成模板）</label>
          <textarea className="textarea code-editor" value={form.content} onChange={(e) => setForm({ ...form, content: e.target.value })}
            placeholder={'---\nname: ...\ndescription: ...\n---\n\n# 使用步骤\n1. ...'} /></div>
        <div className="row mt12">
          <button className="btn primary sm" onClick={create}>保存技能</button>
          <button className="btn ghost sm" onClick={() => setShowForm(false)}>取消</button>
        </div>
      </div>}

      <div className="grid grid-2 fixed-panels">
        <div className="card panel">
          <div className="row-between" style={{ marginBottom: 10 }}>
            <strong><span className="mgr-icon"><Blocks size={14} /></span> 本地技能</strong>
            <span className="badge local">{lf.length}</span>
          </div>
          <div className="row panel-search">
            <Search size={13} className="faint" />
            <input className="input" placeholder="搜索本地技能…" value={lq} onChange={(e) => setLq(e.target.value)} />
          </div>
          <div className="panel-scroll">
            {lf.length === 0 && <div className="muted small" style={{ textAlign: 'center', padding: 14 }}>
              <div style={{ opacity: .55, marginBottom: 4 }}><Bot size={18} /></div>
              {lq ? `没有匹配「${lq}」的技能` : '暂无本地技能：新建、上传 zip 或从云端下载'}
            </div>}
            {lf.map((s) => (
              <div className="list-row" key={s.id}>
                <span className="list-row-ic"><Blocks size={15} /></span>
                <div className="list-row-main">
                  <div className="list-row-head">
                    <span className="list-row-title" title={s.name}>{s.name}</span>
                    <span className="badge mono">{s.code}</span>
                    {s.cloud_id && (
                      <span className="badge ok" title={`已关联云端 #${s.cloud_id}`}>
                        <Check size={10} /> 云端 #{s.cloud_id}
                      </span>
                    )}
                  </div>
                  <div className="list-row-sub" title={s.description}>{s.description || '暂无描述'}</div>
                </div>
                <div className="list-row-actions">
                  <button className="btn ghost xs" disabled={busy === `push-${s.id}`} onClick={() => push(s.id)} title="同步到云端技能仓库">
                    {busy === `push-${s.id}` ? <Loader2 size={12} className="spin" /> : <UploadCloud size={12} />} 同步
                  </button>
                  <button className="icon-btn" title="编辑技能文件" onClick={() => { void openEdit(s); }}><Pencil size={14} /></button>
                  <button className="icon-btn danger" title="删除" onClick={() => remove(s.id)}><Trash2 size={14} /></button>
                </div>
              </div>
            ))}
          </div>
        </div>
        <div className="card panel">
          <div className="row-between" style={{ marginBottom: 10 }}>
            <strong><span className="mgr-icon blue"><Cloud size={14} /></span> 云端技能</strong>
            <span className="row">
              {syncedAt && <span className="small faint" title={`最近同步云端时间：${syncedAt}`}>同步于 {syncedAt.slice(5, 16)}</span>}
              <span className="badge cloud">{cf.length}</span>
            </span>
          </div>
          <div className="row panel-search">
            <Search size={13} className="faint" />
            <input className="input" placeholder="搜索云端技能…" value={cq} onChange={(e) => setCq(e.target.value)} />
          </div>
          <div className="panel-scroll">
            {cf.length === 0 && <div className="muted small" style={{ textAlign: 'center', padding: 14 }}>
              <div style={{ opacity: .55, marginBottom: 4 }}><Cloud size={18} /></div>
              {cq ? `没有匹配「${cq}」的技能` : '未获取到云端技能：确认已登录云端账号'}
            </div>}
            {cf.map((s) => (
              <div className="list-row" key={s.id}>
                <span className="list-row-ic blue"><Cloud size={15} /></span>
                <div className="list-row-main">
                  <div className="list-row-head">
                    <span className="list-row-title" title={s.name}>{s.name}</span>
                    <span className="badge">#{s.cloud_id || s.id}</span>
                  </div>
                  <div className="list-row-sub" title={s.description || s.raw?.description}>{s.description || s.raw?.description || '暂无描述'}</div>
                </div>
                <div className="list-row-actions">
                  <button className="btn ghost xs" disabled={busy === `pull-${s.cloud_id || s.id}`}
                    onClick={() => pull(s.cloud_id || s.id)}>
                    {busy === `pull-${s.cloud_id || s.id}` ? <Loader2 size={12} className="spin" /> : <Download size={12} />} 安装到本地
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {edit && (
        <div className="modal-mask" onClick={closeEdit}>
          <div className="modal skill-edit-modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              <strong>编辑技能 · {edit.name}</strong>
              <button className="icon-btn" onClick={closeEdit}><X size={16} /></button>
            </div>
            <div className="modal-body">
              <div className="grid grid-2">
                <div className="field"><label>名称</label>
                  <input className="input" value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></div>
                <div className="field"><label>描述</label>
                  <input className="input" value={edit.description} onChange={(e) => setEdit({ ...edit, description: e.target.value })} /></div>
              </div>
              <div className="skill-edit-grid mt12">
                <div className="skill-files">
                  <div className="skill-files-head">
                    <strong>技能文件</strong>
                    <button className="icon-btn" title="新建文件"
                      onClick={() => { setCreating(creating === 'file' ? '' : 'file'); setNewRel(''); }}>
                      <FilePlus size={13} /></button>
                    <button className="icon-btn" title="新建目录"
                      onClick={() => { setCreating(creating === 'dir' ? '' : 'dir'); setNewRel(''); }}>
                      <FolderPlus size={13} /></button>
                  </div>
                  {creating && (
                    <div className="skill-files-new">
                      <input className="input" autoFocus value={newRel}
                        placeholder={creating === 'dir' ? '目录名，如 scripts/utils' : '文件名，如 scripts/demo.py'}
                        onChange={(e) => setNewRel(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') { void submitCreate(); }
                          if (e.key === 'Escape') { setCreating(''); setNewRel(''); }
                        }} />
                      <button className="btn primary sm" onClick={() => { void submitCreate(); }}>确定</button>
                    </div>
                  )}
                  <div className="skill-files-body">
                    {renderTree(buildSkillTree(edit.files, edit.dirs), 0)}
                  </div>
                </div>
                <div className="skill-editor">
                  <div className="skill-editor-head">
                    <span className="mono skill-editor-path" title={edit.active}>{edit.active}</span>
                    <span>{fmtSize(edit.size || 0)}</span>
                    {activeDirty && <span className="badge accent">未保存</span>}
                    {edit.truncated && <span className="badge err">超大文件仅预览</span>}
                    {loadingFile && <Loader2 size={12} className="spin" />}
                    {edit.active === 'SKILL.md' && (
                      <button className="btn sm" disabled={optimizing} onClick={() => { void optimize(); }}>
                        {optimizing ? <Loader2 size={12} className="spin" /> : <Sparkles size={12} />}
                        {optimizing ? 'AI 优化中…' : 'AI 优化'}
                      </button>
                    )}
                  </div>
                  {edit.binary ? (
                    <div className="skill-file-note">
                      二进制文件（{fmtSize(edit.size || 0)}），不支持在线编辑
                    </div>
                  ) : (
                    <textarea className="textarea code-editor skill-edit-area" spellCheck={false}
                      readOnly={!!edit.truncated}
                      value={edit.content}
                      onChange={(e) => setEdit({ ...edit, content: e.target.value })} />
                  )}
                </div>
              </div>
            </div>
            <div className="modal-foot">
              <button className="btn" onClick={closeEdit}>取消</button>
              <button className="btn primary" onClick={() => { void saveEdit(); }}>
                <Save size={13} /> {dirtyCount > 0 ? `保存 (${dirtyCount})` : '保存'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div></div>
  );
}
