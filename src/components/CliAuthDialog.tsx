import React, { useCallback, useEffect, useRef, useState } from 'react';
import { X, ExternalLink, RefreshCw, LogOut, Copy, CheckCircle2, AlertTriangle, Loader2, KeyRound } from 'lucide-react';
import { api } from '../api/client';
import { openExternal, useAppStore } from '../store/useAppStore';

/**
 * CLI-HOST 连接器现场认证弹窗。
 *
 * 桌面端不做本机沙箱执行：认证全程代理到云端 harness 的 mcp-auth 端点
 * （POST /connectors/{id}/cli-connect|cli-poll|cli-logout），云端负责跑
 * loginCommand、抓授权链接、轮询 statusCommand、收 token。
 *
 * 前端职责：
 * 1. 打开先查 cli-states：已认证直接展示成功态，不盲目 connect
 *    （云端 connect 对已认证连接会撤旧凭证、起一轮新登录）；
 * 2. 未认证才 connect；拿到 authUrl 后 auto-open 浏览器一次；
 * 3. 每 3s poll，展示 stage/logTail/userCode/scanHint；
 * 4. status==='authorized' 定稿成功并**停止轮询**；failed 展示错误 + 重试(force)；
 *    poll 回 'none' 表示云端登录上下文已清理（成功/失败都会清），追一次
 *    cli-states 定稿，不能把成功态倒回「等待授权」；
 * 5. 关闭只停轮询，不 notify 云端（会话在云端有 TTL 自然过期）。
 */
type Stage = 'checking' | 'idle' | 'connecting' | 'installing' | 'waiting'
  | 'authorized' | 'failed' | 'logout';

interface Props {
  connector: any;
  onClose: () => void;
  /** 认证定稿成功时通知列表页刷新状态徽章 */
  onAuthorized?: () => void;
}

const pollInterval = 3000;

