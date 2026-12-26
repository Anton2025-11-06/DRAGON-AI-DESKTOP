import React, { useEffect, useState } from 'react';
import {
  Plus, Trash2, RefreshCw, CloudDownload, KeyRound, Server, Inbox, Plug, X, Pencil,
} from 'lucide-react';
import { api } from '../api/client';
import { useAppStore } from '../store/useAppStore';
import CliAuthDialog from '../components/CliAuthDialog';

const EMPTY = { id: undefined, name: '', type: 'STREAMABLE_HTTP', url: '', command: '', args: '[]', authType: 'NONE', status: true };

const TYPE_LABEL: Record<string, string> = {
  STREAMABLE_HTTP: 'HTTP 流式', SSE: 'SSE 长连接', STDIO: '本地命令', BUILTIN: '内置能力',
};

/** 常用连接器目录：一键预填表单，降低手填 URL 门槛 */
const CATALOG = [
  { name: '钉钉', url: '', hint: '云端同步后走 CLI 认证', type: 'SSE' },
  { name: '飞书', url: '', hint: '云端同步后走 CLI 认证', type: 'SSE' },
  { name: 'GitHub', url: 'https://api.githubcopilot.com/mcp/', hint: 'HTTP 流式', type: 'STREAMABLE_HTTP' },
  { name: 'Notion', url: 'https://mcp.notion.com/mcp', hint: 'HTTP 流式', type: 'STREAMABLE_HTTP' },
  { name: '腾讯文档', url: '', hint: '云端同步后走 CLI 认证', type: 'SSE' },
];

function isCliAuth(conn: any): boolean {
  return String(conn?.authType || '').toUpperCase() === 'CLI' && !!conn?.cloudId;
}

