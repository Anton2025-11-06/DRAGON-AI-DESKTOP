import React, { useEffect, useRef, useState } from 'react';
import { AlertTriangle, Loader2 } from 'lucide-react';
import { api } from '../../api/client';

/**
 * PPTX 演示文稿预览（pptx-preview list 模式：全部幻灯片纵向排列）：
 * 通过 /workspace/raw 取字节；宽高按容器实测尺寸计算，全屏/拖宽后按需重排。
 */
export default function PptxPreview({ path, rev }: { path: string; rev: string }) {
  const hostRef = useRef<HTMLDivElement>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [layoutTick, setLayoutTick] = useState(0);

  useEffect(() => {
    const host = hostRef.current;
    if (!host || typeof ResizeObserver === 'undefined') return undefined;
    let lastW = host.clientWidth;
    let timer = 0;
    const ob = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect?.width || 0;
      if (Math.abs(w - lastW) < 48) return;
      lastW = w;
      if (timer) window.clearTimeout(timer);
      timer = window.setTimeout(() => setLayoutTick((t) => t + 1), 280);
    });
    ob.observe(host);
    return () => {
      if (timer) window.clearTimeout(timer);
      ob.disconnect();
    };
  }, []);

  useEffect(() => {
    let dead = false;
    const host = hostRef.current;
    if (!host) return undefined;
    setLoading(true);
    setError('');
    let previewer: any = null;
    (async () => {
      try {
        const resp = await fetch(api.workspaceRawUrl(path, rev), { cache: 'no-store' });
        if (!resp.ok) throw new Error(`读取失败 HTTP ${resp.status}`);
        const buf = await resp.arrayBuffer();
        if (buf.byteLength === 0) throw new Error('文件内容为空');
        const mod: any = await import('pptx-preview');
        const init = mod.init || mod.default?.init || mod.default;
        if (dead) return;
        const rect = host.getBoundingClientRect();
        const width = Math.max(320, Math.min(960, Math.round(rect.width || 720) - 24));
        const height = Math.max(420, Math.min(900, Math.round(window.innerHeight - 260)));
        host.innerHTML = '';
        previewer = init(host, { width, height, mode: 'list' });
        await previewer.preview(buf);
        if (!dead) setLoading(false);
      } catch (e: any) {
        if (!dead) {
          setLoading(false);
          setError(String(e?.message || e));
        }
      }
    })();
    return () => {
      dead = true;
      try { previewer?.destroy?.(); } catch { /* 已销毁 */ }
      host.innerHTML = '';
    };
  }, [path, rev, layoutTick]);

  return (
    <div className="pptx-preview-wrap">
      <div className="pptx-preview-host" ref={hostRef} />
      {loading && !error && (
        <div className="artifact-overlay">
          <Loader2 size={16} className="spin" /> 正在解析演示文稿…
        </div>
      )}
      {error && (
        <div className="artifact-note err">
          <AlertTriangle size={14} /> 演示文稿解析失败：{error}
        </div>
      )}
    </div>
  );
}
