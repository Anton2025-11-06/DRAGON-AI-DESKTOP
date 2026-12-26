import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Bot, Blocks, BookOpen, Plug, Search, Check, Loader2, X,
} from 'lucide-react';
import { api, type ComposerChip } from '../api/client';
import { useAppStore } from '../store/useAppStore';

/**
 * 统一资源选择面板：@ / 快捷召唤与「添加资源」按钮共用同一套 UI 与数据源。
 * - 顶部搜索框 + 横向分类 tab（全部/智能体/技能/连接器/知识库）
 * - 键盘：↑↓ 移动高亮 · ←→ 切换分类 · 空格 勾选/取消 · Enter 结束选择 · Esc 关闭
 * - 勾选即时写入 chips（输入框内依次展示），Enter/Esc 收起面板
 *
 * 只选能被「挂载」的能力类资源：平台工具由运行时内置或云端下发，用户侧无可选项；
 * 附件是随消息带出的文件而不是资源，走输入框的附件按钮与 Ctrl+V。
 */
export type SummonTab = 'all' | 'agent' | 'skill' | 'mcp' | 'kb';

const TABS: { key: SummonTab; label: string; icon: any }[] = [
  { key: 'all', label: '全部', icon: Search },
  { key: 'agent', label: '智能体', icon: Bot },
  { key: 'skill', label: '技能', icon: Blocks },
  { key: 'mcp', label: '连接器', icon: Plug },
  { key: 'kb', label: '知识库', icon: BookOpen },
];

const GROUP_LABEL: Record<string, string> = {
  skill: '技能', mcp: '连接器', kb: '知识库', agent: '智能体',
};

interface Item {
  key: string;
  id?: number;
  name: string;
  description?: string;
  source: string;
  mode?: string;
  group: string;
}

