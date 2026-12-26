export {};

declare global {
  interface Window {
    dragonDesktop?: {
      isDesktop: boolean;
      runtimeInfo: () => Promise<{ port: number; baseUrl: string; userData: string;
        state?: 'booting' | 'ready' | 'failed'; workspace?: string;
        python?: string; node?: string }>;
      runtimeStage: () => Promise<RuntimeStage>;
      runtimeRetry: () => Promise<{ state: string }>;
      onRuntimeStage: (fn: (payload: RuntimeStage) => void) => () => void;
      minimize: () => Promise<void>;
      maximize: () => Promise<void>;
      close: () => Promise<void>;
      quit: () => Promise<void>;
      hide: () => Promise<void>;
      getCloseBehavior: () => Promise<'ask' | 'background' | 'quit'>;
      setCloseBehavior: (v: 'ask' | 'background' | 'quit') => Promise<'ask' | 'background' | 'quit'>;
      onCloseAsk: (fn: (payload: null) => void) => () => void;
      openExternal: (url: string) => Promise<void>;
      /** 本机交付文件：openPath 用默认程序打开，revealPath 在资源管理器定位 */
      openPath: (p: string) => Promise<{ ok: boolean; message?: string }>;
      revealPath: (p: string) => Promise<{ ok: boolean; message?: string }>;
      openFiles: () => Promise<string[]>;
      /** 在独立窗口打开本地交付文件（?artifactStandalone=1） */
      openStandaloneArtifact: (payload: { path: string; name?: string }) =>
        Promise<{ ok: boolean; message?: string }>;
      /** 另存为：系统保存对话框 + 复制工作区文件 */
      saveCopy: (p: string, defaultName?: string) =>
        Promise<{ ok: boolean; path?: string; message?: string; canceled?: boolean }>;
      /** 关闭当前窗口（独立预览窗口用，不影响主窗口） */
      closeSelf: () => Promise<void>;
    };
  }

  interface RuntimeStage {
    state: 'booting' | 'ready' | 'failed';
    step: string;
    label: string;
    detail?: string;
    ts?: number;
  }
}
