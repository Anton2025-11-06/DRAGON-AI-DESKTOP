import React, { Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, Code2, ExternalLink, Eye, Loader2, RefreshCw } from 'lucide-react';
import {
  ensureWorkspaceRoot, getWorkspaceRoot, workspaceSiteFileUrl,
} from '../../api/client';
import { basenameOf, useAppTheme } from './utils';

const CodePreview = React.lazy(() => import('./CodePreview'));

/** 提取 HTML 里全部 <script> 的集合签名：签名一致才能靠 DOM patch 增量刷新 */
function scriptSignatureOfHtml(html: string): string {
  try {
    const doc = new DOMParser().parseFromString(html || '', 'text/html');
    return Array.from(doc.querySelectorAll('script')).map((s) => (
      `${s.getAttribute('src') || ''}|${s.getAttribute('type') || ''}|${s.textContent || ''}`
    )).join('\n/*--*/\n');
  } catch {
    return '__parse_error__';
  }
}

/**
 * HTML 交付物实时预览（对标 WorkBuddy HTML 实时预览）：
 *
 * - iframe 加载 sidecar 托管的 /workspace/site/<相对路径>?dragonLive=1，相对资源
 *   （css/js/图片/fetch）与 localStorage 都能正常工作；iframe 与渲染层异源，
 *   再加 sandbox 限制，不能碰宿主 preload / 顶栏；
 * - 文件一边写一边刷新：父窗口把最新 HTML postMessage 进 iframe，iframe 内
 *   实时客户端做增量 DOM morph（保留输入框内容/焦点/滚动）；只有脚本集合变了
 *   才做防抖整页重载，流式写脚本时不会反复闪；
 * - 顶部可切「预览 / 源码」（源码用 Monaco HTML 高亮）。
 */
