import React from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import remarkBreaks from '../../api/remarkBreaks';
import { workspaceRelative, workspaceSiteFileUrl } from '../../api/client';
import { basenameOf } from './utils';

/** 把 Markdown 里的相对图片路径按所在目录换算成 sidecar /workspace/site 地址 */
function resolveRelativeAsset(mdPath: string, src: string): string {
  if (!src) return src;
  if (/^(https?:|data:|blob:|#)/i.test(src)) return src;
  try {
    const rel = workspaceRelative(mdPath).replace(/\\/g, '/');
    const dir = rel.includes('/') ? rel.replace(/[^/]*$/, '') : '';
    const clean = decodeURIComponent(src).replace(/\\/g, '/');
    const parts = (dir + clean).split('/');
    const out: string[] = [];
    for (const p of parts) {
      if (!p || p === '.') continue;
      if (p === '..') { out.pop(); continue; }
      out.push(p);
    }
    return workspaceSiteFileUrl(out.join('/'));
  } catch {
    return src;
  }
}

/** Markdown 渲染预览（GFM 表格/任务列表 + 软换行；相对图片走工作区托管地址） */
export default function MarkdownPreview({ text, path }: { text: string; path?: string }) {
  const mdPath = path || basenameOf(path || 'doc.md');
  return (
    <div className="artifact-md markdown-preview">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkBreaks]}
        components={{
          // 外链在系统浏览器打开：主进程 setWindowOpenHandler 会拦 target=_blank 并交给 shell.openExternal
          a: ({ node, ...props }) => (
            <a {...props} target="_blank" rel="noreferrer" />
          ) as any,
          img: ({ node, src, alt, ...props }) => (
            <img
              {...(props as any)}
              src={typeof src === 'string' ? resolveRelativeAsset(mdPath, src) : src}
              alt={alt || ''}
            />
          ) as any,
        }}
      >
        {text || ''}
      </ReactMarkdown>
    </div>
  );
}