export default function CliAuthDialog({ connector, onClose, onAuthorized }: Props) {
  const { notify } = useAppStore();
  const [stage, setStage] = useState<Stage>('checking');
  const [message, setMessage] = useState('');
  const [authUrl, setAuthUrl] = useState('');
  const [userCode, setUserCode] = useState('');
  const [scanHint, setScanHint] = useState('');
  const [logTail, setLogTail] = useState('');
  const [expiresIn, setExpiresIn] = useState<number | null>(null);
  const [expiresAt, setExpiresAt] = useState<string>('');
  const [copied, setCopied] = useState(false);
  // 浏览器是否真的自动跳转过：链接标签文案据此说，不谎报「已自动跳转」
  const [autoOpened, setAutoOpened] = useState(false);
  const openedRef = useRef(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const closedRef = useRef(false);
  // 轮询续期判断必须读最新 stage：闭包里的旧值会让成功/失败后继续轮询，
  // 下一拍 poll 回 'none' 又把界面倒回「等待授权」（授权后效果奇怪的根因）
  const stageRef = useRef<Stage>('checking');

  const go = useCallback((s: Stage) => { stageRef.current = s; setStage(s); }, []);

  const clearTimer = () => {
    if (timerRef.current) { clearTimeout(timerRef.current); timerRef.current = null; }
  };

  const settleAuthorized = useCallback((exp?: string | null, announce = true) => {
    go('authorized');
    clearTimer();
    if (exp) setExpiresAt(String(exp));
    if (announce) {
      notify(`「${connector.name}」认证成功，连接器已可用`);
      onAuthorized?.();
    }
  }, [connector.name, go, notify, onAuthorized]);

  /** poll 回 none：登录上下文已被云端清理，追一次平台登记定稿 */
  const resolveNone = useCallback(async () => {
    clearTimer();
    try {
      const map = await api.cliStates();
      const st = map[String(connector.cloudId)];
      if (closedRef.current) return;
      if (st?.authorized) settleAuthorized(st.expiresAt);
      else {
        go('failed');
        setMessage('登录会话已结束，但未检测到授权完成。请重新发起认证。');
      }
    } catch (e: any) {
      if (closedRef.current) return;
      go('failed');
      setMessage(String(e?.message || e));
    }
  }, [connector.cloudId, go, settleAuthorized]);

  const applyPoll = useCallback((data: any) => {
    if (!data || closedRef.current) return;
    const status = String(data.status || data.stage || '').toLowerCase();
    if (data.authUrl) {
      setAuthUrl(String(data.authUrl));
      // CLI 流程的授权链接多数是 poll 才打出来的（connect 回执只有 stage），
      // 首次收到也要自动跳浏览器，复用 openedRef 防重复开窗
      if (!openedRef.current) {
        openedRef.current = true;
        void openExternal(String(data.authUrl)).then((ok) => {
          if (closedRef.current) return;
          if (ok) setAutoOpened(true);
          else setMessage('浏览器未能自动打开，请复制链接手动访问');
        });
      }
    }
    if (data.userCode) setUserCode(String(data.userCode));
    if (data.scanHint) setScanHint(String(data.scanHint));
    if (data.logTail) setLogTail(String(data.logTail));
    if (typeof data.expiresIn === 'number') setExpiresIn(data.expiresIn);
    if (data.authorized === true || status === 'authorized') {
      settleAuthorized(data.expiresAt);
      return;
    }
    if (status === 'failed') {
      go('failed');
      setMessage(data.message || data.error || '认证失败');
      clearTimer();
      return;
    }
    if (status === 'none') { void resolveNone(); return; }
    // pending / starting / installing / waiting 都继续轮询
    if (status === 'installing') go('installing');
    else go('waiting');
  }, [go, resolveNone, settleAuthorized]);

  const schedulePoll = useCallback(() => {
    clearTimer();
    timerRef.current = setTimeout(async () => {
      if (closedRef.current) return;
      try {
        const data = await api.cliPoll(connector.id, {});
        applyPoll(data);
      } catch (e: any) {
        setMessage(String(e?.message || e));
      }
      // 用 ref 读最新 stage：终态后不再续期
      const s = stageRef.current;
      if (!closedRef.current && s !== 'authorized' && s !== 'failed' && s !== 'checking') {
        schedulePoll();
      }
    }, pollInterval);
  }, [applyPoll, connector.id]);

  const runConnect = useCallback(async (force: boolean) => {
    go('connecting');
    setMessage('');
    setAuthUrl('');
    setUserCode('');
    setScanHint('');
    setLogTail('');
    openedRef.current = false;
    try {
      const data = await api.cliConnect(connector.id, { force });
      if (!data || closedRef.current) return;
      if (data.authUrl) setAuthUrl(String(data.authUrl));
      if (data.userCode) setUserCode(String(data.userCode));
      if (data.scanHint) setScanHint(String(data.scanHint));
      if (data.logTail) setLogTail(String(data.logTail));
      if (typeof data.expiresIn === 'number') setExpiresIn(data.expiresIn);
      const stageFromServer = String(data.stage || '').toLowerCase();
      if (data.authorized === true) { settleAuthorized(data.expiresAt); return; }
      if (stageFromServer === 'installing') go('installing');
      else go('waiting');
      // 拿到 authUrl 就自动跳浏览器：只跳一次，避免每 poll 打开新窗口
      if (data.authUrl && !openedRef.current) {
        openedRef.current = true;
        const ok = await openExternal(String(data.authUrl));
        if (ok) setAutoOpened(true);
        else setMessage('浏览器未能自动打开，请复制链接手动访问');
      }
      schedulePoll();
    } catch (e: any) {
      go('failed');
      setMessage(String(e?.message || e));
    }
  }, [connector.id, go, schedulePoll, settleAuthorized]);

  useEffect(() => {
    closedRef.current = false;
    // 先查平台登记：已认证就直接成功态，避免把旧凭证撤掉重扫一次码
    void (async () => {
      try {
        const map = await api.cliStates();
        const st = map[String(connector.cloudId)];
        if (closedRef.current) return;
        if (st?.authorized && !st.expired) {
          settleAuthorized(st.expiresAt, false);
          return;
        }
      } catch { /* 查不到状态不挡路，照常发起认证 */ }
      if (!closedRef.current) void runConnect(false);
    })();
    return () => {
      closedRef.current = true;
      clearTimer();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [connector.id]);

  const doLogout = async () => {
    go('logout');
    try {
      await api.cliLogout(connector.id, {});
      notify('已断开认证');
      onAuthorized?.();
      onClose();
    } catch (e: any) {
      notify(`断开失败：${e?.message || e}`);
      go('failed');
      setMessage(String(e?.message || e));
    }
  };

  const copyUrl = async () => {
    if (!authUrl) return;
    try {
      await navigator.clipboard.writeText(authUrl);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch { /* 忽略 */ }
  };

  const openNow = async () => {
    if (!authUrl) return;
    const ok = await openExternal(authUrl);
    if (!ok) notify('未能打开浏览器');
  };

  const tipByStage: Record<Stage, string> = {
    checking: '正在检查认证状态……',
    idle: '准备发起认证……',
    connecting: '正在云端沙箱内执行登录命令……',
    installing: '云端正在安装 CLI（首次约 30~60s）……',
    waiting: '请在浏览器中完成授权，此处会自动检测……',
    authorized: '已完成认证，连接器可用。',
    failed: '认证未完成，可查看下方日志或重新发起。',
    logout: '正在断开……',
  };

  const busy = stage === 'checking' || stage === 'connecting' || stage === 'installing'
    || stage === 'waiting' || stage === 'logout';

  return (
    <div className="modal-mask" onClick={onClose}>
      <div className="modal cli-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <span><KeyRound size={14} /> CLI 认证 · {connector.name}</span>
          <button className="icon-btn" onClick={onClose}><X size={15} /></button>
        </div>
        <div className="modal-body">
          <div className="cli-status">
            {busy && <Loader2 size={16} className="spin" />}
            {stage === 'authorized' && <CheckCircle2 size={16} style={{ color: 'var(--green)' }} />}
            {stage === 'failed' && <AlertTriangle size={16} style={{ color: 'var(--red)' }} />}
            <span>{tipByStage[stage]}</span>
          </div>
          {stage === 'authorized' && expiresAt && (
            <div className="small faint" style={{ margin: '-4px 0 10px' }}>凭证有效期至 {expiresAt}</div>
          )}
          {message && <div className="cli-msg">{message}</div>}

          {authUrl && stage !== 'authorized' && (
            <div className="field">
              <label>{autoOpened
                ? '授权链接（已自动跳转浏览器；如未打开请复制访问）'
                : '授权链接（点「打开」跳转浏览器，或复制访问）'}</label>
              <div className="row cli-url-row">
                <input className="input mono" readOnly value={authUrl} onFocus={(e) => e.target.select()} />
                <button className="btn" onClick={openNow}><ExternalLink size={13} /> 打开</button>
                <button className="btn" onClick={copyUrl}>{copied ? <CheckCircle2 size={13} /> : <Copy size={13} />}</button>
              </div>
            </div>
          )}

          {(userCode || scanHint) && stage !== 'authorized' && (
            <div className="cli-hint">
              {userCode && <div>用户码：<b className="mono">{userCode}</b></div>}
              {scanHint && <div className="small faint">{scanHint}</div>}
              {typeof expiresIn === 'number' && expiresIn > 0 && (
                <div className="small faint">剩余约 {Math.ceil(expiresIn / 60)} 分钟</div>
              )}
            </div>
          )}

          {logTail && stage !== 'authorized' && (
            <details className="cli-log" open={stage === 'failed'}>
              <summary>命令输出</summary>
              <pre className="mono">{logTail}</pre>
            </details>
          )}
        </div>
        <div className="modal-foot cli-foot">
          <button className="btn" onClick={onClose}>关闭</button>
          {stage === 'authorized' && (
            <>
              <button className="btn" onClick={() => runConnect(true)}>
                <RefreshCw size={13} /> 重新认证
              </button>
              <button className="btn danger" onClick={doLogout}><LogOut size={13} /> 断开认证</button>
            </>
          )}
          {(stage === 'failed' || stage === 'waiting') && (
            <button className="btn" onClick={() => runConnect(true)}>
              <RefreshCw size={13} /> 换账号重登
            </button>
          )}
        </div>
      </div>
    </div>
  );
}