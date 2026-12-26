import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AppWindow, Copy, ExternalLink, Files, FolderOpen, Loader2, Maximize2, Minimize2,
  MoreHorizontal, PanelRightClose, Plus, RefreshCw, Save, X,
} from 'lucide-react';
import { api, ensureWorkspaceRoot, openLocalPath } from '../api/client';
import { copyText, useAppStore } from '../store/useAppStore';
import ArtifactPreview from './artifacts/ArtifactPreview';
import FileTypeIcon from './artifacts/FileTypeIcon';

interface PickFile { path: string; name: string; dir?: string; }

/**
 * 右侧产物工作台（对标 WorkBuddy artifacts-workbench）：
 * - 顶部多标签（上限 10，由 store 淘汰最老非当前标签），可关闭 / 中键关闭；
 * - 左缘拖宽（记住宽度）、收起成窄条（rail）、全屏；
 * - 「+」从工作区挑文件开新标签；更多菜单：独立窗口 / 另存为 / 默认程序打开 /
 *   资源管理器显示 / 复制路径 / 关闭标签；
 * - 主体按当前标签渲染 ArtifactPreview（key=path，换标签即重建 watcher）。
 */
export default function ArtifactWorkbench() {
  const {
    artifactTabs, activeArtifactPath, artifactPanelWidth, artifactPanelFullscreen,
    artifactPanelCollapsed, setActiveArtifact, closeArtifactTab, closeAllArtifactTabs,
    openArtifact, toggleArtifactFullscreen, setArtifactPanelCollapsed, setArtifactPanelWidth,
    notify,
  } = useAppStore();

  const rootRef = useRef<HTMLElement>(null);
  const [refreshTick, setRefreshTick] = useState(0);
  const [pop, setPop] = useState<'picker' | 'menu' | null>(null);
  const [pickerQuery, setPickerQuery] = useState('');
  const [picker, setPicker] = useState<{ loading: boolean; error?: string; files: PickFile[] }>({
    loading: false, files: [],
  });

  const active = artifactTabs.find((t) => t.path === activeArtifactPath)
    || artifactTabs[0] || null;

  // 点击面板外关闭浮层（菜单项 / 标签点击会自己 setPop(null)）
  useEffect(() => {
    if (!pop) return undefined;
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node | null;
      if (t && rootRef.current?.contains(t)) return;
      setPop(null);
    };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [pop]);

  // Esc 关浮层；全屏下 Esc 退出全屏
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      if (pop) { setPop(null); e.stopPropagation(); return; }
      if (artifactPanelFullscreen) toggleArtifactFullscreen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [pop, artifactPanelFullscreen, toggleArtifactFullscreen]);

  const loadPicker = useCallback(async () => {
    setPicker({ loading: true, files: [] });
    try {
      const root = await ensureWorkspaceRoot();
      if (!root) throw new Error('拿不到本地工作区路径');
      const out: PickFile[] = [];
      const seen = new Set<string>();
      const collect = async (dirPath: string, dirLabel?: string): Promise<any[]> => {
        try {
          const res = await api.workspaceFiles(dirPath);
          const base = String(res?.current_path || dirPath).replace(/[\\/]+$/, '');
          const items: any[] = res?.items || [];
          for (const it of items) {
            if (it?.type !== 'file') continue;
            const p = `${base}\\${it.name}`;
            if (seen.has(p)) continue;
            seen.add(p);
            out.push({ path: p, name: String(it.name), dir: dirLabel });
          }
          return items;
        } catch {
          return [];
        }
      };
      const rootItems = await collect(root);
      // output / outputs 目录优先，其次根目录其余文件
      const outDirs = rootItems.filter((it) => it?.type === 'dir' && /^outputs?$/i.test(String(it.name)));
      for (const d of outDirs) await collect(`${String(root).replace(/[\\/]+$/, '')}\\${d.name}`, d.name);
      out.sort((a, b) => (a.dir ? 0 : 1) - (b.dir ? 0 : 1) || a.name.localeCompare(b.name));
      setPicker({ loading: false, files: out.slice(0, 300) });
    } catch (e: any) {
      setPicker({ loading: false, error: String(e?.message || e), files: [] });
    }
  }, []);

  const filtered = useMemo(() => {
    const q = pickerQuery.trim().toLowerCase();
    if (!q) return picker.files;
    return picker.files.filter((f) => f.name.toLowerCase().includes(q)
      || (f.dir || '').toLowerCase().includes(q));
  }, [picker.files, pickerQuery]);

  const startResize = (e: React.MouseEvent) => {
    e.preventDefault();
    if (artifactPanelFullscreen) return;
    const startX = e.clientX;
    const startW = rootRef.current?.getBoundingClientRect().width || 560;
    let latest = startW;
    let raf = 0;
    document.body.classList.add('resizing-artifact');
    const onMove = (ev: MouseEvent) => {
      latest = Math.max(320, Math.min(Math.max(360, window.innerWidth - 320), startW + (startX - ev.clientX)));
      if (raf) return;
      raf = window.requestAnimationFrame(() => { raf = 0; setArtifactPanelWidth(latest); });
    };
    const onUp = () => {
      if (raf) window.cancelAnimationFrame(raf);
      document.body.classList.remove('resizing-artifact');
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      setArtifactPanelWidth(latest);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };

  const openStandalone = () => {
    if (!active) return;
    if (active.remote) { notify('云端产物不支持在独立窗口打开'); return; }
    const bridge = window.dragonDesktop;
    if (!bridge?.openStandaloneArtifact) { notify('只有桌面端支持独立窗口预览'); return; }
    void bridge.openStandaloneArtifact({ path: active.path, name: active.name })
      .then((r) => { if (!r?.ok) notify(r?.message || '打开独立窗口失败'); });
  };
  const saveCopy = () => {
    if (!active) return;
    if (active.remote) { notify('云端产物不支持另存为'); return; }
    const bridge = window.dragonDesktop;
    if (!bridge?.saveCopy) { notify('只有桌面端支持另存为'); return; }
    void bridge.saveCopy(active.path, active.name).then((r) => {
      if (r?.ok) notify(`已另存为 ${r.path || active.name}`);
      else if (!r?.canceled) notify(r?.message || '另存失败');
    });
  };
  const openDefault = () => {
    if (!active) return;
    if (active.remote) { notify('云端产物在本机没有对应文件'); return; }
    void openLocalPath(active.path).then((r) => { if (!r.ok) notify(r.message || '打开失败'); });
  };
  const reveal = () => {
    if (!active || active.remote) return;
    void openLocalPath(active.path, true).then((r) => { if (!r.ok) notify(r.message || '定位失败'); });
  };
  const copyPath = () => {
    if (!active) return;
    void copyText(active.path).then((ok) => notify(ok ? '路径已复制' : '复制失败，请手动选中'));
  };

  if (!artifactTabs.length) return null;

  if (artifactPanelCollapsed) {
    return (
      <aside className="artifact-rail" title="展开产物预览">
        <button className="artifact-rail-btn" onClick={() => setArtifactPanelCollapsed(false)}>
          <Files size={16} />
          {artifactTabs.length > 0 && <span className="artifact-rail-count">{artifactTabs.length}</span>}
        </button>
        <span className="artifact-rail-label">产物</span>
      </aside>
    );
  }

  const fallbackW = Math.max(420, Math.min(720, Math.round(window.innerWidth * 0.42)));
  const width = artifactPanelWidth || fallbackW;
  const full = artifactPanelFullscreen;

  return (
    <aside ref={rootRef} className={`artifact-wb ${full ? 'full' : ''}`}
      style={full ? undefined : { width }}>
      {!full && <div className="artifact-resizer" title="拖动调整宽度" onMouseDown={startResize} />}
      <div className="artifact-wb-head">
        <div className="artifact-wb-tabs" role="tablist">
          {artifactTabs.map((t) => (
            <div key={t.path} role="tab" aria-selected={active?.path === t.path}
              className={`artifact-tab ${active?.path === t.path ? 'active' : ''}`}
              title={t.path}
              onClick={() => { setActiveArtifact(t.path); setPop(null); }}
              onMouseDown={(e) => { if (e.button === 1) { e.preventDefault(); closeArtifactTab(t.path); } }}>
              <FileTypeIcon name={t.name} path={t.path} size={13} />
              <span className="artifact-tab-name">{t.name}</span>
              {t.live && <span className="live-dot artifact-tab-live" title="生成中，实时刷新" />}
              <button className="artifact-tab-x" title="关闭标签"
                onClick={(e) => { e.stopPropagation(); closeArtifactTab(t.path); }}>
                <X size={11} />
              </button>
            </div>
          ))}
        </div>
        <div className="artifact-wb-tools">
          <div className="artifact-tool-wrap">
            <button className={`icon-btn ${pop === 'picker' ? 'active' : ''}`} title="打开工作区里的其他文件"
              onClick={() => {
                const next = pop === 'picker' ? null : 'picker';
                setPop(next);
                if (next === 'picker') { setPickerQuery(''); void loadPicker(); }
              }}>
              <Plus size={15} />
            </button>
            {pop === 'picker' && (
              <div className="artifact-pop artifact-picker">
                <div className="artifact-pop-head">
                  <input className="input" autoFocus placeholder="筛选工作区文件…"
                    value={pickerQuery} onChange={(e) => setPickerQuery(e.target.value)} />
                </div>
                <div className="artifact-pop-scroll">
                  {picker.loading && (
                    <div className="artifact-pop-note"><Loader2 size={13} className="spin" /> 正在读取工作区文件…</div>
                  )}
                  {!picker.loading && picker.error && <div className="artifact-pop-note err">{picker.error}</div>}
                  {!picker.loading && !picker.error && filtered.length === 0 && (
                    <div className="artifact-pop-note">{picker.files.length ? '没有匹配的文件' : '工作区里没有可选文件'}</div>
                  )}
                  {!picker.loading && filtered.map((f) => (
                    <button key={f.path} className="artifact-pick-item" title={f.path}
                      onClick={() => {
                        setPop(null);
                        openArtifact({ path: f.path, name: f.name });
                      }}>
                      <FileTypeIcon name={f.name} size={13} />
                      <span className="artifact-pick-name">{f.name}</span>
                      {f.dir && <span className="artifact-pick-dir">{f.dir}</span>}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
          <button className="icon-btn" title="重新载入当前预览" onClick={() => setRefreshTick((t) => t + 1)}>
            <RefreshCw size={13} />
          </button>
          <button className="icon-btn" title="收起右侧面板" onClick={() => setArtifactPanelCollapsed(true)}>
            <PanelRightClose size={14} />
          </button>
          <button className="icon-btn" title={full ? '退出全屏（Esc）' : '全屏预览'}
            onClick={() => { setPop(null); toggleArtifactFullscreen(); }}>
            {full ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
          </button>
          <div className="artifact-tool-wrap">
            <button className={`icon-btn ${pop === 'menu' ? 'active' : ''}`} title="更多操作"
              onClick={() => setPop(pop === 'menu' ? null : 'menu')}>
              <MoreHorizontal size={15} />
            </button>
            {pop === 'menu' && active && (
              <div className="artifact-pop artifact-menu">
                <button onClick={() => { setPop(null); openStandalone(); }}>
                  <AppWindow size={13} /> 在独立窗口打开
                </button>
                <button onClick={() => { setPop(null); saveCopy(); }}>
                  <Save size={13} /> 另存为…
                </button>
                {!active.remote && (
                  <button onClick={() => { setPop(null); openDefault(); }}>
                    <ExternalLink size={13} /> 用默认程序打开
                  </button>
                )}
                {!active.remote && (
                  <button onClick={() => { setPop(null); reveal(); }}>
                    <FolderOpen size={13} /> 在资源管理器中显示
                  </button>
                )}
                <button onClick={() => { setPop(null); copyPath(); }}>
                  <Copy size={13} /> 复制路径
                </button>
                <div className="artifact-menu-sep" />
                <button onClick={() => { setPop(null); closeArtifactTab(active.path); }}>
                  <X size={13} /> 关闭此标签
                </button>
                <button onClick={() => { setPop(null); closeAllArtifactTabs(); }}>
                  <X size={13} /> 关闭全部标签
                </button>
              </div>
            )}
          </div>
        </div>
      </div>
      <div className="artifact-wb-body">
        {active ? (
          <ArtifactPreview key={active.path} path={active.path} name={active.name}
            remote={active.remote} live={active.live} reloadToken={refreshTick} />
        ) : (
          <div className="artifact-note" style={{ padding: 20 }}>没有打开的产物</div>
        )}
      </div>
    </aside>
  );
}
