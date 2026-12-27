import React, { useEffect, useRef, useState } from 'react';
import { Cpu, Plus, Trash2, Check, Zap, RefreshCw, Mic, Pencil, Download, Cloud, Server, Loader2 } from 'lucide-react';
import { api } from '../api/client';
import { useAppStore } from '../store/useAppStore';

const EMPTY = {
  id: undefined as number | undefined, name: '', provider: 'openai',
  modelName: '', baseUrl: 'https://api.openai.com/v1', apiKey: '',
  supportsFunctionCall: true, supportsAudio: false, status: true,
};

/** 列表行 → 编辑表单：兼容新旧字段名（modelName/model_name、baseUrl/base_url）；
 *  密钥按明文回显（后端 apiKey 原文下发），留空保存时后端沿用原密钥。 */
function toForm(m: any) {
  return {
    ...EMPTY,
    id: m.id,
    name: m.name || '',
    provider: m.provider || 'openai',
    modelName: m.modelName ?? m.model_name ?? '',
    baseUrl: m.baseUrl ?? m.base_url ?? '',
    apiKey: String(m.apiKey ?? ''),
    supportsFunctionCall: !!(m.supportsFunctionCall ?? m.supports_function_call),
    supportsAudio: !!(m.supportsAudio ?? m.supports_audio),
    status: m.status !== false && m.status !== 0,
  };
}

