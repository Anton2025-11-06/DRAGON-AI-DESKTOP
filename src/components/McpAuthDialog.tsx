import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  X, ExternalLink, RefreshCw, LogOut, Copy, CheckCircle2, AlertTriangle,
  Loader2, ShieldCheck,
} from 'lucide-react';
import { api } from '../api/client';
import { openExternal, useAppStore } from '../store/useAppStore';

/**
 * MCP 连接器通用现场认证弹窗（对齐云端 AuthModal：STATIC / OAUTH / DEVICE / NONE）。
 *
 * 后端 /connectors/{id}/auth-connect 按连接声明的认证方式回 mode，弹窗据此分支：
 * - STATIC：按 authConfig.fields 动态渲染凭证表单，提交 /auth-values；
 * - OAUTH：外部浏览器打开授权页，同时按 3s 轮询 /auth-poll（云端回调会存好 token）；
 * - DEVICE：展示用户码与扫码地址，按服务端 interval 轮询（slow_down 自动放慢）；
 * - NONE：无需认证；
 * CLI 托管认证由卡片上单独的 CliAuthDialog 走云端沙箱流程，不进本弹窗。
 *
 * 断开认证直接调 /auth-logout 并关闭弹窗（不在断开后自动再发起一轮授权）。
 */
type Phase = 'loading' | 'none' | 'form' | 'oauth' | 'device' | 'done' | 'failed';

interface Props {
  connector: any;
  /** 明确要重新认证：即便当前已认证也直接发起新一轮 */
  reauth?: boolean;
  onClose: () => void;
  /** 认证成功或断开后通知列表页刷新状态 */
  onAuthorized?: () => void;
}

const OAUTH_POLL_SEC = 3;

function isSecretField(decl: any): boolean {
  if (typeof decl?.secret === 'boolean') return decl.secret;
  const last = String(decl?.key || '')
    .split(/[^0-9A-Z]+/i)
    .filter(Boolean)
    .pop()
    ?.toLowerCase() || '';
  return ['ak', 'api_key', 'apikey', 'cert', 'credential', 'key', 'password', 'secret', 'token']
    .some((hint) => last === hint || last.endsWith(hint));
}

/** 缺省即必填（与后端 missing_static_fields 同一口径） */
const requiredField = (decl: any) => decl?.required !== false;

