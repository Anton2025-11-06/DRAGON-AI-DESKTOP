import React, { useEffect, useState } from 'react';
import {
  Plus, Trash2, RefreshCw, CloudDownload, KeyRound, Server, Inbox, Plug, X, Pencil,
  Activity, Sparkles, Compass, UploadCloud, Loader2, Monitor,
} from 'lucide-react';
import { api } from '../api/client';
import { useAppStore } from '../store/useAppStore';
import CliAuthDialog from '../components/CliAuthDialog';
import McpAuthDialog from '../components/McpAuthDialog';
import McpToolsDialog, { ToolList } from '../components/McpToolsDialog';

const EMPTY = {
  id: undefined as number | undefined,
  cloudId: undefined as number | undefined,
  name: '',
  description: '',
  type: 'SSE',
  url: '',
  command: '',
  args: '',
  env: '',
  authType: 'NONE',
  authScope: 'SHARED',
  authConfig: '',
  authValues: '',
  status: true,
};

const TYPE_LABEL: Record<string, string> = {
  STREAMABLE_HTTP: 'Streamable HTTP', SSE: 'SSE', STDIO: 'STDIO', BUILTIN: '内置能力',
};

/** 认证方式字典（与云端 crud.tsx / 后端 mcp_auth.AUTH_* 一一对应） */
const AUTH_TYPES = [
  { value: 'NONE', label: '无需认证' },
  { value: 'STATIC', label: '静态凭证' },
  { value: 'OAUTH', label: 'OAuth 跳转' },
  { value: 'DEVICE', label: '设备码授权' },
  { value: 'CLI', label: 'CLI 托管登录' },
];
const AUTH_LABEL: Record<string, string> = Object.fromEntries(AUTH_TYPES.map((a) => [a.value, a.label]));

/** STDIO 起的是子进程，没有浏览器回跳地址，这两种认证选了也永远认证不完 */
const STDIO_UNSUPPORTED_AUTH = new Set(['DEVICE', 'OAUTH']);

/** 认证配置的示例与说明：与云端 crud.tsx 的 AUTH_HINTS 逐字一致，按认证方式切换 */
const AUTH_HINTS: Record<string, { helper: string; placeholder: string }> = {
  CLI: {
    placeholder:
      '{"installCommand":"npm i -g xxx-cli","checkCommand":"command -v xxx",' +
      '"loginCommand":"xxx auth login --device -y","logoutCommand":"xxx auth logout -y",' +
      '"statusCommand":"xxx auth status --format json",' +
      '"statusMatchJson":{"authenticated":true},"authUrlDomain":"login.xxx.com"}',
    helper:
      '必填：loginCommand、statusCommand、登录判据（statusMatch 或 statusMatchJson）。' +
      '登录命令得选不等本机回调的形态——沙箱里的 ' +
      '127.0.0.1 不是用户浏览器那台机器，dws 用 --device。' +
      '不必填 token：这类登录态由 CLI 自己在沙箱里维护，平台只登记你认证过；' +
      '厂商肯把 token 交出来时才填 tokenCommand/tokenPath（那就要真能读到）。' +
      '建议填 logoutCommand：每次发起认证都先撤掉上一次那份，否则沙箱里残留的旧登录态' +
      '会让第一次探针就命中，人没扫也报已认证。可选 installCommand/checkCommand/' +
      'loginTimeout/pathExtra/loginEnv（跑命令前导出到沙箱 shell，如 DWS_CHANNEL）',
  },
  DEVICE: {
    placeholder:
      '留空即可\n端点特殊时才填: {"issuer":"https://auth.example.com",' +
      '"deviceAuthorizationUrl":"https://.../device","scopes":"read"}',
    helper:
      '留空即可：保存后自动发现设备码端点。端点特殊时才填，可点「发现端点」先把端点填进来再改',
  },
  OAUTH: {
    placeholder:
      '留空即可\n端点特殊时才填: {"issuer":"https://auth.example.com",' +
      '"authorizeUrl":"...","tokenUrl":"...","scopes":"openid","clientId":"..."}',
    helper:
      '留空即可：保存后自动发现端点、按需动态注册客户端。要覆盖就点「发现端点」先把端点填进来再改；' +
      '钉钉这类非标 IdP 另有 pkce/tokenBody/paramAliases/authorizeParams 四个口子；' +
      'clientSecret 只写不读：这里不填即沿用已存的那份，填新值才替换，填空串才是清空',
  },
  STATIC: {
    placeholder:
      '{"fields":[{"key":"API_KEY","label":"API Key","secret":true}],' +
      '"headers":{"Authorization":{"field":"API_KEY","prefix":"Bearer "}}}',
    helper:
      '必填：fields（至少一项、key 不重复）+ headers 或 query 至少一个注入位置；' +
      '映射里引用的 field 必须在 fields 里声明过',
  },
};
const AUTH_HINT_FALLBACK = { helper: 'JSON 对象格式', placeholder: '{"...":"..."}' };

