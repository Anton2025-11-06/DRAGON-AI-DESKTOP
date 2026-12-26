import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle, Copy, ExternalLink, FolderOpen, Loader2, RefreshCw, Save, X,
} from 'lucide-react';
import { ensureWorkspaceRoot, initClient, openLocalPath } from '../api/client';
import { copyText } from '../store/useAppStore';
import ArtifactPreview from './artifacts/ArtifactPreview';
import FileTypeIcon from './artifacts/FileTypeIcon';
import { basenameOf } from './artifacts/utils';

/**
 * 独立预览窗口（Electron 主进程 openStandaloneArtifact 加载
 * ?artifactStandalone=1&path=&name=）：不初始化主应用 store，只做
 * 主题同步 → initClient → ensureWorkspaceRoot → ArtifactPreview，
 * 头部保留刷新 / 另存为 / 默认程序打开 / 资源管理器 / 复制路径 / 关闭。
 */
export default function StandaloneArtifact({ path, name }: { path: string; name?: string }) {
  const displayName = (name || '').trim() || basenameOf(path) || '产物预览';
  const [ready, setReady] = useState(false);
  const [error, setError] = useState('');
  const [tick, setTick] = useState(0);
  const [toast, setToast] = useState('');
  const toastTimer = useRef(0);

  const notify = useCallback((msg: string) => {
    setToast(msg);
    if (toastTimer.current) window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(''), 2400);
  }, []);

  // 主窗口切主题时写 localStorage，独立窗口跟着同步
  useEffect(() => {
    const apply = (theme: string | null) => {
      document.body.classList.toggle('light', theme === 'light');
    };
    try { apply(localStorage.getItem('dragon-theme')); } catch { /* ignore */ }
    const onStorage = (e: StorageEvent) => {
      if (e.key === 'dragon-theme') apply(e.newValue);
    };
    window.addEventListener('storage', onStorage);
    return () => {
      window.removeEventListener('storage', onStorage);
      if (toastTimer.current) window.clearTimeout(toastTimer.current);
    };
  }, []);

  useEffect(() => {
    let dead = false;
    (async () => {
      try {
        if (!path) throw new Error('缺少要预览的文件路径');
        await initClient();
        await ensureWorkspaceRoot();
        if (!dead) setReady(true);
      } catch (e: any) {
        if (!dead) setError(String(e?.message || e));
      }
    })();
    return () => { dead = true; };
  }, [path]);

  const closeSelf = () => {
    const bridge = window.dragonDesktop;
    if (bridge?.closeSelf) void bridge.closeSelf();
    else window.close();
  };
  const openDefault = () => {
    void openLocalPath(path).then((r) => { if (!r.ok) notify(r.message || '打开失败'); });
  };
  const reveal = () => {
    void openLocalPath(path, true).then((r) => { if (!r.ok) notify(r.message || '定位失败'); });
  };
  const saveCopy = () => {
    const bridge = window.dragonDesktop;
    if (!bridge?.saveCopy) { notify('只有桌面端支持另存为'); return; }
    void bridge.saveCopy(path, displayName).then((r) => {
      if (r?.ok) notify(`已另存为 ${r.path || displayName}`);
      else if (!r?.canceled) notify(r?.message || '另存失败');
    });
  };
  const copyPath = () => {
    void copyText(path).then((ok) => notify(ok ? '路径已复制' : '复制失败，请手动选中'));
  };

  return (
    <div className="standalone-shell">
      <header className="standalone-head">
        <div className="standalone-title">
          <FileTypeIcon name={displayName} path={path} size={15} />
          <strong title={displayName}>{displayName}</strong>
          <span className="mono faint standalone-path" title={path}>{path}</span>
        </div>
        <div className="standalone-acts">
          <button className="icon-btn" title="重新载入" onClick={() => setTick((t) => t + 1)}>
            <RefreshCw size={14} />
          </button>
          <button className="icon-btn" title="另存为…" onClick={saveCopy}><Save size={14} /></button>
          <button className="icon-btn" title="用默认程序打开" onClick={openDefault}><ExternalLink size={14} /></button>
          <button className="icon-btn" title="在资源管理器中显示" onClick={reveal}><FolderOpen size={14} /></button>
          <button className="icon-btn" title="复制路径" onClick={copyPath}><Copy size={14} /></button>
          <span className="standalone-sep" />
          <button className="icon-btn" title="关闭窗口" onClick={closeSelf}><X size={15} /></button>
        </div>
      </header>
      <div className="standalone-body">
        {error ? (
          <div className="artifact-note err" style={{ padding: 20 }}>
            <AlertTriangle size={15} /> {error}
          </div>
        ) : !ready ? (
          <div className="artifact-note" style={{ padding: 20 }}>
            <Loader2 size={15} className="spin" /> 正在连接本地运行时…
          </div>
        ) : (
          <ArtifactPreview path={path} name={displayName} reloadToken={tick} notify={notify} />
        )}
      </div>
      {toast && <div className="standalone-toast">{toast}</div>}
    </div>
  );
}
