import { useEffect, useState } from 'react';

/** 跟随 body.light / body.dark 的主题（主窗口由 store 切，独立预览窗口由 App 初始化） */
export function useAppTheme(): 'dark' | 'light' {
  const read = (): 'dark' | 'light' => (
    typeof document !== 'undefined' && document.body.classList.contains('light') ? 'light' : 'dark'
  );
  const [theme, setTheme] = useState<'dark' | 'light'>(read);
  useEffect(() => {
    if (typeof MutationObserver === 'undefined') return undefined;
    const sync = () => setTheme(read());
    const ob = new MutationObserver(sync);
    ob.observe(document.body, { attributes: true, attributeFilter: ['class'] });
    sync();
    return () => ob.disconnect();
  }, []);
  return theme;
}

/** 简易防抖值：首帧立即用初值，之后变化延迟落定（避免流式写盘时每帧重解析） */
export function useDebouncedValue<T>(value: T, delay = 200): T {
  const [v, setV] = useState<T>(value);
  useEffect(() => {
    if (Object.is(v, value)) return undefined;
    const t = window.setTimeout(() => setV(value), delay);
    return () => window.clearTimeout(t);
  }, [value, delay, v]);
  return v;
}

export function formatBytes(n?: number): string {
  if (!n || n <= 0) return '';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  return `${(n / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

export function basenameOf(p: string): string {
  return String(p || '').replace(/\\/g, '/').split('/').filter(Boolean).pop() || '';
}
