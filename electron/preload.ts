import { contextBridge, ipcRenderer } from 'electron';

type Listener = (payload: any) => void;

const listeners = new Set<Listener>();
ipcRenderer.on('runtime:stage', (_e, payload) => {
  for (const fn of listeners) {
    try {
      fn(payload);
    } catch {
      // 单个回调异常不能把广播链断掉
    }
  }
});

const closeAskListeners = new Set<Listener>();
ipcRenderer.on('window:close-ask', () => {
  for (const fn of closeAskListeners) {
    try {
      fn(null);
    } catch {
      // 同上
    }
  }
});

contextBridge.exposeInMainWorld('dragonDesktop', {
  isDesktop: true,
  runtimeInfo: () => ipcRenderer.invoke('runtime:info'),
  runtimeStage: () => ipcRenderer.invoke('runtime:stage'),
  runtimeRetry: () => ipcRenderer.invoke('runtime:retry'),
  onRuntimeStage: (fn: Listener) => {
    listeners.add(fn);
    return () => listeners.delete(fn);
  },
  minimize: () => ipcRenderer.invoke('window:minimize'),
  maximize: () => ipcRenderer.invoke('window:maximize'),
  close: () => ipcRenderer.invoke('window:close'),
  quit: () => ipcRenderer.invoke('window:quit'),
  hide: () => ipcRenderer.invoke('window:hide'),
  getCloseBehavior: () => ipcRenderer.invoke('window:getCloseBehavior'),
  setCloseBehavior: (v: string) => ipcRenderer.invoke('window:setCloseBehavior', v),
  onCloseAsk: (fn: Listener) => {
    closeAskListeners.add(fn);
    return () => closeAskListeners.delete(fn);
  },
  openExternal: (url: string) => ipcRenderer.invoke('shell:openExternal', url),
  openPath: (p: string) => ipcRenderer.invoke('shell:openPath', p),
  revealPath: (p: string) => ipcRenderer.invoke('shell:revealPath', p),
  openFiles: () => ipcRenderer.invoke('dialog:openFiles'),
  openStandaloneArtifact: (payload: { path: string; name?: string }) =>
    ipcRenderer.invoke('artifact:openStandalone', payload),
  saveCopy: (p: string, defaultName?: string) =>
    ipcRenderer.invoke('shell:saveCopy', { path: p, defaultName }),
  closeSelf: () => ipcRenderer.invoke('window:closeSelf'),
});