export default function ConnectorsView() {
  const { notify, askConfirm } = useAppStore();
  const [items, setItems] = useState<any[]>([]);
  const [form, setForm] = useState<any>({ ...EMPTY });
  const [formOn, setFormOn] = useState(false);
  const [cliTarget, setCliTarget] = useState<any | null>(null);
  const [authStates, setAuthStates] = useState<Record<string, { authorized: boolean; expired: boolean }>>({});

  const loadStates = async () => {
    try { setAuthStates(await api.cliStates()); } catch { /* 离线不挡列表 */ }
  };
  const load = async () => {
    try {
      const res = await api.connectors();
      // 内置连接器排最前：一进来就能看到「电脑操控」并直接启用/停用
      const list = [...(res.items || [])].sort(
        (a: any, b: any) => (a.source === 'builtin' ? 0 : 1) - (b.source === 'builtin' ? 0 : 1));
      setItems(list);
    } catch (e: any) { notify(e.message); }
    void loadStates();
  };
  useEffect(() => { load(); }, []);

  const toggleBuiltin = async (c: any) => {
    try {
      await api.saveConnector({ id: c.id, name: c.name, status: !c.status });
      notify(c.status ? `已停用「${c.name}」` : `已启用「${c.name}」`);
      load();
    } catch (e: any) { notify(`切换失败：${e.message}`); }
  };

  const save = async () => {
    if (!form.name?.trim()) { notify('请填写连接器名称'); return; }
    if (form.type !== 'STDIO' && !form.url?.trim()) { notify('请填写服务地址 URL'); return; }
    if (form.type === 'STDIO' && !form.command?.trim()) { notify('请填写本地命令'); return; }
    try {
      await api.saveConnector({ ...form, args: JSON.parse(form.args || '[]') });
      setForm({ ...EMPTY });
      setFormOn(false);
      notify('连接器已保存');
      load();
    } catch (e: any) { notify(`保存失败：${e.message}`); }
  };

  const authDot = (c: any) => {
    if (!isCliAuth(c)) return <span className="dot ok" title="无需现场认证" />;
    const st = authStates[String(c.cloudId)];
    if (!st) return <span className="dot" title="认证状态未知" />;
    return st.authorized && !st.expired
      ? <span className="dot ok" title="已认证" />
      : <span className="dot wait" title={st.expired ? '认证已过期' : '未认证'} />;
  };

  return (
    <div className="page page-fixed"><div className="page-narrow fixed-col">
      <div className="row-between" style={{ marginBottom: 12 }}>
        <div>
          <div className="small muted">MCP 连接器让智能体接入外部平台：在对话中按需挂载；云端同账号连接器可一键同步。</div>
        </div>
        <div className="row">
          <button className="btn" onClick={load}><RefreshCw size={14} /> 刷新</button>
          <button className="btn" onClick={async () => {
            try { const r = await api.syncCloudConnectors(); notify(r.message || '已同步'); load(); }
            catch (e: any) { notify(e.message); }
          }}><CloudDownload size={14} /> 同步云端</button>
          <button className="btn primary" onClick={() => { setForm({ ...EMPTY }); setFormOn(true); }}>
            <Plus size={14} /> 自定义连接器
          </button>
        </div>
      </div>

      <div className="row catalog-row">
        <span className="small faint">常用目录：</span>
        {CATALOG.map((c) => (
          <button key={c.name} className="chip chip-action" title={c.hint}
            onClick={() => {
              if (c.url) {
                setForm({ ...EMPTY, name: c.name, type: c.type, url: c.url });
                setFormOn(true);
              } else {
                notify(`「${c.name}」建议先点「同步云端」拉取官方配置，再走认证`);
              }
            }}>{c.name}</button>
        ))}
      </div>

      <div className="grid conn-grid fixed-panels">
        <div className="card panel">
          <div className="row-between" style={{ marginBottom: 10 }}>
            <strong><span className="mgr-icon"><Server size={14} /></span> 我的连接器</strong>
            <span className="badge">{items.length}</span>
          </div>
          <div className="panel-scroll">
            {items.length === 0 && <div className="muted small" style={{ textAlign: 'center', padding: 18 }}>
              <div style={{ opacity: .55, marginBottom: 4 }}><Inbox size={22} /></div>
              暂无连接器：同步云端，或从常用目录 / 自定义添加
            </div>}
            <div className="conn-cards">
              {items.map((c) => {
                const builtin = c.source === 'builtin';
                return (
                <div className="conn-card" key={c.id} style={builtin && !c.status ? { opacity: .62 } : undefined}>
                  <div className="row-between">
                    <div className="row" style={{ minWidth: 0 }}>
                      {builtin
                        ? <span className={`dot ${c.status ? 'ok' : ''}`} title={c.status ? '已启用' : '已停用'} />
                        : authDot(c)}
                      <strong style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{c.name}</strong>
                    </div>
                    <div className="row" style={{ gap: 2 }}>
                      {builtin ? (
                        <button className="btn sm" title={c.status ? '停用后对话中将不再提供电脑操控工具' : '重新启用电脑操控'}
                          onClick={() => toggleBuiltin(c)}>{c.status ? '停用' : '启用'}</button>
                      ) : (<>
                        {isCliAuth(c) && (
                          <button className="btn sm" onClick={() => setCliTarget(c)}>
                            <KeyRound size={12} /> {authStates[String(c.cloudId)]?.authorized ? '重新认证' : '认证'}
                          </button>
                        )}
                        <button className="icon-btn" title="编辑" onClick={() => {
                          setForm({ ...EMPTY, ...c, args: JSON.stringify(c.args || []) });
                          setFormOn(true);
                        }}><Pencil size={13} /></button>
                        <button className="icon-btn" title="删除" onClick={() => askConfirm({
                          title: '删除连接器',
                          message: `将删除「${c.name}」的本地配置；云端副本不受影响。`,
                          confirmLabel: '删除', danger: true,
                          onConfirm: async () => {
                            try { await api.deleteConnector(c.id); load(); }
                            catch (e: any) { notify(e.message); }
                          },
                        })}><Trash2 size={13} /></button>
                      </>)}
                    </div>
                  </div>
                  <div className="small faint mono conn-url" title={builtin ? '内置 Windows 桌面操控' : (c.url || c.command)}>
                    {builtin ? '内置 Windows 桌面操控（computer_use_* 工具）' : (c.url || c.command)}
                  </div>
                  <div className="row" style={{ gap: 6, marginTop: 6, flexWrap: 'wrap' }}>
                    {builtin ? (
                      <>
                        <span className="badge">内置</span>
                        <span className="badge">{TYPE_LABEL[c.type] || c.type}</span>
                        {!c.status && <span className="badge">已停用</span>}
                      </>
                    ) : (
                      <>
                        <span className="badge">{TYPE_LABEL[c.type] || c.type}</span>
                        {c.authType && c.authType !== 'NONE' && (
                          <span className={`badge auth-${String(c.authType).toLowerCase()}`}>{c.authType === 'CLI' ? 'CLI 托管认证' : c.authType}</span>
                        )}
                        {c.source === 'cloud' && <span className="badge cloud">云端</span>}
                      </>
                    )}
                  </div>
                  {c.description && <div className="small muted clamp2" style={{ marginTop: 6 }} title={c.description}>{c.description}</div>}
                </div>
                );
              })}
            </div>
          </div>
        </div>

        <div className="card panel">
          <div className="row-between" style={{ marginBottom: 10 }}>
            <strong><span className="mgr-icon blue"><Plug size={14} /></span> {form.id ? '编辑连接器' : '新增连接器'}</strong>
            {formOn && <button className="icon-btn" onClick={() => setFormOn(false)}><X size={15} /></button>}
          </div>
          {!formOn ? (
            <div className="small muted" style={{ padding: '12px 4px', lineHeight: 1.7 }}>
              点右上角「自定义连接器」或常用目录开始配置。<br />
              HTTP / SSE 填服务地址；本地命令填可执行文件与参数。<br />
              云端标记 CLI 托管认证的连接器，同步后点卡片上的「认证」走浏览器授权。
            </div>
          ) : (
            <div className="panel-scroll">
              <div className="col">
                <div className="field"><label>名称</label>
                  <input className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
                <div className="field"><label>类型</label>
                  <select className="select" value={form.type} onChange={(e) => setForm({ ...form, type: e.target.value })}>
                    <option value="STREAMABLE_HTTP">HTTP 流式（Streamable HTTP）</option>
                    <option value="SSE">SSE 长连接</option>
                    <option value="STDIO">本地命令（STDIO）</option>
                  </select></div>
                {form.type !== 'STDIO' && (
                  <div className="field"><label>服务地址 URL</label>
                    <input className="input" value={form.url} placeholder="http://127.0.0.1:8000/mcp" onChange={(e) => setForm({ ...form, url: e.target.value })} /></div>
                )}
                {form.type === 'STDIO' && (<>
                  <div className="field"><label>本地命令</label>
                    <input className="input" value={form.command} placeholder="npx" onChange={(e) => setForm({ ...form, command: e.target.value })} /></div>
                  <div className="field"><label>命令参数（JSON 数组）</label>
                    <input className="input mono" value={form.args} onChange={(e) => setForm({ ...form, args: e.target.value })} /></div>
                </>)}
                <button className="btn primary" onClick={save}>保存连接器</button>
              </div>
            </div>
          )}
        </div>
      </div>
      {cliTarget && (
        <CliAuthDialog connector={cliTarget}
          onClose={() => { setCliTarget(null); load(); }}
          onAuthorized={loadStates} />
      )}
    </div></div>
  );
}