/** 「填充示例」样板（与云端一致） */
const SAMPLE_AUTH_CONFIG: Record<string, any> = {
  CLI: {
    installCommand: 'npm i -g xxx-cli',
    checkCommand: 'command -v xxx-cli',
    loginCommand: 'xxx-cli auth login --device -y',
    logoutCommand: 'xxx-cli auth logout -y',
    loginTimeout: 900,
    statusCommand: 'xxx-cli auth status --format json',
    statusMatchJson: { authenticated: true },
    authUrlDomain: 'login.xxx.com',
    pathExtra: '/usr/local/bin:/root/.npm-global/bin',
    loginEnv: { XXX_LANG: 'zh' },
    scanHint: '在打开的页面里确认授权即可，确认后可以关掉标签页，回到这里等结果',
  },
  STATIC: {
    fields: [{ key: 'API_KEY', label: 'API Key', secret: true }],
    headers: { Authorization: { field: 'API_KEY', prefix: 'Bearer ' } },
  },
};
const SAMPLE_STDIO = {
  args: '["-y", "@modelcontextprotocol/server-filesystem", "/data"]',
  command: 'npx',
};
const SAMPLE_URL: Record<string, string> = {
  SSE: 'http://127.0.0.1:3000/sse',
  STREAMABLE_HTTP: 'https://mcp.example.com/mcp',
};

/** 常用连接器目录：一键预填表单，降低手填 URL 门槛 */
const CATALOG = [
  { name: '钉钉', url: '', hint: '云端同步后走 CLI 认证', type: 'SSE' },
  { name: '飞书', url: '', hint: '云端同步后走 CLI 认证', type: 'SSE' },
  { name: 'GitHub', url: 'https://api.githubcopilot.com/mcp/', hint: 'Streamable HTTP', type: 'STREAMABLE_HTTP' },
  { name: 'Notion', url: 'https://mcp.notion.com/mcp', hint: 'Streamable HTTP', type: 'STREAMABLE_HTTP' },
  { name: '腾讯文档', url: '', hint: '云端同步后走 CLI 认证', type: 'SSE' },
];

function isCliAuth(conn: any): boolean {
  return String(conn?.authType || '').toUpperCase() === 'CLI' && !!conn?.cloudId;
}

function parseJsonText(text: string, label: string): any {
  const raw = String(text ?? '').trim();
  if (!raw) return undefined;
  try {
    return JSON.parse(raw);
  } catch {
    throw new Error(`${label}不是合法的 JSON`);
  }
}

function parseJsonObject(text: string, label: string): Record<string, any> | undefined {
  const data = parseJsonText(text, label);
  if (data === undefined) return undefined;
  if (!data || typeof data !== 'object' || Array.isArray(data)) {
    throw new Error(`${label}必须是 JSON 对象`);
  }
  return data as Record<string, any>;
}

function parseJsonArray(text: string, label: string): any[] | undefined {
  const data = parseJsonText(text, label);
  if (data === undefined) return undefined;
  if (!Array.isArray(data)) throw new Error(`${label}必须是 JSON 数组`);
  return data;
}

function stringifyPretty(value: any): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'string') return value;
  if (typeof value === 'object' && Object.keys(value).length === 0) return '';
  return JSON.stringify(value, null, 2);
}

function fmtExpiry(v: any): string {
  if (v === null || v === undefined || v === '') return '';
  if (typeof v === 'number' || /^\d+$/.test(String(v))) {
    const d = new Date(Number(v) * 1000);
    return Number.isNaN(d.getTime()) ? '' : d.toLocaleString();
  }
  return String(v);
}

