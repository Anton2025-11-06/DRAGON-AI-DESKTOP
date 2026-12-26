import React, { Suspense, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle, Cloud, Copy, ExternalLink, FolderOpen, Loader2, Package, RefreshCw,
  Save, Stethoscope,
} from 'lucide-react';
import {
  api, ARTIFACT_FORMAT_LABEL, artifactExt, artifactFormat, isTextFormat, monacoLanguage,
  openLocalPath, type ArtifactFormat,
} from '../../api/client';
import { copyText, useAppStore } from '../../store/useAppStore';
import DiagramPreview from './DiagramPreview';
import FileTypeIcon from './FileTypeIcon';
import HtmlPreview from './HtmlPreview';
import MarkdownPreview from './MarkdownPreview';
import { formatBytes, useAppTheme, useDebouncedValue } from './utils';
import { useArtifactWatch } from './useArtifactWatch';

const CodePreview = React.lazy(() => import('./CodePreview'));
const SheetPreview = React.lazy(() => import('./SheetPreview'));
const DocxPreview = React.lazy(() => import('./DocxPreview'));
const PptxPreview = React.lazy(() => import('./PptxPreview'));

/** 文本类预览单次最多拉 5MB（read_file 的 maxBytes 上限 32MB，这里保守取值） */
const MAX_TEXT_BYTES = 5_000_000;

const Loading = ({ label = '正在加载预览…' }: { label?: string }) => (
  <div className="artifact-note"><Loader2 size={14} className="spin" /> {label}</div>
);

/**
 * 交付物预览总入口（对齐 WorkBuddy 的 Preview 分派）：
 * - 文件监视 SSE 驱动刷新：nonce/size/mtime 拼版本号，文本 160ms 防抖重读，
 *   二进制 260ms 防抖换 raw URL；文件被删保留最后内容并给警告横幅；
 * - 按 artifactFormat 分派到对应渲染器，未知格式给占位 + 本地出口按钮；
 * - remote（云端产物）本机没有文件，只提示 + 复制路径。
 */
