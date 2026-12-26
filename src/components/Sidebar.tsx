import React, { useEffect, useRef, useState } from 'react';
import {
  MessageSquare, Plus, Trash2, Bot, Blocks, BookOpen,
  Plug, Cpu, FolderOpen, Clock, Settings, User, Search, Bell,
  PanelLeftClose, PanelLeftOpen, MoreHorizontal, Pin, PinOff, Pencil, X,
} from 'lucide-react';
import { useAppStore, cleanSessionTitle, type ViewKey } from '../store/useAppStore';
import { api } from '../api/client';

const NAV: { key: ViewKey; label: string; icon: React.ComponentType<any> }[] = [
  { key: 'chat', label: '深度探索', icon: MessageSquare },
  { key: 'agents', label: '智能体编排', icon: Bot },
  { key: 'tasks', label: '定时任务', icon: Clock },
  { key: 'skills', label: '技能仓库', icon: Blocks },
  { key: 'knowledge', label: '云端知识库', icon: BookOpen },
  { key: 'connectors', label: '连接器 / MCP', icon: Plug },
  { key: 'models', label: '模型配置', icon: Cpu },
  { key: 'workspace', label: '本地工作区', icon: FolderOpen },
  { key: 'settings', label: '设置与账号', icon: Settings },
];

/** 相对时间：刚刚 / N 分钟前 / N 小时前 / 昨天 / N 天前 */
function relTime(ts?: string): string {
  if (!ts) return '';
  const t = new Date(ts.replace(' ', 'T')).getTime();
  if (!t) return '';
  const diff = Date.now() - t;
  if (diff < 60_000) return '刚刚';
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  if (diff < 172_800_000) return '昨天';
  return `${Math.floor(diff / 86_400_000)} 天前`;
}

function groupOf(ts?: string): string {
  if (!ts) return '更早';
  const t = new Date(ts.replace(' ', 'T'));
  const now = new Date();
  const day = (d: Date) => d.toDateString();
  if (day(t) === day(now)) return '今天';
  const y = new Date(now); y.setDate(now.getDate() - 1);
  if (day(t) === day(y)) return '昨天';
  if (now.getTime() - t.getTime() < 7 * 86_400_000) return '7 天内';
  return '更早';
}

