import { useEffect, useRef, useState } from 'react';
import { workspaceWatchUrl } from '../../api/client';

/**
 * 交付物文件监视（SSE /workspace/watch，对齐 WorkBuddy 主进程 FileWatchService）。
 *
 * 文件一边被智能体写入，sidecar 一边推 changed（reason=created/modified/unavailable）。
 * 预览器只需盯着 nonce 变化重新读取内容；size/mtimeMs 用来拼 raw URL 的版本参数。
 * 首次连接会收到一帧 watch 快照（含当前 size/mtimeMs/exists）。
 */
export interface ArtifactWatchState {
  /** 每次 changed 自增；预览刷新以此为依赖 */
  nonce: number;
  size?: number;
  mtimeMs?: number;
  exists: boolean;
  reason?: string;
  /** 最近一次收到 changed 的时间戳（ms），用来做短暂「已刷新」提示 */
  changedAt: number;
}

export function useArtifactWatch(path: string, enabled: boolean): ArtifactWatchState {
  const [state, setState] = useState<ArtifactWatchState>({
    nonce: 0, exists: true, changedAt: 0,
  });
  const pathRef = useRef(path);
  pathRef.current = path;

  useEffect(() => {
    if (!enabled || !path) return undefined;
    let dead = false;
    setState({ nonce: 0, exists: true, changedAt: 0 });
    const es = new EventSource(workspaceWatchUrl(path));
    es.onmessage = (ev) => {
      if (dead) return;
      try {
        const f = JSON.parse(ev.data);
        if (!f || typeof f !== 'object') return;
        if (f.type === 'watch') {
          setState((s) => ({
            ...s,
            size: typeof f.size === 'number' ? f.size : undefined,
            mtimeMs: typeof f.mtimeMs === 'number' ? f.mtimeMs : undefined,
            exists: f.exists !== false,
          }));
        } else if (f.type === 'changed') {
          const gone = f.exists === false || f.reason === 'unavailable';
          setState((s) => ({
            nonce: s.nonce + 1,
            size: typeof f.size === 'number' ? f.size : undefined,
            mtimeMs: typeof f.mtimeMs === 'number' ? f.mtimeMs : undefined,
            exists: !gone,
            reason: f.reason,
            changedAt: Date.now(),
          }));
        }
      } catch {
        // 忽略无法解析的帧
      }
    };
    // EventSource 断线会自动重连；sidecar 重启后自动恢复监视
    es.onerror = () => { /* no-op */ };
    return () => {
      dead = true;
      es.close();
    };
  }, [path, enabled]);

  return state;
}