export default function ConnectorsView() {
  const { notify, askConfirm } = useAppStore();
  const [items, setItems] = useState<any[]>([]);
  const [form, setForm] = useState<any>({ ...EMPTY });
  const [formOn, setFormOn] = useState(false);
  const [cliTarget, setCliTarget] = useState<any | null>(null);
  const [authTarget, setAuthTarget] = useState<any | null>(null);
  const [toolsTarget, setToolsTarget] = useState<any | null>(null);
  const [authStates, setAuthStates] = useState<Record<string, { authorized: boolean; expired: boolean; expiresAt?: string | null }>>({});
  const [busy, setBusy] = useState('');
  const [testResult, setTestResult] = useState<any | null>(null);

  const loadStates = async () => {
    try { setAuthStates(await api.cliStates()); } catch { /* 离线不挡列表 */ }
  };
  const load = async () => {
    try {
      const res = await api.connectors();
      // 内置连接器排最前：一进来就能看到「电脑操控」并直接启用/停用
      const list = [...(res.items || [])].sort(
        (a: any, b: any) => (a.source === 'builtin' ? 0 : 1) - (b.source === 'builtin' ? 0 : 1));
      setItems(list);
    } catch (e: any) { notify(e.message); }
    void loadStates();
  };
  useEffect(() => { load(); }, []);

  const toggleBuiltin = async (c: any) => {
    try {
      await api.saveConnector({ id: c.id, name: c.name, status: !c.status });
      notify(c.status ? `已停用「${c.name}」` : `已启用「${c.name}」`);
      load();
    } catch (e: any) { notify(`切换失败：${e.message}`); }
  };

  const resetForm = () => {
    setForm({ ...EMPTY });
    setFormOn(false);
    setTestResult(null);
  };

  const openNew = (prefill: any = {}) => {
    setTestResult(null);
    setForm({ ...EMPTY, ...prefill });
    setFormOn(true);
  };

  const openEdit = (c: any) => {
    setTestResult(null);
    setForm({
      ...EMPTY,
      id: c.id,
      cloudId: c.cloudId || undefined,
      name: c.name || '',
      description: c.description || '',
      type: c.type && c.type !== 'BUILTIN' ? c.type : 'SSE',
      url: c.url || '',
      command: c.command || '',
      args: Array.isArray(c.args) && c.args.length ? JSON.stringify(c.args, null, 2) : '',
      env: c.env && typeof c.env === 'object' && Object.keys(c.env).length ? JSON.stringify(c.env, null, 2) : '',
      authType: c.authType || 'NONE',
      authScope: c.authScope || 'SHARED',
      authConfig: stringifyPretty(c.authConfig || {}),
      authValues: '',
      status: c.status !== false,
    });
    setFormOn(true);
  };

  const changeType = (type: string) => {
    let authType = form.authType;
    if (type === 'STDIO' && STDIO_UNSUPPORTED_AUTH.has(authType)) {
      authType = 'NONE';
      notify('STDIO 连接不支持 OAuth / 设备码，认证方式已复位为「无需认证」');
    }
    setForm({ ...form, type, authType });
  };

  /** 表单 → 后端请求体（args/env/authConfig/authValues 在这一处 JSON 文本转对象） */
  const buildPayload = (opts: { syncCloud?: boolean } = {}) => {
    const payload: any = {
      name: String(form.name || '').trim(),
      type: form.type,
      description: String(form.description || '').trim(),
      status: form.status !== false,
      authType: form.authType || 'NONE',
      authScope: form.authScope || 'SHARED',
      authConfig: {},
    };
    if (form.id) payload.id = form.id;
    // 测试时带上 cloudId：云端内网地址本地连不上可回退云探测（保存时会忽略该字段）
    if (form.cloudId) payload.cloudId = form.cloudId;
    if (form.type === 'STDIO') {
      payload.command = String(form.command || '').trim();
      payload.args = parseJsonArray(form.args, '启动参数') || [];
      payload.env = parseJsonObject(form.env, '环境变量') || {};
      payload.url = '';
    } else {
      payload.url = String(form.url || '').trim();
      payload.command = '';
      payload.args = [];
      payload.env = {};
    }
    if (form.authType && form.authType !== 'NONE') {
      payload.authConfig = parseJsonObject(form.authConfig, '认证配置') || {};
    }
    if (form.authType === 'STATIC' && form.authScope !== 'USER') {
      const vals = parseJsonObject(form.authValues, '凭证取值');
      if (vals && Object.keys(vals).length > 0) payload.authValues = vals;
    }
    if (opts.syncCloud === false) payload.syncCloud = false;
    return payload;
  };

  const save = async (pushCloud = false) => {
    if (!String(form.name || '').trim()) { notify('请输入服务名称'); return; }
    if (!String(form.description || '').trim()) { notify('请输入 MCP 描述'); return; }
    if (form.type === 'STDIO') {
      if (!String(form.command || '').trim()) { notify('请填写 STDIO 启动命令'); return; }
    } else if (!String(form.url || '').trim()) {
      notify('请填写连接 URL');
      return;
    }
    let payload: any;
    try {
      payload = buildPayload({ syncCloud: !pushCloud });
    } catch (e: any) { notify(e.message); return; }
    setBusy(pushCloud ? 'push' : 'save');
    try {
      const saved: any = await api.saveConnector(payload);
      const savedId = Number(saved?.id || form.id || 0);
      if (pushCloud && savedId) {
        try {
          await api.pushConnector(savedId);
          notify('已保存并同步到云端');
        } catch (e: any) {
          notify(`已保存到本地，但同步云端失败：${e.message}`);
        }
      } else if (saved?.cloudId) {
        notify('已保存并同步更新云端配置');
      } else {
        notify('连接器已保存');
      }
      resetForm();
      load();
    } catch (e: any) {
      notify(`保存失败：${e.message}`);
    } finally { setBusy(''); }
  };

  const testForm = async () => {
    let payload: any;
    try { payload = buildPayload(); } catch (e: any) { notify(e.message); return; }
    setBusy('test');
    setTestResult(null);
    try {
      const res: any = await api.testConnector(payload);
      setTestResult(res || { success: false, errorMessage: '测试返回为空' });
    } catch (e: any) {
      setTestResult({ success: false, errorMessage: e?.message || String(e) });
    } finally { setBusy(''); }
  };

  const fillSample = () => {
    const next = { ...form };
    const filled: string[] = [];
    const put = (key: string, label: string, value: string) => {
      const current = next[key];
      const blank = current === undefined || current === null || String(current).trim() === '';
      if (value && blank) { next[key] = value; filled.push(label); }
    };
    const type = String(next.type || 'SSE');
    if (type === 'STDIO') {
      put('command', '启动命令', SAMPLE_STDIO.command);
      put('args', '启动参数', SAMPLE_STDIO.args);
    } else {
      put('url', '连接 URL', type === 'STREAMABLE_HTTP' ? SAMPLE_URL.STREAMABLE_HTTP : SAMPLE_URL.SSE);
    }
    const authType = String(next.authType || '');
    const sample = SAMPLE_AUTH_CONFIG[authType];
    if (sample) put('authConfig', '认证配置', JSON.stringify(sample, null, 2));
    if (authType === 'DEVICE' || authType === 'OAUTH') {
      notify('OAuth / 设备码不必填认证配置：端点会在保存后自动发现');
    }
    if (authType === 'STATIC') {
      notify('凭证取值没给示例：那是真密钥，示例值只会把连接测成鉴权失败');
    }
    if (filled.length === 0) {
      notify('相关的框都已经填过了，没有需要补示例的空格');
      return;
    }
    setForm(next);
    notify(`已填入示例：${filled.join('、')}，改成真实值后再保存`);
  };

  const discoverEndpoints = async () => {
    const type = String(form.authType || '');
    if (type !== 'OAUTH' && type !== 'DEVICE') {
      notify('只有 OAuth / 设备码认证需要探授权端点');
      return;
    }
    let config: any;
    try { config = parseJsonObject(form.authConfig, '认证配置') || {}; } catch (e: any) { notify(e.message); return; }
    setBusy('discover');
    try {
      const meta: any = await api.discoverConnectorAuth({
        url: String(form.url || '').trim(), authType: type, authConfig: config,
      });
      // 手填值优先：探到的只填空格子
      const merged: any = { ...(config || {}) };
      const fill = (key: string, value: any) => {
        if (!String(merged[key] || '').trim() && value) merged[key] = value;
      };
      fill('authorizeUrl', meta?.authorizationEndpoint);
      fill('deviceAuthorizationUrl', meta?.deviceAuthorizationEndpoint);
      fill('issuer', meta?.issuer);
      fill('registrationUrl', meta?.registrationEndpoint);
      fill('scopes', meta?.scopesSupported);
      fill('tokenUrl', meta?.tokenEndpoint);
      setForm((f: any) => ({ ...f, authConfig: JSON.stringify(merged, null, 2) }));
      notify('已填入发现的端点');
    } catch (e: any) {
      notify(`没能发现授权端点：${e.message}`);
    } finally { setBusy(''); }
  };

  const stateOf = (c: any): any => {
    if (String(c?.authType || 'NONE') === 'NONE') return { authorized: true, expired: false };
    if (c?.cloudId) return authStates[String(c.cloudId)] || null;
    return c?.authState || null;
  };
  const authOn = (c: any): boolean => {
    const st = stateOf(c);
    return !!st && !!st.authorized && !st.expired;
  };

  const authDot = (c: any) => {
    if (String(c?.authType || 'NONE') === 'NONE') return <span className="dot ok" title="无需认证" />;
    const st = stateOf(c);
    if (!st) return <span className="dot" title="认证状态未知" />;
    if (st.authorized && !st.expired) {
      const exp = fmtExpiry(st.expiresAt);
      return <span className="dot ok" title={exp ? `已认证，有效期至 ${exp}` : '已认证'} />;
    }
    return <span className="dot wait" title={st.expired ? '认证已过期' : '未认证'} />;
  };

  const openAuth = (c: any) => {
    if (isCliAuth(c)) { setCliTarget(c); return; }
    setAuthTarget({ ...c, __reauth: authOn(c) });
  };

  const authHint = AUTH_HINTS[String(form.authType || '')] || AUTH_HINT_FALLBACK;
  const authOptions = AUTH_TYPES.filter((a) => form.type !== 'STDIO' || !STDIO_UNSUPPORTED_AUTH.has(a.value));
  const editingCloud = !!(form.id && form.cloudId);
  const isLocalOrNew = !form.id || !form.cloudId;

  return (
    <div className="page page-fixed"><div className="page-narrow fixed-col">
      <div className="row-between" style={{ marginBottom: 12 }}>
        <div>
          <div className="small muted">
            MCP 连接器让智能体接入外部平台：在对话中按需挂载；支持无需认证 / 静态凭证 / OAuth 跳转 / 设备码授权 / CLI 托管登录五种认证，云端同账号连接器可一键同步。
          </div>
        </div>
        <div className="row">
          <button className="btn" onClick={load}><RefreshCw size={14} /> 刷新</button>
          <button className="btn" onClick={async () => {
            try {
              const r: any = await api.syncCloudConnectors();
              notify(r?.message || '已同步');
              load();
            } catch (e: any) { notify(e.message); }
          }}><CloudDownload size={14} /> 同步云端</button>
          <button className="btn primary" onClick={() => openNew()}>
            <Plus size={14} /> 自定义连接器
          </button>
        </div>
      </div>

      <div className="row catalog-row">
        <span className="small faint">常用目录：</span>
        {CATALOG.map((c) => (
          <button key={c.name} className="chip chip-action" title={c.hint}
            onClick={() => {
              if (c.url) {
                openNew({ name: c.name, type: c.type, url: c.url });
              } else {
                notify(`「${c.name}」建议先点「同步云端」拉取官方配置，再走认证`);
              }
            }}>{c.name}</button>
        ))}
      </div>

      <div className="grid conn-grid fixed-panels">
        <div className="card panel">
          <div className="row-between" style={{ marginBottom: 10 }}>
            <strong><span className="mgr-icon"><Server size={14} /></span> 我的连接器</strong>
            <span className="badge">{items.length}</span>
          </div>
          <div className="panel-scroll">
            {items.length === 0 && <div className="muted small" style={{ textAlign: 'center', padding: 18 }}>
              <div style={{ opacity: .55, marginBottom: 4 }}><Inbox size={18} /></div>
              暂无连接器：同步云端，或从常用目录 / 自定义添加
            </div>}
            <div className="conn-cards">
              {items.map((c) => {
                const builtin = c.source === 'builtin';
                const authType = String(c.authType || 'NONE');
                const st = stateOf(c);
                const urlLine = builtin
                  ? '内置 Windows 桌面操控（computer_use_* 工具）'
                  : (c.url || c.command || (c.cloudId ? '云端托管（地址未下发）' : '未配置连接地址'));
                const titleTip = [c.description, urlLine].filter(Boolean).join('\n');
                return (
                <div className="list-row" key={c.id} style={builtin && !c.status ? { opacity: .62 } : undefined}>
                  <span className={`list-row-ic ${builtin ? '' : 'blue'}`}>
                    {builtin ? <Monitor size={15} /> : <Plug size={15} />}
                    {builtin
                      ? <span className={`dot ${c.status ? 'ok' : ''}`} title={c.status ? '已启用' : '已停用'} />
                      : authDot(c)}
                  </span>
                  <div className="list-row-main">
                    <div className="list-row-head">
                      <span className="list-row-title" title={c.name}>{c.name}</span>
                      {builtin ? (
                        <>
                          <span className="badge">内置</span>
                          <span className="badge">{TYPE_LABEL[c.type] || c.type}</span>
                          {!c.status && <span className="badge">已停用</span>}
                        </>
                      ) : (
                        <>
                          <span className="badge">{TYPE_LABEL[c.type] || c.type}</span>
                          {authType !== 'NONE' && (
                            <span className={`badge auth-${authType.toLowerCase()}`}>{AUTH_LABEL[authType] || authType}</span>
                          )}
                          {authType !== 'NONE' && st && (
                            st.authorized && !st.expired
                              ? <span className="badge ok" title={fmtExpiry(st.expiresAt) ? `有效期至 ${fmtExpiry(st.expiresAt)}` : '长期有效'}>已认证</span>
                              : <span className={`badge ${st.expired ? 'err' : 'wait'}`}>{st.expired ? '认证已过期' : '未认证'}</span>
                          )}
                          {(c.source === 'cloud' || c.cloudId) && <span className="badge cloud">云端</span>}
                          {!c.status && <span className="badge">已停用</span>}
                        </>
                      )}
                    </div>
                    <div className="list-row-sub" title={titleTip}>{c.description || urlLine}</div>
                    {c.description && (
                      <div className="list-row-sub mono" title={urlLine}>{urlLine}</div>
                    )}
                  </div>
                  <div className="list-row-actions">
                    {builtin ? (
                      <button className="btn ghost xs" title={c.status ? '停用后对话中将不再提供电脑操控工具' : '重新启用电脑操控'}
                        onClick={() => toggleBuiltin(c)}>{c.status ? '停用' : '启用'}</button>
                    ) : (<>
                      {authType !== 'NONE' && (
                        <button className="btn ghost xs" title="按该连接声明的认证方式完成凭证填写 / 扫码 / 登录"
                          onClick={() => openAuth(c)}>
                          <KeyRound size={12} /> {isCliAuth(c)
                            ? (authOn(c) ? '重新认证' : '认证')
                            : (authOn(c) ? '重新认证' : '连接认证')}
                        </button>
                      )}
                      <button className="icon-btn" title="测试连接 · 查看工具数量/详情并做工具调用测试"
                        onClick={() => setToolsTarget(c)}>
                        <Activity size={14} />
                      </button>
                      <button className="icon-btn" title="编辑" onClick={() => openEdit(c)}><Pencil size={14} /></button>
                      <button className="icon-btn danger" title="删除" onClick={() => askConfirm({
                        title: '删除连接器',
                        message: `将删除「${c.name}」的本地配置；云端副本不受影响。`,
                        confirmLabel: '删除', danger: true,
                        onConfirm: async () => {
                          try { await api.deleteConnector(c.id); load(); }
                          catch (e: any) { notify(e.message); }
                        },
                      })}><Trash2 size={14} /></button>
                    </>)}
                  </div>
                </div>
                );
              })}
            </div>
          </div>
        </div>

        <div className="card panel">
          <div className="row-between" style={{ marginBottom: 10 }}>
            <strong><span className="mgr-icon blue"><Plug size={14} /></span> {form.id ? '编辑连接器' : '新增连接器'}</strong>
            {formOn && <button className="icon-btn" onClick={resetForm}><X size={15} /></button>}
          </div>
          {!formOn ? (
            <div className="small muted" style={{ padding: '12px 4px', lineHeight: 1.7 }}>
              点右上角「自定义连接器」或常用目录开始配置，字段与云端连接器管理页一致。<br />
              连接类型：SSE / Streamable HTTP 填连接地址；STDIO 填启动命令与参数。<br />
              认证方式：无需认证 / 静态凭证 / OAuth 跳转 / 设备码授权 / CLI 托管登录；需要登录的连接保存后点行上的「连接认证」。<br />
              保存后点行上的测试按钮可测试连接、查看工具数量与详情，并对单个工具做调用测试。<br />
              云端关联的连接保存时会同步更新云端；本地新建的保存后可「保存并同步到云端」。
            </div>
          ) : (
            <div className="panel-scroll">
              <div className="col">
                <div className="field">
                  <label>服务名称 *</label>
                  <input className="input" value={form.name} placeholder="请输入服务名称"
                    onChange={(e) => setForm({ ...form, name: e.target.value })} />
                </div>
                <div className="field">
                  <label>描述 *</label>
                  <textarea className="textarea" rows={2} value={form.description}
                    placeholder="这个 MCP 连接是做什么的"
                    onChange={(e) => setForm({ ...form, description: e.target.value })} />
                  <div className="field-help">深度探索智能体靠这句话决定调不调这个工具，写清能做什么、不能做什么</div>
                </div>
                <div className="field">
                  <label>连接类型</label>
                  <select className="select" value={form.type} onChange={(e) => changeType(e.target.value)}>
                    <option value="SSE">SSE</option>
                    <option value="STREAMABLE_HTTP">Streamable HTTP</option>
                    <option value="STDIO">STDIO</option>
                  </select>
                  <div className="field-help">STDIO 起子进程，填启动命令；SSE / Streamable HTTP 填连接地址</div>
                </div>
                {form.type === 'STDIO' ? (
                  <>
                    <div className="field">
                      <label>启动命令</label>
                      <input className="input" value={form.command} placeholder="例如: npx"
                        onChange={(e) => setForm({ ...form, command: e.target.value })} />
                    </div>
                    <div className="field">
                      <label>启动参数</label>
                      <textarea className="textarea mono" rows={3} value={form.args}
                        placeholder='JSON 数组，例如: ["@modelcontextprotocol/server-filesystem", "/data"]'
                        onChange={(e) => setForm({ ...form, args: e.target.value })} />
                    </div>
                    <div className="field">
                      <label>环境变量</label>
                      <textarea className="textarea mono" rows={3} value={form.env}
                        placeholder='例如: {"API_KEY": "your-key", "DEBUG": "true"}'
                        onChange={(e) => setForm({ ...form, env: e.target.value })} />
                      <div className="field-help">注入给 STDIO 子进程；静态凭证会自动注入，不必写在这里</div>
                    </div>
                  </>
                ) : (
                  <div className="field">
                    <label>连接 URL</label>
                    <input className="input" value={form.url}
                      placeholder="SSE: http://localhost:3000/sse；HTTP: https://host/mcp"
                      onChange={(e) => setForm({ ...form, url: e.target.value })} />
                    <div className="field-help">两种端点不通用，按 server 文档填</div>
                  </div>
                )}
                <div className="field">
                  <label>认证方式</label>
                  <select className="select" value={form.authType}
                    onChange={(e) => setForm({ ...form, authType: e.target.value })}>
                    {authOptions.map((a) => <option key={a.value} value={a.value}>{a.label}</option>)}
                  </select>
                  <div className="field-help">
                    选完方式，下面只出现这一种需要配的项；OAuth/设备码/CLI 的凭证不填这里，保存后点行上的「连接认证」扫码或登录（前两种 token 自动续期，CLI 托管的登录态在沙箱里，过期只能重新登录）
                  </div>
                </div>
                {form.authType === 'STATIC' && (
                  <div className="field">
                    <label>凭证归属</label>
                    <div className="seg-control" style={{ alignSelf: 'flex-start' }}>
                      <button type="button" className={form.authScope !== 'USER' ? 'active' : ''}
                        onClick={() => setForm({ ...form, authScope: 'SHARED' })}>连接级共用</button>
                      <button type="button" className={form.authScope === 'USER' ? 'active' : ''}
                        onClick={() => setForm({ ...form, authScope: 'USER' })}>每人一份</button>
                    </div>
                    <div className="field-help">连接级共用：密钥填在下面；每人一份：各自在「连接认证」里填</div>
                  </div>
                )}
                {form.authType !== 'NONE' && (
                  <div className="field">
                    <label>认证配置</label>
                    <textarea className="textarea mono" rows={5} value={form.authConfig}
                      placeholder={authHint.placeholder}
                      onChange={(e) => setForm({ ...form, authConfig: e.target.value })} />
                    <div className="field-help">{authHint.helper}</div>
                  </div>
                )}
                {form.authType === 'STATIC' && form.authScope !== 'USER' && (
                  <div className="field">
                    <label>凭证取值</label>
                    <textarea className="textarea mono" rows={3} value={form.authValues}
                      placeholder='例如: {"API_KEY": "sk-xxxx"}'
                      onChange={(e) => setForm({ ...form, authValues: e.target.value })} />
                    <div className="field-help">键对应认证配置里的 fields[].key；留空表示不改动已存的值</div>
                  </div>
                )}

                {editingCloud && (
                  <div className="small faint">该连接器已关联云端，保存将同步更新云端配置。</div>
                )}
                {form.authType === 'CLI' && (
                  <div className="small faint">CLI 托管的登录态在云端沙箱里维护，保存（并同步到云端）后点行上的「认证」扫码登录。</div>
                )}

                <div className="row" style={{ flexWrap: 'wrap', gap: 8 }}>
                  <button className="btn primary" disabled={!!busy} onClick={() => save(false)}>
                    {busy === 'save' && <Loader2 size={13} className="spin" />} 保存
                  </button>
                  {isLocalOrNew && (
                    <button className="btn" disabled={!!busy} onClick={() => save(true)}>
                      {busy === 'push' ? <Loader2 size={13} className="spin" /> : <UploadCloud size={13} />} 保存并同步到云端
                    </button>
                  )}
                  <button className="btn" disabled={!!busy} onClick={fillSample}>
                    <Sparkles size={13} /> 填充示例
                  </button>
                  {form.authType !== 'CLI' && (
                    <button className="btn" disabled={!!busy} onClick={testForm}>
                      {busy === 'test' && <Loader2 size={13} className="spin" />} 测试连接
                    </button>
                  )}
                  {(form.authType === 'OAUTH' || form.authType === 'DEVICE') && (
                    <button className="btn" disabled={!!busy} onClick={discoverEndpoints}>
                      {busy === 'discover' ? <Loader2 size={13} className="spin" /> : <Compass size={13} />} 发现端点
                    </button>
                  )}
                </div>

                {testResult && (
                  <div className={`test-result ${testResult.success ? 'ok' : (testResult.authRequired ? 'warn' : 'err')}`}>
                    {testResult.success ? (
                      <div>
                        连接正常：{testResult.serverName || form.name || 'MCP Server'} · 发现 {testResult.toolCount ?? 0} 个工具 · {testResult.responseTime ?? 0}ms
                      </div>
                    ) : (
                      <>
                        <div>{testResult.errorMessage || '连接失败'}</div>
                        {testResult.authRequired && (
                          form.id ? (
                            <button className="btn sm" style={{ marginTop: 6 }}
                              onClick={() => openAuth(items.find((i) => Number(i.id) === Number(form.id))
                                || { id: form.id, name: form.name, authType: form.authType, cloudId: form.cloudId })}>
                              <KeyRound size={12} /> 去认证
                            </button>
                          ) : (
                            <div className="small" style={{ marginTop: 4 }}>请先保存连接并完成认证，再回来测试</div>
                          )
                        )}
                        {!testResult.authRequired && typeof testResult.responseTime === 'number' && testResult.responseTime > 0 && (
                          <div className="small" style={{ opacity: .8, marginTop: 4 }}>响应时间：{testResult.responseTime}ms</div>
                        )}
                      </>
                    )}
                  </div>
                )}
                {testResult?.success && Array.isArray(testResult.tools) && testResult.tools.length > 0 && (
                  <div className="tools-inline">
                    <div className="row-between" style={{ marginBottom: 6 }}>
                      <strong className="small">工具详情（{testResult.tools.length}）</strong>
                      <span className="small faint">点工具行展开参数；调用测试请保存后在行上打开</span>
                    </div>
                    <ToolList tools={testResult.tools} />
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
      {cliTarget && (
        <CliAuthDialog connector={cliTarget}
          onClose={() => { setCliTarget(null); load(); }}
          onAuthorized={() => { loadStates(); load(); }} />
      )}
      {authTarget && (
        <McpAuthDialog connector={authTarget} reauth={!!authTarget.__reauth}
          onClose={() => { setAuthTarget(null); load(); }}
          onAuthorized={() => { loadStates(); load(); }} />
      )}
      {toolsTarget && (
        <McpToolsDialog connector={toolsTarget} onClose={() => setToolsTarget(null)} />
      )}
    </div></div>
  );
}
