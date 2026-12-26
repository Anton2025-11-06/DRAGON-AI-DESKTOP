import React, { useEffect, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { FolderOpen, Folder, FileText, Play, RefreshCw, Save, Trash2, ChevronRight, Home, Cpu, Eye, Code2 } from 'lucide-react';
import { api } from '../api/client';
import { useAppStore } from '../store/useAppStore';
import remarkBreaks from '../api/remarkBreaks';

export default function WorkspaceView() {
  const { notify, askConfirm } = useAppStore();
  const [info, setInfo] = useState<any>(null);
  const [cur, setCur] = useState('');
  const [parent, setParent] = useState('');
  const [items, setItems] = useState<any[]>([]);
  const [filePath, setFilePath] = useState('');
  const [content, setContent] = useState('');
  // Markdown 文件默认渲染阅读，可切回源码编辑
  const [mdView, setMdView] = useState<'render' | 'source'>('render');
  const [lang, setLang] = useState<'python' | 'node'>('python');
  const [code, setCode] = useState('import sys\nprint("Python:", sys.version.split()[0])\nprint("DRAGON-AI LocalWorkspace OK")\n');
  const [output, setOutput] = useState<{ lang: string; text: string; at: string } | null>(null);
  const [running, setRunning] = useState(false);

  const loadDir = async (path = '') => {
    try {
      const res = await api.workspaceFiles(path);
      setCur(res.current_path);
      setParent(res.parent_path || '');
      setItems(res.items || []);
    } catch (e: any) { notify(e.message); }
  };
  useEffect(() => {
    api.runtimeInfo().then(setInfo).catch(() => {});
    loadDir();
  }, []);

  const openFile = async (p: string) => {
    try {
      const res = await api.workspaceFile(p);
      setFilePath(res.path);
      setContent(res.content || '');
      setMdView('render');
      if (res.binary) notify('二进制文件仅支持预览元信息');
    } catch (e: any) { notify(e.message); }
  };

  const run = async () => {
    setRunning(true);
    // 每次运行先清空旧输出：避免上一次 Python 的结果被误当成这次 Node 的
    setOutput({ lang, text: '执行中…', at: new Date().toLocaleTimeString() });
    try {
      const res = await api.workspaceExec(lang, code);
      setOutput({ lang, at: new Date().toLocaleTimeString(),
        text: `exit=${res.exitCode}\n--- stdout ---\n${res.stdout || ''}\n--- stderr ---\n${res.stderr || ''}` });
    } catch (e: any) {
      setOutput({ lang, text: `执行失败：${e.message}`, at: new Date().toLocaleTimeString() });
    }
    finally { setRunning(false); }
  };

  const removeItem = (it: any) => {
    const p = it.path || `${cur}/${it.name}`;
    askConfirm({
      title: `删除${it.type === 'dir' ? '目录' : '文件'}`,
      message: `将删除「${it.name}」${it.type === 'dir' ? '及其全部内容' : ''}，不可恢复。`,
      confirmLabel: '删除', danger: true,
      onConfirm: () => api.workspaceDelete(p).then(() => loadDir(cur)),
    });
  };

  const isMd = /\.mdx?$/i.test(filePath);
  const fileName = filePath.replace(/\\/g, '/').split('/').pop() || '';
  // 面包屑太长时中段折叠：根目录 > … > 父目录 > 当前，完整路径 hover 可见
  const segs = cur ? cur.split(/[\\/]+/).filter(Boolean) : [];
  const crumbIdx = segs.length > 4 ? [0, -1, -2] : segs.map((_, i) => i);

  return (
    <div className="page page-fixed"><div className="page-narrow fixed-col">
      <div className="row-between" style={{ marginBottom: 12 }}>
        <div>
          <div className="small muted">持久化本机沙箱，内置 Python / Node.js（含 npm、npx）与常用工作台依赖。智能体与你共用这份工作区。</div>
        </div>
        <button className="btn" onClick={() => loadDir(cur)}><RefreshCw size={14} /> 刷新</button>
      </div>

      {info && <div className="card" style={{ marginBottom: 12 }}>
        <div className="row" style={{ flexWrap: 'wrap', gap: 16 }}>
          <span className="small muted">Python：<span className="mono">{String(info.python || '').split(/[\\/]/).pop()}</span></span>
          <span className="small muted">Node.js：<span className="mono">{String(info.node || '').split(/[\\/]/).pop()}</span></span>
          <span className="small muted">离线 wheels：{info.wheelCount ?? 0} 个 · 内置常用 Python 包：{info.workspacePackages?.length ?? 0} 个</span>
        </div>
        <div className="small faint mono break mt8" title={info.workdir}>工作目录：{info.workdir}</div>
        {!!info.workspacePackages?.length && (
          <div className="small muted mt8" title={info.workspacePackages.join('、')}>
            工作台包：{info.workspacePackages.slice(0, 12).join('、')}
            {info.workspacePackages.length > 12 ? ` 等 ${info.workspacePackages.length} 个` : ''}
          </div>
        )}
      </div>}

      <div className="grid fixed-panels" style={{ gridTemplateColumns: '280px 1fr' }}>
        <div className="card panel" style={{ padding: 10 }}>
          <div className="row-between small muted" style={{ padding: '4px 6px 8px' }}>
            <strong><span className="mgr-icon"><FolderOpen size={14} /></span> 文件树</strong>
            <button className="icon-btn" title="上一级" disabled={!parent || parent === cur}
              onClick={() => parent && parent !== cur && loadDir(parent)}>↑</button>
          </div>
          <div className="ws-breadcrumb small faint" style={{ padding: '2px 6px 6px', borderBottom: '1px dashed var(--line-soft)', marginBottom: 6 }}
            title={cur || '根目录'}>
            <span className="ws-crumb" onClick={() => loadDir('')}><Home size={11} style={{ verticalAlign: -1 }} /> 根目录</span>
            {segs.map((seg, i) => {
              const show = crumbIdx.includes(i) || i === segs.length - 1;
              const collapsed = segs.length > 4 && i === 1;
              return (
                <React.Fragment key={i}>
                  {collapsed && <span className="ws-crumb faint">…</span>}
                  {show && (
                    <span className="ws-crumb">
                      <ChevronRight size={10} />
                      <span onClick={() => loadDir(segs.slice(0, i + 1).join('/'))}>{seg}</span>
                    </span>
                  )}
                </React.Fragment>
              );
            })}
          </div>
          <div className="panel-scroll">
          {items.map((it) => (
            <div key={it.name} className="option-row ws-row" style={{ padding: '6px 8px' }}
              onClick={() => it.type === 'dir' ? loadDir(it.path || `${cur}/${it.name}`) : openFile(it.path || `${cur}/${it.name}`)}>
              {it.type === 'dir' ? <Folder size={14} /> : <FileText size={14} />}
              <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis' }} title={it.name}>{it.name}</span>
              <button className="icon-btn ws-del" title="删除" onClick={(e) => {
                e.stopPropagation();
                removeItem(it);
              }}><Trash2 size={11} /></button>
            </div>
          ))}
          </div>
        </div>
        <div className="col panel-scroll ws-right">
          <div className="card">
            <div className="row-between" style={{ marginBottom: 8 }}>
              <strong title={filePath}><span className="mgr-icon blue"><FileText size={13} /></span>
                {fileName || '文件预览 / 编辑'}</strong>
              <div className="row">
                {filePath && isMd && (
                  <div className="mode-switch">
                    <button className={mdView === 'render' ? 'active' : ''} onClick={() => setMdView('render')}><Eye size={12} /> 阅读</button>
                    <button className={mdView === 'source' ? 'active' : ''} onClick={() => setMdView('source')}><Code2 size={12} /> 源码</button>
                  </div>
                )}
                {filePath && <button className="btn sm" onClick={async () => {
                  await api.workspaceWrite(filePath, content);
                  notify('文件已保存');
                  loadDir(cur);
                }}><Save size={12} /> 保存</button>}
              </div>
            </div>
            {filePath && isMd && mdView === 'render' ? (
              <div className="artifact-md ws-md">
                <ReactMarkdown remarkPlugins={[remarkGfm, remarkBreaks]}>{content || ''}</ReactMarkdown>
              </div>
            ) : (
              <textarea className="textarea code-editor" value={content} placeholder="点击左侧文件查看或编辑内容"
                onChange={(e) => setContent(e.target.value)} />
            )}
          </div>
          <div className="card">
            <div className="row-between" style={{ marginBottom: 8 }}>
              <strong><span className="mgr-icon green"><Cpu size={13} /></span> Python / Node.js 快速执行</strong>
              <div className="row">
                <select className="select" style={{ width: 120 }} value={lang} onChange={(e) => {
                  const l: any = e.target.value;
                  setLang(l);
                  setCode(l === 'node'
                    ? 'console.log("Node.js:", process.version);\nconsole.log("DRAGON-AI LocalWorkspace OK");\n'
                    : 'import sys\nprint("Python:", sys.version.split()[0])\nprint("DRAGON-AI LocalWorkspace OK")\n');
                }}>
                  <option value="python">Python</option>
                  <option value="node">Node.js</option>
                </select>
                <button className="btn primary sm" disabled={running} onClick={run}><Play size={12} /> {running ? '运行中' : '运行'}</button>
              </div>
            </div>
            <textarea className="textarea code-editor" style={{ minHeight: 110 }} value={code}
              onChange={(e) => setCode(e.target.value)} />
            {output && (
              <div className="mt8">
                <div className="small faint" style={{ marginBottom: 4 }}>
                  {output.lang === 'python' ? 'Python' : 'Node.js'} · {output.at} 的输出
                </div>
                <pre className="tool-details" style={{ maxHeight: 220 }}>{output.text}</pre>
              </div>
            )}
          </div>
        </div>
      </div>
    </div></div>
  );
}