export default function ModelsView() {
  const { notify, activeModelId, setActiveModel, askConfirm } = useAppStore();
  const [items, setItems] = useState<any[]>([]);
  const [cloudModels, setCloudModels] = useState<any[]>([]);
  const [form, setForm] = useState<any>({ ...EMPTY });
  const [testing, setTesting] = useState<number | null>(null);
  // 测试结果行内可见：toast 会消失，行内徽章留在模型旁才能事后对照
  const [testResult, setTestResult] = useState<Record<number, { ok: boolean; text: string }>>({});
  const formRef = useRef<HTMLDivElement>(null);
  const formBodyRef = useRef<HTMLDivElement>(null);
  const apiKeyRef = useRef<HTMLInputElement>(null);

  const beginEdit = (m: any) => {
    setForm(toForm(m));
    // 右栏表单独立滚动：回到顶部，保证模型名称 / 接口地址都在视野内
    requestAnimationFrame(() => formBodyRef.current?.scrollTo({ top: 0, behavior: 'smooth' }));
  };
  // 语音现状：界面选定的那条 ASR 模型 + 自动档能借到 key 的厂商型号
  const [asr, setAsr] = useState<any>(null);

  const load = async () => {
    try {
      const [l, c] = await Promise.all([
        api.models(),
        api.models('cloud').catch(() => ({ items: [] })),
      ]);
      setItems(l.items || []);
      setCloudModels(c.items || []);
      setAsr(await api.asrStatus().catch(() => null));
    } catch (e: any) { notify(e.message); }
  };
  useEffect(() => { load(); }, []);

  const refreshAsr = async () => {
    try { setAsr(await api.asrStatus()); } catch (e: any) { notify(e.message); }
  };
  const installEngine = async () => {
    try {
      await api.installAsrEngine();
      notify('已开始安装本地语音引擎（faster-whisper，约 1~2 分钟）');
      void api.asrStatus().then(setAsr).catch(() => {});
    } catch (e: any) { notify(e.message); }
  };
  const downloadModel = async (name: string) => {
    try {
      const r = await api.downloadWhisper(name);
      notify(r?.mode === 'already' ? `whisper/${name} 已在本地` : `已开始下载 whisper/${name}`);
      void api.asrStatus().then(setAsr).catch(() => {});
    } catch (e: any) { notify(e.message); }
  };
  const local = asr?.local || {};
  const asrBusy = local.downloading?.state === 'running' || local.engineTask?.state === 'running';
  // 安装/下载是异步后台任务：只有还在跑才轮询，跑完自动把新状态顶上来
  useEffect(() => {
    if (!asrBusy) return undefined;
    const t = window.setInterval(() => { void api.asrStatus().then(setAsr).catch(() => {}); }, 2000);
    return () => window.clearInterval(t);
  }, [asrBusy]);

  const save = async () => {
    try {
      await api.saveModel(form);
      setForm({ ...EMPTY });
      notify('模型配置已保存');
      load();
    } catch (e: any) { notify(e.message); }
  };

  const test = async (id: number) => {
    setTesting(id);
    setTestResult((r) => ({ ...r, [id]: { ok: true, text: '测试中…' } }));
    try {
      const r = await api.testModel(id);
      setTestResult((prev) => ({ ...prev, [id]: { ok: true, text: `连通正常 · ${r.reply || r.modelName}` } }));
      notify(`连通性正常：${r.modelName} → ${r.reply}`);
    } catch (e: any) {
      setTestResult((prev) => ({ ...prev, [id]: { ok: false, text: String(e.message || e).slice(0, 80) } }));
      notify(`测试失败：${e.message}`);
    }
    finally { setTesting(null); }
  };

  // 云端 chip 带入后把表单滚进视野并聚焦密钥框：否则用户看不到带入了什么
  const bringToForm = (m: any) => {
    setForm({ ...EMPTY, name: m.name, provider: m.provider,
      modelName: m.modelName,
      baseUrl: m.provider === 'dashscope'
        ? 'https://dashscope.aliyuncs.com/compatible-mode/v1'
        : m.provider === 'deepseek' ? 'https://api.deepseek.com/v1'
          : m.provider === 'moonshot' ? 'https://api.moonshot.cn/v1'
            : m.provider === 'zhipu' ? 'https://open.bigmodel.cn/api/paas/v4'
              : 'https://api.openai.com/v1' });
    notify(`已带入 ${m.name}，请补填 API 密钥后保存`);
    requestAnimationFrame(() => {
      formRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      apiKeyRef.current?.focus();
    });
  };

  const activeName = items.find((m) => m.id === activeModelId)?.name;
  // 同厂商同密钥的多条模型会借出重复的 ASR 通道：按 (型号, 来源) 去重
  const remoteAsr: any[] = [];
  const seenAsr = new Set<string>();
  for (const p of (asr?.remote || [])) {
    const k = `${p.model}|${p.source}`;
    if (seenAsr.has(k)) continue;
    seenAsr.add(k);
    remoteAsr.push(p);
  }

  return (
    <div className="page page-fixed"><div className="page-narrow fixed-col">
      <div className="row-between" style={{ marginBottom: 14 }}>
        <div>
          <div className="small muted">本地模式使用你自行配置的模型（OpenAI 兼容 / DashScope 等）；云端模式直接沿用云端已授权模型。</div>
        </div>
        <button className="btn" onClick={load}><RefreshCw size={14} /> 刷新</button>
      </div>

      <div className="grid fixed-panels" style={{ gridTemplateColumns: 'minmax(0, 1fr) 360px' }}>
        <div className="card panel">
          <div className="row-between" style={{ marginBottom: 10 }}>
            <strong><span className="mgr-icon"><Server size={14} /></span> 本地模型 ({items.length})</strong>
            <span className="small faint">当前默认：{activeName || '未选择'}</span>
          </div>
          <div className="panel-scroll">
          {items.length === 0 && <div className="muted small" style={{ textAlign: 'center', padding: 14 }}>
            <div style={{ opacity: .55, marginBottom: 4 }}><Cpu size={22} /></div>
            还没有配置本地模型，在右侧新增
          </div>}
          {items.map((m) => {
            const modelName = m.modelName ?? m.model_name ?? '';
            const baseUrl = m.baseUrl ?? m.base_url ?? '';
            const canCallTools = !!(m.supportsFunctionCall ?? m.supports_function_call);
            const canAudio = !!(m.supportsAudio ?? m.supports_audio);
            return (
              <div className={`option-row ${form.id === m.id ? 'selected' : ''}`} key={m.id}>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontWeight: 600 }}>
                    <span className={`prov-ic p-${m.provider}`}>{String(m.provider || '?')[0].toUpperCase()}</span>
                    {m.name} <span className="badge">{m.provider}</span>
                    {activeModelId === m.id && <span className="badge ok" style={{ marginLeft: 6 }}>当前使用</span>}
                    {testResult[m.id] && (
                      <span className={`badge ${testResult[m.id].ok ? 'ok' : 'err'}`}
                        style={{ marginLeft: 6 }} title={testResult[m.id].text}>
                        {testing === m.id ? '测试中…' : testResult[m.id].ok ? '连通正常' : '测试失败'}
                      </span>
                    )}
                  </div>
                  {(modelName || baseUrl) && (
                    <div className="small faint mono" style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                      title={[modelName, baseUrl].filter(Boolean).join(' · ')}>
                      {[modelName, baseUrl].filter(Boolean).join(' · ')}
                    </div>
                  )}
                  <div className="row small faint" style={{ gap: 6, flexWrap: 'wrap', marginTop: 2 }}>
                    <span className="badge mono key-badge" title={m.apiKey ? 'API 密钥（明文）' : '未设置密钥'}>
                      密钥 {m.apiKey || '未设置'}
                    </span>
                    <span className="badge">{canCallTools ? '支持工具调用' : '不支持工具调用'}</span>
                    {canAudio && <span className="badge">语音转写端点</span>}
                  </div>
                  {testResult[m.id] && !testResult[m.id].ok && (
                    <div className="small mt8" style={{ color: 'var(--red)' }}>{testResult[m.id].text}</div>
                  )}
                </div>
                <div className="row model-row-actions">
                  <button className="btn sm" onClick={() => setActiveModel(m.id)}><Check size={12} /> 选用</button>
                  <button className="btn sm" onClick={async () => {
                    try {
                      await api.updateSettings({ asrModelId: m.id });
                      notify(`语音输入将优先使用「${m.name}」`);
                      load();
                    } catch (e: any) { notify(e.message); }
                  }}><Mic size={12} /> 设为语音模型</button>
                  <button className="btn sm" onClick={() => beginEdit(m)}><Pencil size={12} /> 编辑</button>
                  <button className="btn sm" disabled={testing === m.id} onClick={() => test(m.id)}>
                    {testing === m.id ? <Loader2 size={12} className="spin" /> : <Zap size={12} />}
                    {testing === m.id ? '测试中' : '测试'}
                  </button>
                  <button className="icon-btn" title="删除模型" onClick={() => askConfirm({
                    title: '删除模型配置',
                    message: `将删除「${m.name}」的本地配置（含密钥），不影响云端已授权模型。`,
                    confirmLabel: '删除', danger: true,
                    onConfirm: async () => {
                      await api.deleteModel(m.id);
                      if (form.id === m.id) setForm({ ...EMPTY });
                      load();
                    },
                  })}><Trash2 size={13} /></button>
                </div>
              </div>
            );
          })}
          </div>
        </div>

        <div className="card panel" ref={formRef}>
          <div className="row-between">
            <strong><span className="mgr-icon blue"><Plus size={14} /></span> {form.id ? '编辑模型' : '新增本地模型'}</strong>
            {form.id && (
              <button className="btn sm" onClick={() => setForm({ ...EMPTY })}>取消编辑</button>
            )}
          </div>
          <div className="panel-scroll mt12" ref={formBodyRef}>
          <div className="col">
            <div className="field"><label>展示名称</label>
              <input className="input" value={form.name} placeholder="如 GPT-4o / Qwen-Max" onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
            <div className="field"><label>供应商</label>
              <select className="select" value={form.provider} onChange={(e) => setForm({ ...form, provider: e.target.value })}>
                <option value="openai">OpenAI / 兼容网关</option>
                <option value="dashscope">通义千问（DashScope）</option>
                <option value="deepseek">DeepSeek</option>
                <option value="zhipu">智谱 GLM</option>
                <option value="moonshot">Kimi（Moonshot）</option>
                <option value="ollama">Ollama 本机模型</option>
                <option value="custom">自建兼容网关</option>
              </select>
            </div>
            <div className="field"><label>模型名称</label>
              <input className="input" value={form.modelName} placeholder="gpt-4o-mini" onChange={(e) => setForm({ ...form, modelName: e.target.value })} /></div>
            <div className="field"><label>接口地址</label>
              <input className="input" value={form.baseUrl} onChange={(e) => setForm({ ...form, baseUrl: e.target.value })} /></div>
            <div className="field"><label>API 密钥{form.id ? '（留空则沿用原密钥）' : ''}</label>
              <input className="input mono" ref={apiKeyRef} type="text" autoComplete="off" spellCheck={false}
                value={form.apiKey} placeholder="sk-..."
                onChange={(e) => setForm({ ...form, apiKey: e.target.value })} /></div>
            <label className="row small muted"><input type="checkbox" checked={form.supportsFunctionCall}
              onChange={(e) => setForm({ ...form, supportsFunctionCall: e.target.checked })} /> 支持工具调用（智能体执行任务必需）</label>
            <label className="row small muted"><input type="checkbox" checked={form.supportsAudio}
              onChange={(e) => setForm({ ...form, supportsAudio: e.target.checked })} /> 该端点本身就是语音转写接口</label>
            <details className="diag">
              <summary>语音转写是怎么借用密钥的？</summary>
              <div className="small faint mt8">不勾也能语音：只要填了 API 密钥，语音输入会借它调用厂商的转写型号（通义 qwen3-asr-flash / OpenAI whisper-1 / 智谱 glm-asr），先试上方地址再试厂商公共网关。只有端点本身就是转写接口（自建网关、私有化部署）才需要勾选。</div>
            </details>
            <button className="btn primary" onClick={save}>{form.id ? '保存修改' : '保存模型'}</button>
          </div>

          <div className="card mt16">
        <div className="row-between">
          <strong><span className="mgr-icon green"><Mic size={14} /></span> 语音输入</strong>
          <button className="btn sm" onClick={refreshAsr}><RefreshCw size={12} /> 刷新</button>
        </div>
        <div className="row small mt12" style={{ gap: 10, alignItems: 'center' }}>
          <span className="muted">转写通道</span>
          <select className="select" style={{ maxWidth: 300 }} value={asr?.engine || 'auto'}
            onChange={async (e) => {
              try {
                await api.updateSettings({ voiceEngine: e.target.value });
                setAsr({ ...(asr || {}), engine: e.target.value });
                notify('语音通道已切换');
              } catch (err: any) { notify(err.message); }
            }}>
            <option value="auto">自动：先远程，失败落本地</option>
            <option value="remote">仅远程（借用模型密钥）</option>
            <option value="local">仅本地 whisper（音频不出本机）</option>
          </select>
        </div>
        <div className="col mt8">
          <div className="small muted">远程：{remoteAsr.length
            ? '无需配置，按顺序自动尝试（借用对话模型的密钥调用厂商转写服务）'
            : '暂无可借的密钥——先在上方保存一条填了 API 密钥的模型'}</div>
          {remoteAsr.slice(0, 4).map((p: any, i: number) => (
            <div className="small faint mono" key={`${p.model}-${i}`}>
              {p.label} · {p.model} · {p.source === 'marked' ? '本机端点' : '借用密钥'}
            </div>
          ))}
        </div>
        <div className="row small mt12" style={{ gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <span className="muted">本地：</span>
          <span className={`badge ${local.engineReady ? 'ok' : ''}`}>{local.engineReady ? '引擎已装' : '引擎未装'}</span>
          <span className={`badge ${(local.models || []).length ? 'ok' : ''}`}>
            {(local.models || []).length ? `模型 ${(local.models || []).join('/')}` : '模型未下载'}
          </span>
          {!local.engineReady && (
            <button className="btn sm" disabled={asrBusy} onClick={installEngine}>
              <Download size={12} /> {local.engineTask?.state === 'running' ? '安装中…' : '安装本地引擎'}
            </button>
          )}
          {local.engineReady && (
            <>
              <select className="select" style={{ maxWidth: 110 }} value={local.wanted || 'base'}
                onChange={async (e) => {
                  try { await api.updateSettings({ whisperModel: e.target.value }); refreshAsr(); }
                  catch (err: any) { notify(err.message); }
                }}>
                <option value="tiny">tiny</option>
                <option value="base">base</option>
                <option value="small">small</option>
                <option value="medium">medium</option>
              </select>
              <button className="btn sm" disabled={asrBusy}
                onClick={() => downloadModel(local.wanted || 'base')}>
                <Download size={12} /> {local.downloading?.state === 'running' ? '下载中…' : '下载本地模型'}
              </button>
            </>
          )}
        </div>
        {local.engineTask?.state === 'failed' && (
          <div className="small mt8" style={{ color: 'var(--red)' }}>
            引擎安装失败：{String(local.engineTask?.output || '').slice(-200)}
          </div>
        )}
        {local.downloading?.state === 'failed' && (
          <div className="small mt8" style={{ color: 'var(--red)' }}>
            模型下载失败：{String(local.downloading?.error || '').slice(0, 200)}
          </div>
        )}
        <div className="small faint mt8">
          本地引擎约 60MB 依赖 + 模型 75~145MB，装完不联网也能转写；模型随用户数据存放，卸载时一起清理。
        </div>
      </div>

      <div className="card mt16">
        <div className="row-between">
          <strong><span className="mgr-icon"><Cloud size={14} /></span> 云端已授权模型 ({cloudModels.length})</strong>
          <span className="small faint">点一下带入右上方表单，补上密钥即可用于本地模式</span>
        </div>
        <div className="small muted mt8">云端模式下可直接选用；本地模式请从上方配置真实厂商密钥。</div>
        <div className="row mt12" style={{ flexWrap: 'wrap' }}>
          {cloudModels.map((m) => (
            <button className="chip chip-action" key={m.id} title="带入到新增模型表单"
              onClick={() => bringToForm(m)}>
              {m.name}{m.modelName && m.modelName !== m.name ? ` (${m.modelName})` : ''} <Plus size={11} />
            </button>
          ))}
          {cloudModels.length === 0 && <span className="small faint">未登录云端或暂无授权模型</span>}
        </div>
          </div>
          </div>
        </div>
      </div>
    </div></div>
  );
}
