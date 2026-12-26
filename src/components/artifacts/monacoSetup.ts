import * as monaco from 'monaco-editor';
import EditorWorker from 'monaco-editor/esm/vs/editor/editor.worker?worker';
import JsonWorker from 'monaco-editor/esm/vs/language/json/json.worker?worker';
import CssWorker from 'monaco-editor/esm/vs/language/css/css.worker?worker';
import HtmlWorker from 'monaco-editor/esm/vs/language/html/html.worker?worker';
import TsWorker from 'monaco-editor/esm/vs/language/typescript/ts.worker?worker';

/**
 * Monaco 在 Vite/Electron 里的 worker 装配。
 * 默认不指定 MonacoEnvironment 时 worker 会加载失败，语言服务（JSON 校验、
 * TS/JS、CSS、HTML）全部退化成纯文本；这里按 label 分派到对应 worker chunk。
 */
const scope = self as any;
if (!scope.MonacoEnvironment) {
  scope.MonacoEnvironment = {
    getWorker(_moduleId: string, label: string) {
      switch (label) {
        case 'json': return new JsonWorker();
        case 'css': case 'scss': case 'less': return new CssWorker();
        case 'html': case 'handlebars': case 'razor': return new HtmlWorker();
        case 'typescript': case 'javascript': return new TsWorker();
        default: return new EditorWorker();
      }
    },
  };
}

let themesReady = false;

/** 注册与全局主题变量对齐的两套 Monaco 主题（深色 #181817 / 浅色 #ffffff） */
export function ensureMonacoThemes(): void {
  if (themesReady) return;
  themesReady = true;
  monaco.editor.defineTheme('dragon-dark', {
    base: 'vs-dark',
    inherit: true,
    rules: [
      { token: 'comment', foreground: '7c8596', fontStyle: 'italic' },
      { token: 'keyword', foreground: 'ff9f6b' },
      { token: 'string', foreground: '9ece6a' },
      { token: 'number', foreground: '7aa2f7' },
      { token: 'type', foreground: '7dcfff' },
      { token: 'delimiter', foreground: 'a9b1d6' },
    ],
    colors: {
      'editor.background': '#181817',
      'editor.foreground': '#e4e2de',
      'editorLineNumber.foreground': '#5c5b58',
      'editorLineNumber.activeForeground': '#b9b7b3',
      'editor.selectionBackground': '#3a3a3888',
      'editor.inactiveSelectionBackground': '#2e2e2c66',
      'editor.lineHighlightBackground': '#ffffff08',
      'editorIndentGuide.background1': '#ffffff14',
      'editorGutter.background': '#181817',
      'scrollbarSlider.background': '#ffffff1f',
      'scrollbarSlider.hoverBackground': '#ffffff33',
      'scrollbarSlider.activeBackground': '#ffffff44',
      'minimap.background': '#181817',
      'editorOverviewRuler.border': '#00000000',
      'editorWidget.background': '#1f1f1f',
      'editorWidget.border': '#ffffff1f',
      'editorSuggestWidget.background': '#1f1f1f',
      'menu.background': '#1f1f1f',
      'menu.foreground': '#e4e2de',
    },
  });
  monaco.editor.defineTheme('dragon-light', {
    base: 'vs',
    inherit: true,
    rules: [
      { token: 'comment', foreground: '8a8f98', fontStyle: 'italic' },
    ],
    colors: {
      'editor.background': '#ffffff',
      'editor.foreground': '#1c1b1a',
      'editorLineNumber.foreground': '#b0aeaa',
      'editorLineNumber.activeForeground': '#5f5d5a',
      'editor.selectionBackground': '#9dc4ff66',
      'editor.inactiveSelectionBackground': '#dbe7ff88',
      'editor.lineHighlightBackground': '#00000006',
      'editorIndentGuide.background1': '#00000014',
      'editorGutter.background': '#ffffff',
      'minimap.background': '#ffffff',
      'editorOverviewRuler.border': '#00000000',
    },
  });
}

export { monaco };
