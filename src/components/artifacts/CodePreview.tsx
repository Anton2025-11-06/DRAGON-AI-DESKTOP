import React, { useEffect, useRef } from 'react';
import { ensureMonacoThemes, monaco } from './monacoSetup';

/**
 * 只读 Monaco 代码预览（对齐 WorkBuddy CodePreview）：
 * - 支持 py/js/ts/json/yaml/... 语法高亮（语言 id 由 monacoLanguage 给出）；
 * - 内容流式更新时按公共前后缀做最小范围 model.applyEdits，不重置滚动位置，
 *   文件一边写一边刷新也不闪、不跳顶；
 * - 滚动条 / minimap / 右键复制 / 查找（Ctrl+F）均为 Monaco 原生能力。
 */
export default function CodePreview({ value, language, theme, path }: {
  value: string;
  language: string;
  theme: 'dark' | 'light';
  path?: string;
}) {
  const hostRef = useRef<HTMLDivElement>(null);
  const editorRef = useRef<monaco.editor.IStandaloneCodeEditor | null>(null);
  const langRef = useRef(language);
  const themeRef = useRef(theme);
  const valueRef = useRef(value);

  useEffect(() => {
    ensureMonacoThemes();
    const host = hostRef.current;
    if (!host) return undefined;
    const editor = monaco.editor.create(host, {
      value,
      language,
      theme: theme === 'light' ? 'dragon-light' : 'dragon-dark',
      readOnly: true,
      domReadOnly: true,
      automaticLayout: true,
      minimap: { enabled: true, renderCharacters: false, maxColumn: 90, scale: 1 },
      scrollBeyondLastLine: false,
      fontSize: 13,
      lineHeight: 21,
      letterSpacing: 0.2,
      fontFamily: "'Cascadia Code', 'JetBrains Mono', Consolas, monospace",
      renderLineHighlight: 'none',
      padding: { top: 10, bottom: 16 },
      smoothScrolling: true,
      cursorBlinking: 'smooth',
      cursorStyle: 'line-thin',
      wordWrap: 'off',
      tabSize: 2,
      scrollbar: { verticalScrollbarSize: 8, horizontalScrollbarSize: 8, useShadows: false },
      overviewRulerLanes: 0,
      hideCursorInOverviewRuler: true,
      overviewRulerBorder: false,
      fixedOverflowWidgets: true,
      contextmenu: true,
      links: false,
      unicodeHighlight: {
        ambiguousCharacters: false,
        invisibleCharacters: false,
        nonBasicASCII: false,
      },
      // 别在只读预览里自动弹补全/参数提示
      quickSuggestions: false,
      suggestOnTriggerCharacters: false,
      parameterHints: { enabled: false },
      codeLens: false,
      foldingHighlight: false,
      stickyScroll: { enabled: false },
    });
    editorRef.current = editor;
    langRef.current = language;
    themeRef.current = theme;
    valueRef.current = value;
    return () => {
      editorRef.current = null;
      try { editor.dispose(); } catch { /* 已销毁 */ }
    };
    // 创建只做一次：value/language/theme 后续变更走增量更新
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 内容更新：最小 diff 编辑，保留滚动和选区（流式预览不跳顶）
  useEffect(() => {
    const editor = editorRef.current;
    if (!editor) return;
    if (value === valueRef.current) return;
    valueRef.current = value;
    const model = editor.getModel();
    if (!model) return;
    const prev = model.getValue();
    if (prev === value) return;
    const scrollTop = editor.getScrollTop();
    const scrollLeft = editor.getScrollLeft();
    let start = 0;
    const minLen = Math.min(prev.length, value.length);
    while (start < minLen && prev.charCodeAt(start) === value.charCodeAt(start)) start++;
    let endPrev = prev.length;
    let endNext = value.length;
    while (endPrev > start && endNext > start
      && prev.charCodeAt(endPrev - 1) === value.charCodeAt(endNext - 1)) {
      endPrev--; endNext--;
    }
    const posStart = model.getPositionAt(start);
    const posEnd = model.getPositionAt(endPrev);
    // 只读编辑器上 editor.executeEdits 会被 Monaco 直接拒绝（readOnly 时 return false，
    // 界面永远停在旧内容）；改在文本模型层应用最小 diff 编辑，视图随内容事件刷新
    model.applyEdits([{
      range: new monaco.Range(
        posStart.lineNumber, posStart.column, posEnd.lineNumber, posEnd.column,
      ),
      text: value.slice(start, endNext),
      forceMoveMarkers: false,
    }]);
    editor.setScrollTop(scrollTop);
    editor.setScrollLeft(scrollLeft);
  }, [value]);

  useEffect(() => {
    if (langRef.current === language) return;
    langRef.current = language;
    const model = editorRef.current?.getModel();
    if (model) monaco.editor.setModelLanguage(model, language);
  }, [language]);

  useEffect(() => {
    if (themeRef.current === theme) return;
    themeRef.current = theme;
    monaco.editor.setTheme(theme === 'light' ? 'dragon-light' : 'dragon-dark');
  }, [theme]);

  return <div className="code-preview-host" ref={hostRef} data-path={path || undefined} />;
}