export default function McpAuthDialog({ connector, reauth = false, onClose, onAuthorized }: Props) {
  const { notify } = useAppStore();
  const [phase, setPhase] = useState<Phase>('loading');
  const [status, setStatus] = useState<any>({});
  const [values, setValues] = useState<Record<string, string>>({});
  const [errorText, setErrorText] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [authorizeUrl, setAuthorizeUrl] = useState('');
  const [scanHint, setScanHint] = useState('');
  const [userCode, setUserCode] = useState('');
  const [verifyUri, setVerifyUri] = useState('');
  const [remain, setRemain] = useState(0);
  const [pollNote, setPollNote] = useState('');
  const [autoOpened, setAutoOpened] = useState(false);

  const phaseRef = useRef<Phase>('loading');
  const closedRef = useRef(false);
  const pollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const tickRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const remainRef = useRef(0);
  const openedRef = useRef('');
  const deadlineRef = useRef(0);
  const checkRef = useRef<() => Promise<void>>(async () => {});

  const go = useCallback((p: Phase) => { phaseRef.current = p; setPhase(p); }, []);

  const stopTimers = useCallback(() => {
    if (pollTimerRef.current) { clearTimeout(pollTimerRef.current); pollTimerRef.current = null; }
    if (tickRef.current) { clearInterval(tickRef.current); tickRef.current = null; }
  }, []);

  /** 外部浏览器只自动打开一次同一条链接 */
  const openOnce = useCallback(async (url: string) => {
    if (!url || openedRef.current === url) return;
    openedRef.current = url;
    const ok = await openExternal(url);
    if (closedRef.current) return;
    if (ok) setAutoOpened(true);
    else setPollNote('浏览器未能自动打开，请点「打开授权页面」或复制链接手动访问');
  }, []);

  const finish = useCallback((expiresAt?: number | null) => {
    stopTimers();
    go('done');
    setStatus((s: any) => ({ ...s, authorized: true, expired: false, expiresAt: expiresAt ?? null }));
    notify(`「${connector.name}」认证成功，连接器已可用`);
    onAuthorized?.();
  }, [connector.name, go, notify, onAuthorized, stopTimers]);

  const startTick = useCallback(() => {
    if (tickRef.current) clearInterval(tickRef.current);
    tickRef.current = setInterval(() => {
      const next = remainRef.current > 0 ? remainRef.current - 1 : 0;
      remainRef.current = next;
      setRemain(next);
      if (next <= 0) {
        stopTimers();
        go('failed');
        setErrorText('授权码已超时，请重新发起认证');
      }
    }, 1000);
  }, [go, stopTimers]);

  const later = useCallback((seconds: number) => {
    if (pollTimerRef.current) { clearTimeout(pollTimerRef.current); pollTimerRef.current = null; }
    if (closedRef.current) return;
    pollTimerRef.current = setTimeout(() => { void checkRef.current(); }, Math.max(1, seconds) * 1000);
  }, []);

  const checkOnce = useCallback(async () => {
    if (closedRef.current) return;
    try {
      const ret = await api.authPoll(connector.id);
      if (!ret || closedRef.current) return;
      if (ret.authorized === true || ret.status === 'authorized') {
        finish(ret.expiresAt ?? null);
        return;
      }
      const p = phaseRef.current;
      if (p === 'device') {
        if (ret.status === 'slow_down') {
          setPollNote('授权服务器让我们慢一点，已放慢轮询');
          later(ret.interval || 8);
          return;
        }
        if (ret.status === 'expired' || ret.status === 'none') {
          stopTimers();
          go('failed');
          setErrorText('设备码已失效，请重新发起认证');
          return;
        }
        if (ret.status === 'denied') {
          stopTimers();
          go('failed');
          setErrorText(ret.message || '你在授权页拒绝了这次认证');
          return;
        }
        setPollNote('');
        later(ret.waitSeconds || ret.interval || 5);
        return;
      }
      // OAUTH：没认证就接着问，超过本次授权会话时限才判超时
      if (p === 'oauth' && (deadlineRef.current > 0 && Date.now() > deadlineRef.current || ret.expired === true)) {
        stopTimers();
        go('failed');
        setErrorText('授权会话已失效，请重新发起认证');
        return;
      }
      setPollNote('');
      later(OAUTH_POLL_SEC);
    } catch (e: any) {
      if (closedRef.current) return;
      setPollNote(`查询认证状态失败：${e?.message || e}`);
      later(phaseRef.current === 'device' ? 5 : OAUTH_POLL_SEC);
    }
  }, [connector.id, finish, go, later, stopTimers]);
  checkRef.current = checkOnce;

  const start = useCallback(async (forceReauth = false) => {
    stopTimers();
    closedRef.current = false;
    openedRef.current = '';
    deadlineRef.current = 0;
    remainRef.current = 0;
    setRemain(0);
    setErrorText('');
    setPollNote('');
    setAuthorizeUrl('');
    setScanHint('');
    setUserCode('');
    setVerifyUri('');
    setAutoOpened(false);
    go('loading');
    try {
      // 先问当前状态：已认证且不是主动重认证，就不把还能用的 token 覆盖掉
      const st = await api.authStatus(connector.id);
      if (closedRef.current) return;
      setStatus(st || {});
      if (st?.needsAuth === false) { go('none'); return; }
      if (st?.authorized && !forceReauth && !reauth) { go('done'); return; }
      const ret = await api.authConnect(connector.id, {});
      if (!ret || closedRef.current) return;
      setStatus((s: any) => ({ ...s, ...ret }));
      setScanHint(ret.scanHint || '');
      setUserCode(ret.userCode || '');
      const vUri = ret.verificationUriComplete || ret.verificationUri || '';
      setVerifyUri(vUri);
      setAuthorizeUrl(ret.authorizeUrl || '');
      const exp = Number(ret.expiresIn || 0);
      if (ret.mode === 'NONE') { go('none'); return; }
      if (ret.mode === 'STATIC') { setValues({}); go('form'); return; }
      if (ret.mode === 'DEVICE') {
        go('device');
        remainRef.current = exp;
        setRemain(exp);
        if (exp > 0) startTick();
        const link = vUri || ret.authorizeUrl || '';
        if (link) void openOnce(link);
        later(ret.interval || 5);
        return;
      }
      if (ret.mode === 'OAUTH') {
        go('oauth');
        if (exp > 0) deadlineRef.current = Date.now() + exp * 1000;
        if (ret.authorizeUrl) void openOnce(ret.authorizeUrl);
        later(OAUTH_POLL_SEC);
        return;
      }
      go('failed');
      setErrorText('CLI 托管认证请在连接器卡片上点「认证」走沙箱登录流程');
    } catch (e: any) {
      if (closedRef.current) return;
      go('failed');
      setErrorText(String(e?.message || e || '发起认证失败'));
    }
  }, [connector.id, go, later, openOnce, reauth, startTick, stopTimers]);

  useEffect(() => {
    closedRef.current = false;
    void start(false);
    return () => {
      closedRef.current = true;
      stopTimers();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [connector.id]);

  const fields: any[] = Array.isArray(status?.authConfig?.fields) ? status.authConfig.fields : [];
  const missingFields: string[] = Array.isArray(status?.missingFields) ? status.missingFields : [];
  const isUserScope = status?.authScope === 'USER';
  const authLink = verifyUri || authorizeUrl;

  const submitForm = async () => {
    const picked: Record<string, string> = {};
    const lack: string[] = [];
    for (const f of fields) {
      const key = String(f?.key || '');
      if (!key) continue;
      const val = String(values[key] || '').trim();
      if (val) picked[key] = val;
      else if (requiredField(f)) lack.push(key);
    }
    if (lack.length > 0) { notify(`请填写：${lack.join('、')}`); return; }
    setSubmitting(true);
    try {
      const ret = await api.authValues(connector.id, picked);
      finish(ret?.expiresAt ?? null);
    } catch (e: any) {
      notify(`凭证保存失败：${e?.message || e}`);
    } finally {
      setSubmitting(false);
    }
  };

  const doLogout = async () => {
    try {
      await api.authLogout(connector.id);
      notify('已断开认证');
      stopTimers();
      onAuthorized?.();
      onClose();
    } catch (e: any) {
      notify(`断开失败：${e?.message || e}`);
    }
  };

  const copyText = async (text: string, tip: string) => {
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      notify(tip);
    } catch { notify('复制失败，请手动选中复制'); }
  };

  const openNow = async (url: string) => {
    if (!url) return;
    const ok = await openExternal(url);
    if (!ok) notify('未能打开浏览器');
  };

  const expiryText = (() => {
    const at = Number(status?.expiresAt || 0);
    if (!at) return '长期有效';
    const d = new Date(at * 1000);
    return Number.isNaN(d.getTime()) ? '长期有效' : d.toLocaleString();
  })();

  const tipByPhase: Record<Phase, string> = {
    loading: '正在检查认证状态……',
    none: '该连接无需认证，可直接使用',
    form: '请填写静态凭证',
    oauth: '请在浏览器中完成授权，此处会自动检测……',
    device: '请用手机或另一台设备打开授权页面，输入验证码完成登录',
    done: '连接认证完成',
    failed: '认证未完成，可查看原因后重新发起',
  };

  return (
    <div className="modal-mask" onClick={onClose}>
      <div className="modal cli-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <span><ShieldCheck size={14} /> 连接认证 · {connector.name}</span>
          <button className="icon-btn" onClick={onClose}><X size={15} /></button>
        </div>
        <div className="modal-body">
          <div className="cli-status">
            {phase === 'loading' && <Loader2 size={16} className="spin" />}
            {phase === 'done' && <CheckCircle2 size={16} style={{ color: 'var(--green)' }} />}
            {phase === 'none' && <CheckCircle2 size={16} style={{ color: 'var(--green)' }} />}
            {phase === 'failed' && <AlertTriangle size={16} style={{ color: 'var(--red)' }} />}
            {(phase === 'oauth' || phase === 'device') && <Loader2 size={16} className="spin" />}
            <span>{tipByPhase[phase]}</span>
          </div>

          {phase === 'failed' && (
            <div className="cli-msg">{errorText || '认证未完成'}</div>
          )}

          {phase === 'form' && (
            <>
              <div className="cli-hint" style={{ marginBottom: 12 }}>
                <div>{isUserScope
                  ? '这份凭证只属于你的账号，其他用户各填各的'
                  : '这份凭证全平台共用，请填写你有权限的那套密钥'}</div>
                {missingFields.length > 0 && (
                  <div className="small faint">还缺：{missingFields.join('、')}</div>
                )}
              </div>
              {fields.length === 0 && (
                <div className="cli-msg">
                  这条连接声明了静态凭证但没写字段，请让创建人在「编辑」里补齐认证配置（fields 与 headers/query）。
                </div>
              )}
              {fields.map((decl: any) => {
                const key = String(decl?.key || '');
                if (!key) return null;
                const label = decl.label || key;
                return (
                  <div className="field" key={key} style={{ marginBottom: 10 }}>
                    <label>{label}{requiredField(decl) ? ' *' : ''}</label>
                    <input
                      className="input"
                      type={isSecretField(decl) ? 'password' : 'text'}
                      autoComplete="new-password"
                      value={values[key] || ''}
                      placeholder={decl.placeholder || `请输入 ${key}`}
                      onChange={(e) => setValues({ ...values, [key]: e.target.value })}
                    />
                  </div>
                );
              })}
            </>
          )}

          {phase === 'oauth' && (
            <>
              <div className="cli-hint">
                <div>{scanHint || '在新窗口完成登录/扫码，回来后自动继续'}</div>
                {pollNote && <div className="small faint">{pollNote}</div>}
              </div>
              {authorizeUrl && (
                <div className="field" style={{ marginBottom: 10 }}>
                  <label>{autoOpened
                    ? '授权链接（已自动跳转浏览器；如未打开请复制访问）'
                    : '授权链接（点「打开」跳转浏览器，或复制访问）'}</label>
                  <div className="row cli-url-row">
                    <input className="input mono" readOnly value={authorizeUrl} onFocus={(e) => e.target.select()} />
                    <button className="btn" onClick={() => openNow(authorizeUrl)}><ExternalLink size={13} /> 打开</button>
                    <button className="btn" title="复制链接" onClick={() => copyText(authorizeUrl, '授权链接已复制')}><Copy size={13} /></button>
                  </div>
                </div>
              )}
              {deadlineRef.current > 0 && (
                <div className="small faint">授权完成后会自动继续，也可随时点「我已完成，立即检查」</div>
              )}
            </>
          )}

          {phase === 'device' && (
            <>
              <div className="cli-hint">
                <div>
                  验证码：
                  <b className="mono" style={{ fontSize: 20, letterSpacing: 2 }}>{userCode || '（未返回验证码）'}</b>
                  {userCode && (
                    <button className="btn sm" style={{ marginLeft: 8 }} onClick={() => copyText(userCode, '验证码已复制')}>
                      <Copy size={12} /> 复制
                    </button>
                  )}
                </div>
                <div className="small faint">用手机或另一台设备打开下面的地址，输入上面的验证码完成登录/扫码。</div>
                {remain > 0 && <div className="small faint">剩余 {remain} 秒</div>}
                {scanHint && <div className="small faint">{scanHint}</div>}
                {pollNote && <div className="small faint">{pollNote}</div>}
              </div>
              {authLink && (
                <div className="field" style={{ marginBottom: 10 }}>
                  <label>{autoOpened
                    ? '授权页面（已自动跳转浏览器；如未打开请复制访问）'
                    : '授权页面（点「打开」跳转浏览器，或复制访问）'}</label>
                  <div className="row cli-url-row">
                    <input className="input mono" readOnly value={authLink} onFocus={(e) => e.target.select()} />
                    <button className="btn" onClick={() => openNow(authLink)}><ExternalLink size={13} /> 打开</button>
                    <button className="btn" title="复制链接" onClick={() => copyText(authLink, '授权链接已复制')}><Copy size={13} /></button>
                  </div>
                </div>
              )}
              {!authLink && <div className="cli-msg">授权服务器没回授权地址。</div>}
            </>
          )}

          {phase === 'done' && (
            <>
              <div className="cli-hint">
                <div>已认证，token 到期时间：<b style={{ fontSize: 13, letterSpacing: 0 }}>{expiryText}</b></div>
                <div className="small faint">到期前平台会自动续期；续不上时会重新提示你认证。</div>
              </div>
            </>
          )}
        </div>
        <div className="modal-foot cli-foot">
          {phase === 'form' && (
            <>
              <button className="btn primary" disabled={submitting} onClick={submitForm}>
                {submitting && <Loader2 size={13} className="spin" />} 保存凭证
              </button>
              {status?.authorized && (
                <button className="btn danger" onClick={doLogout}><LogOut size={13} /> 断开认证</button>
              )}
              <button className="btn" onClick={onClose}>取消</button>
            </>
          )}
          {phase === 'oauth' && (
            <>
              {authorizeUrl && (
                <button className="btn primary" onClick={() => openNow(authorizeUrl)}>
                  <ExternalLink size={13} /> 打开授权页面
                </button>
              )}
              {authorizeUrl && (
                <button className="btn" onClick={() => copyText(authorizeUrl, '授权链接已复制')}>
                  <Copy size={13} /> 复制链接
                </button>
              )}
              <button className="btn" onClick={() => { void checkOnce(); }}>我已完成，立即检查</button>
              <button className="btn" onClick={onClose}>稍后再说</button>
            </>
          )}
          {phase === 'device' && (
            <>
              {authLink && (
                <button className="btn primary" onClick={() => openNow(authLink)}>
                  <ExternalLink size={13} /> 打开授权页面
                </button>
              )}
              <button className="btn" onClick={() => { void checkOnce(); }}>我已经扫了，立即检查</button>
              <button className="btn" onClick={onClose}>取消</button>
            </>
          )}
          {phase === 'done' && (
            <>
              <button className="btn danger" onClick={doLogout}><LogOut size={13} /> 断开认证</button>
              <button className="btn" onClick={() => { void start(true); }}>
                <RefreshCw size={13} /> 重新认证
              </button>
              <button className="btn primary" onClick={onClose}>关闭</button>
            </>
          )}
          {phase === 'failed' && (
            <>
              <button className="btn primary" onClick={() => { void start(true); }}>
                <RefreshCw size={13} /> 重新发起认证
              </button>
              <button className="btn" onClick={onClose}>关闭</button>
            </>
          )}
          {phase === 'none' && (
            <button className="btn primary" onClick={onClose}>知道了</button>
          )}
          {phase === 'loading' && (
            <button className="btn" onClick={onClose}>关闭</button>
          )}
        </div>
      </div>
    </div>
  );
}