export default function Sidebar() {
  const { view, setView, sessions, activeSessionId, openSession, deleteSession,
    newSession, mode, auth, askConfirm, notices, noticesReadTs, markNoticesRead,
    refreshSessions, notify } = useAppStore();
  const username = auth.user?.username || auth.user?.user_name || '未登录云端';
  const [q, setQ] = useState('');
  const [searchOn, setSearchOn] = useState(false);
  const [collapsed, setCollapsed] = useState(localStorage.getItem('dragon-sidebar-collapsed') === '1');
  const [width, setWidth] = useState(Number(localStorage.getItem('dragon-sidebar-w') || 0) || 248);
  const [menu, setMenu] = useState<{ id: number; x: number; y: number } | null>(null);
  const [editing, setEditing] = useState<number | null>(null);
  const [editText, setEditText] = useState('');
  const [bellOn, setBellOn] = useState(false);
  const [pinned, setPinned] = useState<number[]>(() => {
    try { return JSON.parse(localStorage.getItem('dragon-pinned') || '[]'); } catch { return []; }
  });
  const searchRef = useRef<HTMLInputElement>(null);
  const asideRef = useRef<HTMLElement>(null);

  // Ctrl+K 聚焦会话搜索
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setCollapsed(false);
        setSearchOn(true);
        requestAnimationFrame(() => searchRef.current?.focus());
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  useEffect(() => {
    if (!menu) return undefined;
    const close = () => setMenu(null);
    window.addEventListener('click', close);
    window.addEventListener('blur', close);
    return () => { window.removeEventListener('click', close); window.removeEventListener('blur', close); };
  }, [menu]);

  const savePinned = (next: number[]) => {
    setPinned(next);
    localStorage.setItem('dragon-pinned', JSON.stringify(next));
  };
  const togglePin = (id: number) => {
    savePinned(pinned.includes(id) ? pinned.filter((x) => x !== id) : [...pinned, id]);
    setMenu(null);
  };
  const startRename = (s: any) => {
    setEditing(s.id);
    setEditText(cleanSessionTitle(s.title));
    setMenu(null);
  };
  const commitRename = async (id: number) => {
    const title = editText.trim();
    setEditing(null);
    if (!title) return;
    try {
      await api.sessionUpdate(id, { title }, mode);
      await refreshSessions();
      notify('会话已重命名');
    } catch (e: any) { notify(`重命名失败：${e.message}`); }
  };
  const removeSession = (s: any) => {
    setMenu(null);
    askConfirm({
      title: '删除会话',
      message: `将删除「${cleanSessionTitle(s.title)}」及其全部消息记录，不可恢复。`,
      confirmLabel: '删除', danger: true,
      onConfirm: () => deleteSession(s.id),
    });
  };

  const startResize = (e: React.MouseEvent) => {
    e.preventDefault();
    const startX = e.clientX;
    const startW = width;
    const onMove = (ev: MouseEvent) => {
      const w = Math.max(200, Math.min(400, startW + (ev.clientX - startX)));
      setWidth(w);
    };
    const onUp = () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      localStorage.setItem('dragon-sidebar-w', String(asideRef.current?.offsetWidth || width));
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };

  const toggleCollapse = () => {
    const next = !collapsed;
    setCollapsed(next);
    localStorage.setItem('dragon-sidebar-collapsed', next ? '1' : '0');
  };

  const filtered = sessions.filter((s) => !q
    || cleanSessionTitle(s.title).toLowerCase().includes(q.toLowerCase()));
  const pinnedSessions = filtered.filter((s) => pinned.includes(s.id));
  const rest = filtered.filter((s) => !pinned.includes(s.id));
  const groups: { name: string; items: any[] }[] = [];
  for (const s of rest.slice(0, 60)) {
    const g = groupOf(s.updateTime);
    const hit = groups.find((x) => x.name === g);
    if (hit) hit.items.push(s);
    else groups.push({ name: g, items: [s] });
  }
  const unread = notices.filter((n) => n.ts > noticesReadTs).length;

  const sessionRow = (s: any) => (
    <div key={s.id}
      className={`session-item ${activeSessionId === s.id && view === 'chat' ? 'active' : ''}`}
      onClick={() => openSession(s.id)}
      onContextMenu={(e) => { e.preventDefault(); setMenu({ id: s.id, x: e.clientX, y: e.clientY }); }}
      data-tip={`${cleanSessionTitle(s.title)}${s.updateTime ? ` · ${s.updateTime}` : ''}`}>
      <MessageSquare size={13} />
      {editing === s.id ? (
        <input className="input session-rename" value={editText} autoFocus
          onClick={(e) => e.stopPropagation()}
          onChange={(e) => setEditText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') { void commitRename(s.id); }
            if (e.key === 'Escape') setEditing(null);
          }}
          onBlur={() => { void commitRename(s.id); }} />
      ) : (
        <span className="title">{cleanSessionTitle(s.title)}</span>
      )}
      <span className="session-time">{relTime(s.updateTime)}</span>
      <button className="del more" title="更多操作"
        onClick={(e) => { e.stopPropagation(); setMenu({ id: s.id, x: e.clientX, y: e.clientY }); }}>
        <MoreHorizontal size={13} /></button>
    </div>
  );

  if (collapsed) {
    return (
      <aside className="sidebar collapsed">
        <div className="sidebar-scroll">
          <button className="icon-btn" title="展开侧栏" onClick={toggleCollapse}><PanelLeftOpen size={16} /></button>
          <button className="icon-btn new-chat-icon" title="新建对话" onClick={newSession}><Plus size={16} /></button>
          {NAV.map(({ key, label, icon: Icon }) => (
            <button key={key} className={`icon-btn nav-icon ${view === key ? 'active' : ''}`}
              title={label} onClick={() => setView(key)}><Icon size={16} /></button>
          ))}
        </div>
      </aside>
    );
  }

  return (
    <aside className="sidebar" ref={asideRef} style={{ width }}>
      <div className="sidebar-scroll">
        <div className="sidebar-top">
          <button className="new-chat-btn" onClick={newSession} title="新建对话">
            <Plus size={15} /> <span className="new-chat-label">新建对话</span>
            <span className="kbd-hint">Ctrl K 搜索</span>
          </button>
          <div className="row sidebar-top-icons">
            <button className={`icon-btn ${searchOn ? 'active' : ''}`} title="搜索会话（Ctrl+K）"
              onClick={() => { setSearchOn(!searchOn); requestAnimationFrame(() => searchRef.current?.focus()); }}>
              <Search size={15} /></button>
            <button className="icon-btn" title="收起侧栏" onClick={toggleCollapse}><PanelLeftClose size={15} /></button>
          </div>
        </div>
        {searchOn && (
          <div className="row sidebar-search">
            <Search size={13} className="faint" />
            <input ref={searchRef} className="input" placeholder="搜索会话标题…"
              value={q} onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Escape') { setQ(''); setSearchOn(false); } }} />
            {q && <button className="icon-btn" onClick={() => setQ('')}><X size={12} /></button>}
          </div>
        )}
        <div className="sidebar-nav">
          {NAV.map(({ key, label, icon: Icon }) => (
            <React.Fragment key={key}>
              {key === 'settings' && <div className="sidebar-nav-sep" />}
              <button className={`nav-item ${view === key ? 'active' : ''}`}
                onClick={() => setView(key)}>
                <Icon size={15} /> {label}
              </button>
            </React.Fragment>
          ))}
        </div>

        {pinnedSessions.length > 0 && <>
          <div className="sidebar-section"><Pin size={11} style={{ verticalAlign: -1 }} /> 置顶</div>
          {pinnedSessions.map(sessionRow)}
        </>}
        {groups.map((g) => (
          <React.Fragment key={g.name}>
            <div className="sidebar-section">{g.name}</div>
            {g.items.map(sessionRow)}
          </React.Fragment>
        ))}
        {filtered.length === 0 && (
          <div className="small faint" style={{ padding: '4px 10px' }}>
            {q ? `没有匹配「${q}」的会话` : '暂无会话'}
          </div>
        )}
      </div>
      <div className="sidebar-footer">
        <div className="account-card" onClick={() => setView('settings')} style={{ cursor: 'pointer' }}>
          <div className="avatar"><User size={14} /></div>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontWeight: 600, fontSize: 12 }} className="muted">{username}</div>
          </div>
          <span className={`badge ${auth.token ? 'ok' : ''}`}>{auth.token ? '云端' : '本地'}</span>
          <button className="icon-btn bell" title="通知中心"
            onClick={(e) => { e.stopPropagation(); setBellOn(!bellOn); markNoticesRead(); }}>
            <Bell size={14} />
            {unread > 0 && <span className="bell-dot" />}
          </button>
        </div>
        {bellOn && (
          <div className="bell-pop">
            <div className="row-between" style={{ padding: '6px 8px' }}>
              <strong style={{ fontSize: 12.5 }}>通知</strong>
              <button className="icon-btn" onClick={() => setBellOn(false)}><X size={13} /></button>
            </div>
            {notices.length === 0 && <div className="small faint" style={{ padding: '8px' }}>暂无通知</div>}
            {notices.slice(0, 12).map((n) => (
              <div key={n.id} className="bell-item">
                <span>{n.text}</span>
                <span className="small faint">{relTime(new Date(n.ts).toISOString())}</span>
              </div>
            ))}
          </div>
        )}
      </div>
      <div className="sidebar-resize" onMouseDown={startResize} title="拖拽调整侧栏宽度" />
      {menu && (() => {
        const s = sessions.find((x) => x.id === menu.id);
        if (!s) return null;
        return (
          <div className="ctx-menu" style={{ left: menu.x, top: menu.y }}
            onClick={(e) => e.stopPropagation()}>
            <button onClick={() => startRename(s)}><Pencil size={13} /> 重命名</button>
            <button onClick={() => togglePin(s.id)}>
              {pinned.includes(s.id) ? <PinOff size={13} /> : <Pin size={13} />}
              {pinned.includes(s.id) ? '取消置顶' : '置顶'}
            </button>
            <button className="danger" onClick={() => removeSession(s)}><Trash2 size={13} /> 删除会话</button>
          </div>
        );
      })()}
    </aside>
  );
}