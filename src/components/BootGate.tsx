import React, { useEffect, useRef, useState } from 'react';
import { AlertTriangle, Cloud, Loader2, RotateCw, Terminal } from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import BrandMark from './BrandMark';

/** 本地运行时引导进度：窗口先出来，这里替代过去的黑屏等待 */
const STEPS: { key: string; name: string }[] = [
  { key: 'probe', name: '检查本地 harness 服务' },
  { key: 'bootstrap', name: '释放内置 Python / Node 环境' },
  { key: 'serve', name: '启动本地 harness 服务' },
  { key: 'ready', name: '运行时就绪' },
];

/** 超过这个时长还停在 bootstrap，就按「首次安装正在装依赖」明示，而不是干等 */
const SLOW_MS = 25000;
/** 再往后不无限期挡路：给出手动入口，让用户至少能进界面切云端模式 */
const GIVE_UP_MS = 180000;

export default function BootGate() {
  const { runtime, retryRuntime, setMode, notify } = useAppStore();
  const [elapsed, setElapsed] = useState(0);
  const [entered, setEntered] = useState(false);
  const startedAt = useRef(Date.now());

  useEffect(() => {
    const t = setInterval(() => setElapsed(Date.now() - startedAt.current), 500);
    return () => clearInterval(t);
  }, []);

  if (runtime.state === 'ready' || entered) return null;
  const failed = runtime.state === 'failed' || elapsed > GIVE_UP_MS;
  const slow = !failed && elapsed > SLOW_MS;
  const activeIdx = Math.max(0, STEPS.findIndex((s) => s.key === runtime.step));

  return (
    <div className="boot-gate">
      <div className="boot-card">
        <div className="boot-mark"><BrandMark size={40} /></div>
        <h2>DRAGON-AI Desktop</h2>
        <p className="boot-sub">{failed ? '本地运行时未能启动' : '正在准备本地运行时'}</p>

        <ol className="boot-steps">
          {STEPS.map((s, i) => (
            <li key={s.key}
              className={i < activeIdx || s.key === 'ready' && runtime.state === 'ready' ? 'done'
                : i === activeIdx ? 'active' : ''}>
              {i < activeIdx
                ? <span className="boot-dot ok" />
                : i === activeIdx
                  ? (failed ? <span className="boot-dot err" /> : <Loader2 size={13} className="spin" />)
                  : <span className="boot-dot" />}
              {s.name}
            </li>
          ))}
        </ol>

        <div className="boot-detail">
          <Terminal size={12} /> {runtime.label || '准备中…'}
        </div>
        {runtime.detail && <div className="boot-raw mono">{runtime.detail}</div>}
        {slow && !failed && (
          <div className="boot-hint">
            首次安装需要把随包 Python / Node 与离线依赖展开到用户目录，通常 1–3 分钟；
            这台机器上只有这一次，之后启动是秒开的。
          </div>
        )}

        {failed && (
          <div className="boot-actions">
            <button className="btn primary sm" onClick={() => { retryRuntime(); setElapsed(0); }}>
              <RotateCw size={13} /> 重试
            </button>
            <button className="btn sm" onClick={async () => {
              await setMode('cloud');
              notify('已切到云端模式：会话与模型直接走云端 AI 中台，不依赖本地 harness');
              setEntered(true);
            }}>
              <Cloud size={13} /> 用云端模式进入
            </button>
            <button className="btn ghost sm" onClick={() => setEntered(true)}>先进界面看看</button>
          </div>
        )}
        {failed && (
          <div className="boot-fail-tip">
            <AlertTriangle size={12} /> 若反复失败，请确认安装目录
            <code className="mono"> resources/runtime/main.py </code>
            与 <code className="mono">resources/bundled-runtime</code> 是否完整。
          </div>
        )}
      </div>
    </div>
  );
}
