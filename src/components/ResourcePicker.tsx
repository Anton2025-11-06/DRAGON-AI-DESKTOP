import React, { useEffect, useState } from 'react';
import { X, Search } from 'lucide-react';
import { api, type ComposerChip } from '../api/client';
import { useAppStore, type ViewKey } from '../store/useAppStore';

// 只算能被「挂载」的能力类资源：平台工具无可选项，附件是文件不是资源
type Tab = 'skill' | 'mcp' | 'kb' | 'agent';

const TABS: { key: Tab; label: string }[] = [
  { key: 'skill', label: '技能' }, { key: 'mcp', label: '连接器 / MCP' },
  { key: 'kb', label: '知识库' }, { key: 'agent', label: '智能体' },
];

/** 空态时把用户送到能创建该资源的页面，而不是一句「先到对应页面创建」 */
const EMPTY_CTA: Record<Tab, { view: ViewKey; label: string } | null> = {
  skill: { view: 'skills', label: '去技能仓库创建' },
  mcp: { view: 'connectors', label: '去连接器页添加' },
  kb: { view: 'knowledge', label: '去知识库页查看' },
  agent: { view: 'agents', label: '去编排页创建' },
};

export default function ResourcePicker({ onClose }: { onClose: () => void }) {
  const { mode, chips, notify, setView } = useAppStore();
  const [tab, setTab] = useState<Tab>('skill');
  const [items, setItems] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [q, setQ] = useState('');

  const load = async () => {
    setLoading(true);
    try {
      if (tab === 'agent' && mode === 'local') {
        const res = await api.orchAgents();
        setItems((res.items || []).map((r: any) => ({
          id: r.id, name: r.name, description: r.purpose || r.config?.purpose || '',
          mode: r.mode, chipSource: 'agent',
        })));
      } else if (tab === 'agent') {
        const res = await api.orchAgentsCloudOptions();
        setItems((res.items || []).map((r: any) => ({
          id: r.id, name: r.name, description: r.purpose || '',
          mode: r.mode, chipSource: 'agent',
        })));
      } else {
        const res = await api.options(tab, mode);
        setItems((res.items || []).map((r: any) => ({
          ...r, chipSource: tab === 'mcp' ? 'mcp' : tab,
        })));
      }
    } catch (e: any) {
      notify(`加载候选失败：${e.message}`);
      setItems([]);
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => { load(); setQ(''); }, [tab, mode]);

  const chipKey = (item: any) => `${item.chipSource}:${item.mode || ''}:${item.id}`;
  const mounted = (item: any) => chips.some((c) => c.key === chipKey(item));

  const pickItem = (item: any) => {
    const key = chipKey(item);
    if (chips.some((c) => c.key === key)) return;
    // 走 store.addChip 而不是只写 chips：资源作为内联标签落进输入文本，退格删得掉
    useAppStore.getState().addChip({
      key, name: item.name, source: item.chipSource, id: item.id,
      mode: item.mode,
    });
    onClose();
  };

  const filtered = items.filter((it) => !q
    || (it.name || '').toLowerCase().includes(q.toLowerCase())
    || (it.description || '').toLowerCase().includes(q.toLowerCase()));
  const cta = EMPTY_CTA[tab];

  return (
    <div className="modal-mask" onClick={onClose}>
      <div className="modal picker-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <strong>添加本轮能力 / 资源</strong>
          <button className="icon-btn" onClick={onClose}><X size={16} /></button>
        </div>
        <div className="modal-body picker-body">
          <div className="tabs">
            {TABS.map((t) => (
              <button key={t.key} className={`tab ${tab === t.key ? 'active' : ''}`}
                onClick={() => setTab(t.key)}>{t.label}</button>
            ))}
          </div>
          {(
            <>
              <div className="row picker-search">
                <Search size={14} className="faint" />
                <input className="input" placeholder={`搜索${TABS.find((t) => t.key === tab)?.label || ''}名称 / 描述`}
                  value={q} onChange={(e) => setQ(e.target.value)} />
              </div>
              <div className="picker-list">
                {loading ? <div className="muted" style={{ padding: 20 }}>加载中...</div> :
                  filtered.length === 0 ? (
                    <div className="col" style={{ alignItems: 'center', padding: '26px 0', gap: 10 }}>
                      <div className="muted">{q ? `没有匹配「${q}」的候选` : '暂无可选项'}</div>
                      {!q && cta && (
                        <button className="btn sm" onClick={() => { setView(cta.view); onClose(); }}>
                          {cta.label}
                        </button>
                      )}
                    </div>
                  ) : filtered.map((it) => (
                    <div key={`${it.chipSource}-${it.id}-${it.mode || ''}`} className="option-row"
                      onClick={() => pickItem(it)}>
                      <input type="checkbox" readOnly checked={mounted(it)} />
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div style={{ fontWeight: 600 }}>{it.name}
                          {it.mode && <span className="badge" style={{ marginLeft: 8 }}>{it.mode}</span>}
                          {it.source === 'builtin'
                            ? <span className="badge" style={{ marginLeft: 8 }}>内置</span>
                            : it.type && <span className="badge" style={{ marginLeft: 8 }}>{it.type}</span>}
                        </div>
                        <div className="small faint clamp2" title={it.description || it.code || ''}>
                          {it.description || it.code || ''}
                        </div>
                      </div>
                    </div>
                  ))}
              </div>
            </>
          )}
        </div>
        <div className="modal-foot">
          <span className="small faint" style={{ marginRight: 'auto' }}>勾选后随下一条消息生效 · 附件用输入框的回形针或 Ctrl+V</span>
          <button className="btn" onClick={onClose}>关闭</button>
        </div>
      </div>
    </div>
  );
}