export default function ResourceSummon({ open, initialQuery = '', onClose }: {
  open: boolean;
  initialQuery?: string;
  onClose: () => void;
}) {
  const { mode, chips, notify } = useAppStore();
  const [tab, setTab] = useState<SummonTab>('all');
  const [q, setQ] = useState(initialQuery);
  const [items, setItems] = useState<Item[]>([]);
  const [loading, setLoading] = useState(false);
  const [idx, setIdx] = useState(0);
  const boxRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open) return;
    setQ(initialQuery);
    setIdx(0);
    setTab('all');
    requestAnimationFrame(() => searchRef.current?.focus());
    let dead = false;
    setLoading(true);
    (async () => {
      try {
        const kinds = ['skill', 'mcp', 'kb'];
        const groups = await Promise.all(kinds.map((k) => api.options(k, mode)
          .then((r) => (r.items || []).map((it: any) => ({
            key: `${k}:${it.mode || ''}:${it.id}`,
            id: it.id, name: it.name, description: it.description || it.code || '',
            source: k, mode: it.mode, group: GROUP_LABEL[k],
          })))
          .catch(() => [])));
        let agents: Item[] = [];
        try {
          const res = mode === 'local' ? await api.orchAgents() : await api.orchAgentsCloudOptions();
          agents = (res.items || []).map((r: any) => ({
            key: `agent:${r.mode || ''}:${r.id}`,
            id: r.id, name: r.name, description: r.purpose || '',
            source: 'agent', mode: r.mode, group: GROUP_LABEL.agent,
          }));
        } catch { /* 智能体拉不到不影响其余候选 */ }
        if (!dead) setItems([...agents, ...groups.flat()]);
      } catch (e: any) {
        if (!dead) notify(`加载候选失败：${e.message}`);
      } finally {
        if (!dead) setLoading(false);
      }
    })();
    return () => { dead = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, mode]);

  const mounted = (it: Item) => chips.some((c) => c.key === it.key);

  /**
   * 勾选/取消一个资源：走 store 的 addChip/removeChipFromDraft，
   * 让 ChatView 把标签插到光标处（或从文本里摘掉），而不是只堆在列表末尾。
   */
  const toggle = (it: Item) => {
    const st = useAppStore.getState();
    if (st.chips.some((c) => c.key === it.key)) {
      st.removeChipFromDraft(it.key);
      return;
    }
    const chip: ComposerChip = {
      key: it.key, name: it.name, source: it.source as any, id: it.id, mode: it.mode as any,
    };
    st.addChip(chip);
  };

  const filtered = useMemo(() => items.filter((it) => {
    if (tab !== 'all' && it.source !== tab) return false;
    if (!q) return true;
    const s = q.toLowerCase();
    return (it.name || '').toLowerCase().includes(s)
      || (it.description || '').toLowerCase().includes(s)
      || (it.group || '').toLowerCase().includes(s);
  }), [items, tab, q]);

  useEffect(() => { setIdx(0); }, [tab, q]);

  const counts = useMemo(() => {
    const m: Record<string, number> = { all: items.length };
    for (const it of items) m[it.source] = (m[it.source] || 0) + 1;
    return m;
  }, [items]);

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') { e.preventDefault(); onClose(); return; }
    if (e.key === 'Enter') { e.preventDefault(); onClose(); return; }
    if (e.key === ' ') {
      e.preventDefault();
      const it = filtered[Math.min(idx, filtered.length - 1)];
      if (it) toggle(it);
      return;
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setIdx((i) => Math.min(i + 1, filtered.length - 1));
      return;
    }
    if (e.key === 'ArrowUp') { e.preventDefault(); setIdx((i) => Math.max(i - 1, 0)); return; }
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      e.preventDefault();
      const order = TABS.map((t) => t.key);
      const cur = order.indexOf(tab);
      const next = e.key === 'ArrowRight'
        ? (cur + 1) % order.length : (cur - 1 + order.length) % order.length;
      setTab(order[next]);
    }
  };

  // 展示区（列表项 / 分类 tab / 底部提示 / 空白）不是可聚焦控件：鼠标点上去后浏览器会把焦点
  // 丢到 body，面板根上的 onKeyDown 就再收不到 ↑↓←→、空格、Enter、Esc。点完把焦点交还搜索框，
  // 键盘导航与 Esc 关闭始终可用；不 preventDefault，点滚动条 / 选字不受影响。
  const keepSearchFocus = (e: React.MouseEvent) => {
    const t = e.target as HTMLElement | null;
    if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA')) return;
    const el = searchRef.current;
    if (el && document.activeElement !== el) el.focus({ preventScroll: true });
  };

  // 高亮项滚进视野
  useEffect(() => {
    const el = boxRef.current?.querySelector<HTMLElement>(`[data-idx="${idx}"]`);
    el?.scrollIntoView({ block: 'nearest' });
  }, [idx]);

  // 激活分类 tab 滚进视野：←→ 切到可视区外的 tab 时用户要能看到当前分类
  useEffect(() => {
    const el = boxRef.current?.querySelector<HTMLElement>(`.summon-tab.on`);
    el?.scrollIntoView({ inline: 'nearest', block: 'nearest' });
  }, [tab]);

  if (!open) return null;
  // 附件不记入资源计数：它是随消息带出的文件，不是挂载能力
  const checkedCount = chips.filter((c) => c.source !== 'attachment').length;

  return (
    <div className="summon-pop unified" ref={boxRef} onKeyDown={onKey} onClick={keepSearchFocus}>
      <div className="summon-search row">
        <Search size={14} className="faint" />
        <input ref={searchRef} className="input" value={q}
          placeholder="搜索资源名称 / 描述…"
          onChange={(e) => setQ(e.target.value)} />
        <button type="button" className="icon-btn summon-close" title="关闭（Esc）"
          aria-label="关闭资源面板" onClick={onClose}>
          <X size={14} />
        </button>
      </div>
      <div className="summon-tabs" role="tablist">
        {TABS.map((t) => (
          <button key={t.key} role="tab" aria-selected={tab === t.key}
            className={`summon-tab ${tab === t.key ? 'on' : ''}`}
            onClick={() => setTab(t.key)}>
            <t.icon size={12} /> {t.label}
            <span className="summon-count">{counts[t.key] || 0}</span>
          </button>
        ))}
      </div>
      <div className="summon-list">
        {loading ? (
          <div className="row muted" style={{ padding: 18, justifyContent: 'center' }}>
            <Loader2 size={14} className="spin" /> 加载中…
          </div>
        ) : filtered.length === 0 ? (
          <div className="small faint" style={{ padding: 18, textAlign: 'center' }}>
            {q ? `没有匹配「${q}」的资源` : '该分类暂无可选项，可到对应管理页创建或同步云端'}
          </div>
        ) : filtered.map((it, i) => (
          <div key={it.key} data-idx={i}
            className={`summon-item ${i === idx ? 'on' : ''} ${mounted(it) ? 'checked' : ''}`}
            onMouseEnter={() => setIdx(i)}
            onClick={() => toggle(it)}>
            <span className={`summon-check ${mounted(it) ? 'on' : ''}`}>
              {mounted(it) && <Check size={11} />}
            </span>
            <span className="summon-name" title={it.name}>{it.name}</span>
            <span className="summon-group">{it.group}</span>
            {it.description && <span className="summon-desc" title={it.description}>{it.description}</span>}
          </div>
        ))}
      </div>
      <div className="summon-foot">
        <span>↑↓ 选择 · ←→ 分类 · 空格 勾选 · Enter 结束</span>
        <span className="summon-checked">已选 {checkedCount} 项</span>
      </div>
    </div>
  );
}