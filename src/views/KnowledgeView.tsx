/**
 * 知识库页：左栏知识库列表 → 右栏库内文档（上传入口在文档列表右上角）。
 * 状态文案说清楚「什么的完成 / 什么的未构建」：解析=内容提取分块，向量=语义检索索引。
 * 固定面板布局：页面不滚，两栏各自内部滚动。
 */
import React, { useEffect, useRef, useState } from 'react';
import {
  BookOpen, RefreshCw, Upload, Search, FileText, LibraryBig, Inbox, Loader2,
  Eye, X, AppWindow, ExternalLink, AlertTriangle,
} from 'lucide-react';
import { api, artifactFormat, openLocalPath } from '../api/client';
import { useAppStore } from '../store/useAppStore';
import ArtifactPreview from '../components/artifacts/ArtifactPreview';
import FileTypeIcon from '../components/artifacts/FileTypeIcon';

const DOC_RUNNING = ['PENDING', 'PARSING', 'ANALYZING', 'PROCESSING'];
const DOC_PAGE_SIZE = 20;
const DOC_POLL_MS = 5000;

function fmtSize(bytes: any): string {
  const n = Number(bytes || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

function docTitle(d: any): string {
  return String(d.title || d.docName || d.fileName || '').trim() || `文档 #${d.id}`;
}

/** 解析状态：说清楚是「文档解析」的完成/进行中/失败 */
function parseBadge(status: any): { cls: string; text: string; tip: string } {
  const k = String(status || '').toUpperCase();
  if (k === 'PROCESSED') return { cls: 'ok', text: '解析完成', tip: '文档内容已提取并分块，可被检索引用' };
  if (k === 'FAILED') return { cls: 'err', text: '解析失败', tip: '文档内容提取失败，查看下方错误原因' };
  if (DOC_RUNNING.includes(k)) return { cls: 'wait', text: '解析中', tip: '正在提取文档内容并分块，完成后自动刷新' };
  return { cls: '', text: String(status || '未知'), tip: '云端返回的原始状态' };
}

/** 向量状态：说清楚是「语义检索索引」的已构建/未构建 */
function vectorBadge(d: any): { cls: string; text: string; tip: string } | null {
  const label = String(d.graphStateLabel || d.graphState || '').trim();
  if (!label) return null;
  const done = /完成|已构建|COMPLETED|PROCESSED|SUCCESS/i.test(label);
  return done
    ? { cls: 'ok', text: '向量已构建', tip: '语义检索索引已就绪，对话挂载后可按语义检索本文档' }
    : { cls: 'wait', text: '向量未构建', tip: '尚未构建语义检索索引：文档已存储，但语义检索可能召回不到；可在云端触发构建' };
}

export default function KnowledgeView() {
  const { notify, auth, chips, addChip } = useAppStore();
  const [items, setItems] = useState<any[]>([]);
  const [selectedKb, setSelectedKb] = useState<number | null>(null);
  const [keyword, setKeyword] = useState('');
  const [uploading, setUploading] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const [docs, setDocs] = useState<any[]>([]);
  const [docTotal, setDocTotal] = useState(0);
  const [docPage, setDocPage] = useState(1);
  const [docKeyword, setDocKeyword] = useState('');
  const [docName, setDocName] = useState('');
  const [docLoading, setDocLoading] = useState(false);
  const [docError, setDocError] = useState('');
  const [kbLoading, setKbLoading] = useState(false);
  // 强制重拉信号：页码和关键词都没变时，光 set 同样的值 React 会跳过，必须靠它触发 effect
  const [docTick, setDocTick] = useState(0);
  const pollRef = useRef(0);
  // 文档预览：复用产物预览（ArtifactPreview）。云端原件在 OSS，先由 sidecar 缓存到
  // 本地工作区 workspace/cloud-kb 再走 /workspace/file|raw，渲染与深度探索产物一致。
  const [pv, setPv] = useState<{
    docId: number; title: string; mode: 'auto' | 'original' | 'content';
    loading: boolean; error?: string; path?: string; name?: string;
    source?: 'original' | 'content'; tick: number;
  } | null>(null);
  const pvSeq = useRef(0);

  const load = async (silent = false) => {
    if (!silent) setKbLoading(true);
    try {
      const res = await api.cloudKnowledge();
      const next: any[] = res.items || [];
      setItems(next);
      // 云端删掉了当前选中的库：取消选中（右栏文档随之清空），别还挂着不存在的库
      setSelectedKb((cur) => (cur && !next.some((k) => (k.id || k.kbId) === cur) ? null : cur));
    } catch (e: any) {
      if (!silent) notify(`加载云端知识库失败：${e.message}`);
    } finally {
      if (!silent) setKbLoading(false);
    }
  };
  useEffect(() => { void load(); }, []);

  /** 顶部「刷新」：知识库列表和当前选中库的文档一起重拉 */
  const refreshAll = () => {
    void load();
    if (selectedKb) setDocTick((n) => n + 1);
  };

  const loadDocs = async (silent = false): Promise<any | null> => {
    if (!selectedKb) { setDocs([]); setDocTotal(0); setDocError(''); return null; }
    if (!silent) setDocLoading(true);
    try {
      const res = await api.cloudDocs(selectedKb, docPage, DOC_PAGE_SIZE, docName);
      setDocs(res.items || []);
      setDocTotal(res.total || 0);
      setDocError('');
      return res;
    } catch (e: any) {
      const msg = String(e?.message || e) || '读取文档列表失败';
      setDocError(msg);
      if (!silent) notify(`读取库内文档失败：${msg}`);
      return null;
    } finally {
      if (!silent) setDocLoading(false);
    }
  };

  useEffect(() => {
    let dead = false;
    const tick = async (first: boolean) => {
      const res = await loadDocs(!first);
      if (dead || !res?.running) return;
      pollRef.current = window.setTimeout(() => { void tick(false); }, DOC_POLL_MS);
    };
    void tick(true);
    return () => { dead = true; if (pollRef.current) window.clearTimeout(pollRef.current); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedKb, docPage, docName, docTick]);

  const pickKb = (id: number) => {
    if (id === selectedKb) return;
    setSelectedKb(id);
    setDocPage(1);
    setDocKeyword('');
    setDocName('');
    setDocs([]);
    setDocTotal(0);
    setDocError('');
  };

  /** 抓取云端文档到本地缓存并打开预览：auto 优先原件，原件不可用/不支持内嵌时退解析后正文 */
  const preparePreview = async (
    docId: number, title: string, kbId: number,
    mode: 'auto' | 'original' | 'content', refresh = false, keep = false,
  ) => {
    const seq = ++pvSeq.current;
    setPv((old) => ({
      docId, title, mode, tick: old?.tick || 0, loading: true, error: undefined,
      path: keep ? old?.path : undefined, name: keep ? old?.name : undefined,
      source: keep ? old?.source : undefined,
    }));
    try {
      let res = await api.knowledgeDocPreview(kbId, docId, mode, refresh);
      // 后端放行但前端预览器不认识的格式：再退一次解析后正文，保证一定能渲染
      if (mode === 'auto' && res.source === 'original' && artifactFormat(res.name) === 'other') {
        res = await api.knowledgeDocPreview(kbId, docId, 'content', refresh);
      }
      if (seq !== pvSeq.current) return;
      setPv((old) => ({
        docId, title, mode, loading: false, error: undefined,
        path: res.path, name: res.name, source: res.source,
        tick: (old?.tick || 0) + (refresh ? 1 : 0),
      }));
      if (mode === 'auto' && res.source === 'content') {
        notify(`「${title}」原件不可内嵌预览，已改用解析后正文`);
      }
    } catch (e: any) {
      if (seq !== pvSeq.current) return;
      const msg = String(e?.message || e);
      setPv((old) => ({
        docId, title, mode, tick: old?.tick || 0, loading: false, error: msg,
        path: old?.path, name: old?.name, source: old?.source,
      }));
      notify(`预览失败：${msg}`);
    }
  };

  const openPreview = (d: any) => {
    const id = Number(d?.id || d?.docId || 0);
    if (!id || !selectedKb) { notify('缺少文档或知识库信息，无法预览'); return; }
    void preparePreview(id, docTitle(d), selectedKb, 'auto');
  };

  const pvOpenDefault = () => {
    if (!pv?.path) return;
    void openLocalPath(pv.path).then((r) => { if (!r.ok) notify(r.message || '打开失败'); });
  };
  const pvStandalone = () => {
    if (!pv?.path) return;
    const bridge = window.dragonDesktop;
    if (!bridge?.openStandaloneArtifact) { notify('只有桌面端支持独立窗口预览'); return; }
    void bridge.openStandaloneArtifact({ path: pv.path, name: pv.name || pv.title })
      .then((r) => { if (!r?.ok) notify(r?.message || '打开独立窗口失败'); });
  };

  useEffect(() => {
    if (!pv) return undefined;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setPv(null); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [pv]);

  const upload = async (file: File | undefined) => {
    if (!file || !selectedKb) return;
    setUploading(true);
    try {
      await api.uploadKnowledgeFile(selectedKb, file);
      notify(`已把「${file.name}」上传到云端知识库，正在解析`);
      if (docPage !== 1 || docName) { setDocPage(1); setDocName(''); setDocKeyword(''); }
      else void loadDocs(true);
    } catch (e: any) { notify(`上传失败：${e.message}`); }
    finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = '';
    }
  };

  const addToChat = (kb: any) => {
    const key = `kb::${kb.id || kb.kbId}`;
    if (chips.some((c) => c.key === key)) {
      notify('该知识库已在对话输入框里');
      return;
    }
    // 走 addChip 而不是只写 chips：资源要作为内联标签落进输入文本，
    // 回到深度探索页看得见、退格删得掉，不再是挂了却在框里找不到
    addChip({ key, name: kb.name || kb.kbName, source: 'kb', id: kb.id || kb.kbId });
    notify(`已将「${kb.name || kb.kbName}」放进对话输入框，可直接编辑或删除`);
  };

  const filtered = items.filter((k) =>
    (k.name || k.kbName || '').toLowerCase().includes(keyword.toLowerCase()));
  const pages = Math.max(1, Math.ceil(docTotal / DOC_PAGE_SIZE));
  // 搜索框回车 / 刷新按钮：回到第 1 页按当前关键词重拉；docTick 保证「页码和关键词没变」时也真的发请求
  const submitDocSearch = () => { setDocPage(1); setDocName(docKeyword.trim()); setDocTick((n) => n + 1); };
  const selected = items.find((k) => (k.id || k.kbId) === selectedKb);

  return (
    <div className="page page-fixed"><div className="page-narrow fixed-col">
      <div className="row-between" style={{ marginBottom: 12 }}>
        <div>
          <div className="small muted">知识库统一使用云端 AI 中台：左侧选库，右侧管理文档并指定对话检索范围。</div>
        </div>
        <button className="btn" disabled={kbLoading} onClick={refreshAll}>
          {kbLoading ? <Loader2 size={14} className="spin" /> : <RefreshCw size={14} />} 刷新
        </button>
      </div>

      {!auth.token && <div className="card" style={{ borderColor: 'var(--accent)', marginBottom: 12 }}>
        <strong>尚未绑定云端账号</strong>
        <div className="small muted mt8">请到「设置与账号」输入云端地址并登录，即可查看与上传云端知识库。</div>
      </div>}

      <div className="grid kb-grid fixed-panels">
        <div className="card panel">
          <div className="row-between" style={{ marginBottom: 10 }}>
            <strong><span className="mgr-icon"><LibraryBig size={14} /></span> 知识库</strong>
            <span className="badge">{filtered.length}</span>
          </div>
          <div className="row panel-search">
            <Search size={13} className="faint" />
            <input className="input" placeholder="筛选知识库名称" value={keyword}
              onChange={(e) => setKeyword(e.target.value)} />
          </div>
          <div className="panel-scroll">
            {filtered.length === 0 && <div className="muted small" style={{ textAlign: 'center', padding: 14 }}>
              <div style={{ opacity: .55, marginBottom: 4 }}><Inbox size={22} /></div>
              {keyword ? `没有匹配「${keyword}」的知识库` : '暂无可见知识库（确认已登录云端且已有库）'}
            </div>}
            {filtered.map((k) => {
              const id = k.id || k.kbId;
              const name = k.name || k.kbName;
              return (
                <div className={`option-row ${selectedKb === id ? 'selected' : ''}`} key={id}
                  onClick={() => pickKb(id)}>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontWeight: 600 }}>{name}</div>
                    <div className="small faint clamp2">{k.description || `类型 ${k.kbType || k.type || 'doc'}`}</div>
                  </div>
                  <button className="btn sm" onClick={(e) => { e.stopPropagation(); addToChat(k); }}>
                    对话挂载
                  </button>
                </div>
              );
            })}
          </div>
        </div>

        <div className="card panel">
          <div className="row-between" style={{ marginBottom: 8 }}>
            <strong><span className="mgr-icon green"><FileText size={14} /></span>
              {selected ? `${selected.name || selected.kbName} · 文档 (${docTotal})` : '库内文档'}</strong>
            <div className="row" style={{ gap: 8 }}>
              <div className="row" style={{ width: 200 }}>
                <Search size={13} className="faint" />
                <input className="input" placeholder="按文档名搜索，回车提交" value={docKeyword}
                  onChange={(e) => setDocKeyword(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter') submitDocSearch(); }} />
              </div>
              <button className="btn sm" disabled={!selectedKb || docLoading} title="刷新文档列表"
                onClick={submitDocSearch}>
                {docLoading ? <Loader2 size={13} className="spin" /> : <RefreshCw size={13} />}
              </button>
              <button className="btn primary sm" disabled={!selectedKb || uploading}
                onClick={() => fileRef.current?.click()}>
                {uploading ? <Loader2 size={13} className="spin" /> : <Upload size={13} />}
                {uploading ? '上传中' : '上传文档'}
              </button>
              <input ref={fileRef} type="file" hidden onChange={(e) => upload(e.target.files?.[0])} />
            </div>
          </div>
          <div className="small faint kb-legend">
            解析 = 文档内容提取与分块；向量 = 语义检索索引（未构建时语义检索可能召回不到）。
          </div>
          <div className="panel-scroll">
            {!selectedKb && <div className="small muted" style={{ textAlign: 'center', padding: 18 }}>
              <div style={{ opacity: .55, marginBottom: 4 }}><BookOpen size={22} /></div>
              先在左侧选择一个知识库，这里列它的文档
            </div>}
            {docError && <div className="small mt8" style={{ color: 'var(--red)' }}>{docError}</div>}
            {selectedKb && docLoading && !docs.length && (
              <div className="col mt8">{[0, 1, 2].map((i) => <div key={i} className="skeleton-row" />)}</div>
            )}
            {selectedKb && !docLoading && !docs.length && !docError && (
              <div className="small muted" style={{ textAlign: 'center', padding: 14 }}>
                <div style={{ opacity: .55, marginBottom: 4 }}><FileText size={22} /></div>
                {docName ? `没有匹配「${docName}」的文档` : '这个库还没有文档：用右上角「上传文档」放一个进去'}
              </div>
            )}
            {docs.map((d) => {
              const title = docTitle(d);
              const file = String(d.fileName || '').trim();
              const pb = parseBadge(d.status);
              const vb = vectorBadge(d);
              return (
                <div className="option-row" key={d.id} style={{ cursor: 'default' }}>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div className="row" style={{ gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                      <span className="kb-doc-title" title="点击预览文档"
                        onClick={() => openPreview(d)}>
                        {title}
                      </span>
                      <span className={`badge ${pb.cls}`} title={pb.tip}>{pb.text}</span>
                      {vb && <span className={`badge ${vb.cls}`} title={vb.tip}>{vb.text}</span>}
                    </div>
                    <div className="small faint">
                      {fmtSize(d.fileSize)} · 切片 {d.chunkCount ?? 0}
                      {d.pageCount ? ` · ${d.pageCount} 页` : ''}
                      {file && file !== title ? ` · 原件 ${file}` : ''}
                      {d.createTime ? ` · ${d.createTime}` : ''}
                    </div>
                    {d.errorMsg && (
                      <div className="small mt8" style={{ color: 'var(--red)' }}>
                        {String(d.errorMsg).slice(0, 200)}
                      </div>
                    )}
                  </div>
                  <button className="btn sm" title="预览文档（与深度探索产物同一套预览）"
                    onClick={() => openPreview(d)}>
                    <Eye size={13} /> 预览
                  </button>
                </div>
              );
            })}
          </div>
          {docTotal > DOC_PAGE_SIZE && (
            <div className="row-between mt12" style={{ flex: 'none' }}>
              <span className="small faint">第 {docPage} / {pages} 页</span>
              <div className="row" style={{ gap: 8 }}>
                <button className="btn sm" disabled={docPage <= 1 || docLoading}
                  onClick={() => setDocPage(docPage - 1)}>上一页</button>
                <button className="btn sm" disabled={docPage >= pages || docLoading}
                  onClick={() => setDocPage(docPage + 1)}>下一页</button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>

      {pv && (
        <div className="kb-preview-mask" onClick={() => setPv(null)}>
          <div className="kb-preview-modal" onClick={(e) => e.stopPropagation()}>
            <div className="kb-preview-head">
              <FileTypeIcon name={pv.name || pv.title} path={pv.name || ''} size={15} />
              <strong title={pv.title}>{pv.title}</strong>
              {pv.source === 'content' && (
                <span className="badge" title="展示云端解析后的切片正文">解析后正文</span>
              )}
              {pv.loading && <Loader2 size={13} className="spin" />}
              <div className="kb-preview-acts">
                {pv.source === 'original' && (
                  <button className="btn sm" disabled={pv.loading}
                    title="切换到云端解析后的切片正文"
                    onClick={() => { void preparePreview(pv.docId, pv.title, selectedKb || 0, 'content', false, true); }}>
                    解析正文
                  </button>
                )}
                {pv.source === 'content' && (
                  <button className="btn sm" disabled={pv.loading}
                    title="切换到云端文档原件"
                    onClick={() => { void preparePreview(pv.docId, pv.title, selectedKb || 0, 'original', false, true); }}>
                    原文件
                  </button>
                )}
                <button className="icon-btn" title="重新获取" disabled={pv.loading}
                  onClick={() => { void preparePreview(pv.docId, pv.title, selectedKb || 0, pv.mode, true, true); }}>
                  <RefreshCw size={14} />
                </button>
                <button className="icon-btn" title="独立窗口打开" disabled={!pv.path} onClick={pvStandalone}>
                  <AppWindow size={14} />
                </button>
                <button className="icon-btn" title="用默认程序打开" disabled={!pv.path} onClick={pvOpenDefault}>
                  <ExternalLink size={14} />
                </button>
                <button className="icon-btn" title="关闭预览 (Esc)" onClick={() => setPv(null)}>
                  <X size={15} />
                </button>
              </div>
            </div>
            {pv.error && pv.path && (
              <div className="artifact-banner warn"><AlertTriangle size={13} /> {pv.error}</div>
            )}
            <div className="kb-preview-body">
              {pv.path ? (
                <ArtifactPreview key={pv.path} path={pv.path} name={pv.name || pv.title}
                  reloadToken={pv.tick} notify={notify} />
              ) : pv.loading ? (
                <div className="artifact-center">
                  <div className="artifact-note"><Loader2 size={14} className="spin" /> 正在获取云端文档…</div>
                </div>
              ) : (
                <div className="artifact-center">
                  <div className="artifact-note err">
                    <AlertTriangle size={15} />
                    <div>
                      {pv.error || '预览失败'}
                      <div className="artifact-note-acts">
                        <button className="btn sm"
                          onClick={() => { void preparePreview(pv.docId, pv.title, selectedKb || 0, pv.mode, true, false); }}>
                          <RefreshCw size={12} /> 重试
                        </button>
                        <button className="btn sm"
                          onClick={() => { void preparePreview(pv.docId, pv.title, selectedKb || 0, 'content', true, false); }}>
                          只看解析后正文
                        </button>
                      </div>
                    </div>
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}