export default function HtmlPreview({ path, text, live, reloadToken }: {
  path: string;
  text: string;
  live?: boolean;
  reloadToken?: number;
}) {
  const theme = useAppTheme();
  const [mode, setMode] = useState<'preview' | 'source'>('preview');
  const [rev, setRev] = useState(0);
  const [rootReady, setRootReady] = useState(() => !!getWorkspaceRoot());
  const [rootErr, setRootErr] = useState(false);
  const [loading, setLoading] = useState(true);
  const [flash, setFlash] = useState(false);

  const iframeRef = useRef<HTMLIFrameElement>(null);
  const latestTextRef = useRef(text);
  const loadedBaseRef = useRef(text);
  const loadedTextRef = useRef('');
  const readyRef = useRef(false);
  const patchTimerRef = useRef(0);
  const reloadTimerRef = useRef(0);
  const flashTimerRef = useRef(0);
  const lastReloadTokenRef = useRef(reloadToken ?? 0);

  latestTextRef.current = text;

  const clearTimers = useCallback(() => {
    if (patchTimerRef.current) { window.clearTimeout(patchTimerRef.current); patchTimerRef.current = 0; }
    if (reloadTimerRef.current) { window.clearTimeout(reloadTimerRef.current); reloadTimerRef.current = 0; }
  }, []);

  const flashUpdated = useCallback(() => {
    setFlash(true);
    if (flashTimerRef.current) window.clearTimeout(flashTimerRef.current);
    flashTimerRef.current = window.setTimeout(() => setFlash(false), 1400);
  }, []);

  const doReload = useCallback(() => {
    clearTimers();
    readyRef.current = false;
    loadedTextRef.current = '';
    loadedBaseRef.current = latestTextRef.current;
    setLoading(true);
    setRev((r) => r + 1);
  }, [clearTimers]);

  const sendPatch = useCallback((html: string) => {
    const win = iframeRef.current?.contentWindow;
    if (!win || !readyRef.current) return;
    try {
      win.postMessage({ type: 'dragon-html-update', html }, '*');
      loadedTextRef.current = html;
      flashUpdated();
    } catch {
      doReload();
    }
  }, [doReload, flashUpdated]);

  const scheduleApply = useCallback((html: string) => {
    if (patchTimerRef.current) { window.clearTimeout(patchTimerRef.current); patchTimerRef.current = 0; }
    if (reloadTimerRef.current) { window.clearTimeout(reloadTimerRef.current); reloadTimerRef.current = 0; }
    if (!readyRef.current) return;
    if (html === loadedTextRef.current) return;
    if (scriptSignatureOfHtml(html) !== scriptSignatureOfHtml(loadedTextRef.current)) {
      // 脚本集合变了：DOM patch 不会重新执行脚本，走防抖整页重载（流式写脚本时只重载一次）
      const wait = live ? 550 : 80;
      reloadTimerRef.current = window.setTimeout(() => {
        reloadTimerRef.current = 0;
        doReload();
      }, wait);
      return;
    }
    patchTimerRef.current = window.setTimeout(() => {
      patchTimerRef.current = 0;
      sendPatch(html);
    }, 90);
  }, [doReload, live, sendPatch]);

  const handleReady = useCallback(() => {
    if (readyRef.current) return;
    readyRef.current = true;
    // 以「触发这次载入时的文本」为 iframe 文档基准；载入期间若文本又更新了，就绪后补一次 patch
    const base = loadedBaseRef.current;
    loadedTextRef.current = base;
    setLoading(false);
    if (latestTextRef.current && latestTextRef.current !== base) {
      scheduleApply(latestTextRef.current);
    }
  }, [scheduleApply]);

  // 初始定位工作区根目录（HTML 站点 URL 需要把绝对路径换算成相对路径）
  useEffect(() => {
    if (getWorkspaceRoot()) { setRootReady(true); return undefined; }
    let dead = false;
    void ensureWorkspaceRoot()
      .then((root) => { if (!dead) { setRootReady(!!root); setRootErr(!root); } })
      .catch(() => { if (!dead) setRootErr(true); });
    return () => { dead = true; };
  }, []);

  // 文本更新 → 增量 patch / 必要时防抖重载
  useEffect(() => {
    latestTextRef.current = text;
    if (!readyRef.current) return;
    if (text === loadedTextRef.current) return;
    scheduleApply(text);
  }, [text, scheduleApply]);

  // 工作台「重新载入」按钮：外部 reloadToken 递增时整页重载
  useEffect(() => {
    const tok = reloadToken ?? 0;
    if (tok === lastReloadTokenRef.current) return;
    lastReloadTokenRef.current = tok;
    doReload();
  }, [reloadToken, doReload]);

  // 接收 iframe 的协议消息
  useEffect(() => {
    const onMsg = (ev: MessageEvent) => {
      const win = iframeRef.current?.contentWindow;
      if (!win || ev.source !== win) return;
      const data = ev.data;
      if (!data || typeof data !== 'object') return;
      if (data.type === 'dragon-html-ready') handleReady();
      else if (data.type === 'dragon-html-need-reload') doReload();
      else if (data.type === 'dragon-html-patched') flashUpdated();
    };
    window.addEventListener('message', onMsg);
    return () => window.removeEventListener('message', onMsg);
  }, [doReload, flashUpdated, handleReady]);

  useEffect(() => () => {
    clearTimers();
    if (flashTimerRef.current) window.clearTimeout(flashTimerRef.current);
  }, [clearTimers]);

  const siteUrl = rootReady ? workspaceSiteFileUrl(path) : '';
  const src = siteUrl
    ? `${siteUrl}?dragonLive=1&v=${rev}${reloadToken ? `&t=${reloadToken}` : ''}`
    : '';

  return (
    <div className="html-preview">
      <div className="html-toolbar">
        <div className="seg-control">
          <button className={mode === 'preview' ? 'active' : ''} onClick={() => setMode('preview')}>
            <Eye size={12} /> 预览
          </button>
          <button className={mode === 'source' ? 'active' : ''} onClick={() => setMode('source')}>
            <Code2 size={12} /> 源码
          </button>
        </div>
        <span className={`html-live-chip ${live ? 'live' : flash ? 'flash' : ''}`} title="文件写入过程中自动刷新预览">
          <span className="html-live-dot" />
          {live ? '生成中 · 实时刷新' : flash ? '已同步最新内容' : '实时预览'}
        </span>
        <span className="html-toolbar-spacer" />
        <button className="icon-btn" title="重新载入预览" onClick={doReload}>
          <RefreshCw size={13} />
        </button>
        <button className="icon-btn" title="在系统浏览器中打开"
          onClick={() => {
            if (!siteUrl) return;
            const bridge = window.dragonDesktop;
            if (bridge?.openExternal) void bridge.openExternal(siteUrl);
            else window.open(siteUrl, '_blank', 'noopener');
          }}>
          <ExternalLink size={13} />
        </button>
      </div>
      {mode === 'source' ? (
        <div className="html-source">
          <Suspense fallback={
            <div className="artifact-note"><Loader2 size={14} className="spin" /> 正在加载代码高亮…</div>
          }>
            <CodePreview value={text} language="html" theme={theme} path={path} />
          </Suspense>
        </div>
      ) : (
        <div className="html-stage">
          {!rootReady ? (
            rootErr ? (
              <div className="artifact-note err">
                <AlertTriangle size={14} />
                <span>无法获取本地工作区路径，HTML 预览不可用。</span>
                <button className="btn sm" onClick={() => {
                  setRootErr(false);
                  void ensureWorkspaceRoot()
                    .then((r) => { setRootReady(!!r); setRootErr(!r); })
                    .catch(() => setRootErr(true));
                }}>重试</button>
              </div>
            ) : (
              <div className="artifact-note"><Loader2 size={14} className="spin" /> 正在定位本地工作区…</div>
            )
          ) : (
            <>
              <iframe
                ref={iframeRef}
                className="html-frame"
                title={`${basenameOf(path) || 'HTML'} 预览`}
                src={src}
                sandbox="allow-scripts allow-same-origin allow-forms allow-modals allow-popups allow-downloads"
                referrerPolicy="no-referrer"
                allowFullScreen
                onLoad={handleReady}
              />
              {loading && (
                <div className="artifact-overlay">
                  <Loader2 size={16} className="spin" /> 正在加载预览…
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}
