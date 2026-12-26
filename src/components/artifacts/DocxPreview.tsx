import React, { useEffect, useRef, useState } from 'react';
import { AlertTriangle, Loader2 } from 'lucide-react';
import { api } from '../../api/client';

/**
 * Word 文档预览（docx-preview 渲染成 HTML 分页）：
 * 通过 /workspace/raw 取字节（带 watch 版本号绕过缓存），支持页眉页脚/脚注/批注，
 * 文档写入后自动重新渲染。深色主题下给页面容器罩一层纸面阴影，正文保持白底黑字。
 */
export default function DocxPreview({ path, rev }: { path: string; rev: string }) {
  const hostRef = useRef<HTMLDivElement>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    let dead = false;
    const host = hostRef.current;
    if (!host) return undefined;
    setLoading(true);
    setError('');
    (async () => {
      try {
        const resp = await fetch(api.workspaceRawUrl(path, rev), { cache: 'no-store' });
        if (!resp.ok) throw new Error(`读取失败 HTTP ${resp.status}`);
        const buf = await resp.arrayBuffer();
        if (buf.byteLength === 0) throw new Error('文件内容为空');
        const { renderAsync } = await import('docx-preview');
        if (dead) return;
        await renderAsync(buf, host, undefined, {
          className: 'docx',
          inWrapper: true,
          ignoreWidth: false,
          ignoreHeight: false,
          ignoreFonts: false,
          breakPages: true,
          renderHeaders: true,
          renderFooters: true,
          renderFootnotes: true,
          renderEndnotes: true,
          renderComments: true,
          renderChanges: false,
          useBase64URL: true,
          trimXmlDeclaration: true,
          experimental: false,
          debug: false,
          ignoreLastRenderedPageBreak: false,
        });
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
      host.innerHTML = '';
    };
  }, [path, rev]);

  return (
    <div className="docx-preview-wrap">
      <div className="docx-preview-host" ref={hostRef} />
      {loading && !error && (
        <div className="artifact-overlay">
          <Loader2 size={16} className="spin" /> 正在解析 Word 文档…
        </div>
      )}
      {error && (
        <div className="artifact-note err">
          <AlertTriangle size={14} /> Word 文档解析失败：{error}
        </div>
      )}
    </div>
  );
}