export default function ArtifactPreview({ path, name, remote, live, reloadToken, notify }: {
  path: string;
  name: string;
  remote?: boolean;
  live?: boolean;
  reloadToken?: number;
  notify?: (msg: string) => void;
}) {
  const storeNotify = useAppStore((s) => s.notify);
  const say = notify || storeNotify;
  const theme = useAppTheme();
  const displayName = name || path;
  const format: ArtifactFormat = artifactFormat(displayName);
  const ext = artifactExt(displayName);

  const watch = useArtifactWatch(path || '', !remote && !!path);
  const [retryTick, setRetryTick] = useState(0);
  const tick = (reloadToken || 0) + retryTick;
  const rev = `${watch.nonce}-${watch.size ?? 0}-${watch.mtimeMs ?? 0}-${tick}`;

  // 文件被删/暂不可用时不把版本推进到 raw 分支，避免 <img>/<iframe> 404 把最后画面冲掉
  const lastGoodRev = useRef(rev);
  useEffect(() => { if (watch.exists !== false) lastGoodRev.current = rev; }, [rev, watch.exists]);
  const bRev = useDebouncedValue(watch.exists === false ? lastGoodRev.current : rev, 260);

  const isTextSheet = format === 'sheet' && (ext === 'csv' || ext === 'tsv');
  const needsText = !remote && (isTextFormat(format) || format === 'drawio' || format === 'excalidraw' || isTextSheet);

  const [body, setBody] = useState<{ loading: boolean; text?: string; size?: number;
    truncated?: boolean; binary?: boolean; error?: string }>({ loading: !!needsText });
  const readSeq = useRef(0);
  const hadText = useRef(false);

  useEffect(() => {
    if (!path || !needsText) return undefined;
    let timer = 0;
    const run = async () => {
      const seq = ++readSeq.current;
      if (!hadText.current) setBody((b) => ({ ...b, loading: true, error: undefined }));
      try {
        const res = await api.workspaceFile(path, MAX_TEXT_BYTES);
        if (seq !== readSeq.current) return;
        hadText.current = true;
        setBody({
          loading: false,
          text: String(res?.content ?? ''),
          size: typeof res?.size === 'number' ? res.size : undefined,
          truncated: !!res?.truncated,
          binary: !!res?.binary,
        });
      } catch (e: any) {
        if (seq !== readSeq.current) return;
        setBody((b) => (b.text !== undefined
          ? { ...b, loading: false }
          : { ...b, loading: false, error: String(e?.message || e) }));
      }
    };
    // 首次立即读；watch 触发的后续读取 160ms 防抖（流式写盘时别读太碎）
    if (hadText.current) timer = window.setTimeout(() => { void run(); }, 160);
    else void run();
    return () => { if (timer) window.clearTimeout(timer); };
  }, [path, needsText, watch.nonce, tick, watch.exists]);

  const doOpen = () => {
    if (remote) { say('云端产物在本机没有对应文件'); return; }
    void openLocalPath(path).then((r) => { if (!r.ok) say(r.message || '打开失败'); });
  };
  const doReveal = () => {
    if (remote) return;
    void openLocalPath(path, true).then((r) => { if (!r.ok) say(r.message || '定位失败'); });
  };
  const doSaveCopy = () => {
    if (remote) { say('云端产物不支持另存为'); return; }
    const bridge = window.dragonDesktop;
    if (!bridge?.saveCopy) { say('只有桌面端支持另存为'); return; }
    void bridge.saveCopy(path, displayName).then((r) => {
      if (r?.ok) say(`已另存为 ${r.path || displayName}`);
      else if (!r?.canceled) say(r?.message || '另存失败');
    });
  };
  const doCopyPath = () => {
    void copyText(path).then((ok) => say(ok ? '路径已复制' : '复制失败，请手动选中'));
  };

  const remoteNote = (
    <div className="artifact-center">
      <div className="artifact-note">
        <Cloud size={15} />
        <div>
          这个文件在云端沙箱里，本机工作区没有对应路径。到云端深度探索页下载，或复制路径自行处理。
          <div className="artifact-note-acts">
            <button className="btn sm" onClick={doCopyPath}><Copy size={12} /> 复制路径</button>
          </div>
        </div>
      </div>
    </div>
  );

  const unsupportedNote = (
    <div className="artifact-center">
      <div className="artifact-note">
        <Package size={15} />
        <div>
          {format === 'miora'
            ? 'Miora 画布需要在线编辑器打开，桌面端暂不支持内嵌渲染。'
            : ext
              ? `当前不支持 .${ext} 格式的内嵌预览${['ppt', 'pptm', 'pps', 'ppsx', 'ppsm', 'pot', 'potx', 'potm', 'dpt', 'dps'].includes(ext) ? '（仅支持 .pptx 内嵌预览）' : ''}，可用系统默认程序打开。`
              : '未知文件类型，可用系统默认程序打开。'}
          {!remote && (
            <div className="artifact-note-acts">
              <button className="btn primary sm" onClick={doOpen}><ExternalLink size={12} /> 用默认程序打开</button>
              <button className="btn sm" onClick={doReveal}><FolderOpen size={12} /> 资源管理器显示</button>
              <button className="btn sm" onClick={doSaveCopy}><Save size={12} /> 另存为…</button>
              <button className="btn sm" onClick={doCopyPath}><Copy size={12} /> 复制路径</button>
            </div>
          )}
        </div>
      </div>
    </div>
  );

  const renderMain = () => {
    if (remote) return remoteNote;
    if (format === 'other' || format === 'miora') return unsupportedNote;

    if (needsText) {
      if (body.text === undefined) {
        if (body.error) {
          return (
            <div className="artifact-center">
              <div className="artifact-note err">
                <AlertTriangle size={15} />
                <div>
                  读取失败：{body.error}
                  <div className="artifact-note-acts">
                    <button className="btn sm" onClick={() => setRetryTick((t) => t + 1)}>
                      <RefreshCw size={12} /> 重试
                    </button>
                  </div>
                </div>
              </div>
            </div>
          );
        }
        return <Loading label={watch.exists === false ? '等待文件出现…' : '正在读取文件…'} />;
      }
      if (body.binary) {
        return (
          <div className="artifact-center">
            <div className="artifact-note">
              <AlertTriangle size={15} /> 这个文件不是文本，用系统默认程序打开更可靠。
            </div>
          </div>
        );
      }
      if (format === 'html') {
        return <HtmlPreview path={path} text={body.text} live={live} reloadToken={tick} />;
      }
      if (format === 'markdown') {
        return (
          <div className="artifact-scroll">
            <MarkdownPreview text={body.text} path={path} />
          </div>
        );
      }
      if (format === 'drawio' || format === 'excalidraw') {
        return <DiagramPreview text={body.text} format={format} />;
      }
      if (format === 'sheet') {
        return (
          <Suspense fallback={<Loading label="正在加载表格引擎…" />}>
            <SheetPreview path={path} name={displayName} rev={rev} isTextSheet text={body.text} />
          </Suspense>
        );
      }
      return (
        <Suspense fallback={<Loading label="正在加载代码高亮…" />}>
          <CodePreview value={body.text} language={format === 'text' ? 'plaintext' : monacoLanguage(displayName)}
            theme={theme} path={path} />
        </Suspense>
      );
    }

    if (format === 'docx') {
      return (
        <Suspense fallback={<Loading label="正在加载 Word 引擎…" />}>
          <DocxPreview path={path} rev={bRev} />
        </Suspense>
      );
    }
    if (format === 'pptx') {
      return (
        <Suspense fallback={<Loading label="正在加载演示文稿引擎…" />}>
          <PptxPreview path={path} rev={bRev} />
        </Suspense>
      );
    }
    if (format === 'sheet') {
      return (
        <Suspense fallback={<Loading label="正在加载表格引擎…" />}>
          <SheetPreview path={path} name={displayName} rev={bRev} isTextSheet={false} />
        </Suspense>
      );
    }
    const rawUrl = api.workspaceRawUrl(path, bRev);
    if (format === 'image') {
      return <div className="artifact-media-stage"><img className="artifact-image" src={rawUrl} alt={displayName} /></div>;
    }
    if (format === 'video') {
      return <div className="artifact-media-stage"><video className="artifact-media" src={rawUrl} controls /></div>;
    }
    if (format === 'audio') {
      return <div className="artifact-media-stage"><audio className="artifact-media" src={rawUrl} controls /></div>;
    }
    if (format === 'pdf') {
      return <iframe className="artifact-pdf" src={rawUrl} title={displayName} />;
    }
    return unsupportedNote;
  };

  return (
    <div className="artifact-preview-root">
      <div className="artifact-meta-bar">
        <FileTypeIcon name={displayName} path={path} size={14} />
        <span className="badge">{ARTIFACT_FORMAT_LABEL[format]}</span>
        <span className="artifact-path mono" title={path}>{path}</span>
        <span className="artifact-meta-right">
          {live && watch.exists && (
            <span className="artifact-live"><span className="html-live-dot" />生成中 · 实时更新</span>
          )}
          {!!(watch.size ?? body.size) && <span className="small faint">{formatBytes(watch.size ?? body.size)}</span>}
        </span>
      </div>
      {!remote && watch.exists === false && (
        <div className="artifact-banner warn">
          <AlertTriangle size={13} /> 文件已被删除或暂时不可用，当前显示最后一次读取的内容。
        </div>
      )}
      {!remote && needsText && body.truncated && (
        <div className="artifact-banner">
          <Stethoscope size={13} /> 文件较大，仅预览前 {formatBytes(MAX_TEXT_BYTES)} 内容。
        </div>
      )}
      <div className="artifact-preview-body">{renderMain()}</div>
    </div>
  );
}
