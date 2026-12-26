import React, { useEffect } from 'react';
import { Shield, Radio, AlertTriangle, Download } from 'lucide-react';
import { useAppStore, cleanSessionTitle, type ViewKey } from './store/useAppStore';
import TitleBar from './components/TitleBar';
import BootGate from './components/BootGate';
import CloseDialog from './components/CloseDialog';
import ConfirmDialog from './components/ConfirmDialog';
import Sidebar from './components/Sidebar';
import ChatView from './views/ChatView';
import AgentsView from './views/AgentsView';
import SkillsView from './views/SkillsView';
import KnowledgeView from './views/KnowledgeView';
import ModelsView from './views/ModelsView';
import ConnectorsView from './views/ConnectorsView';
import WorkspaceView from './views/WorkspaceView';
import TasksView from './views/TasksView';
import SettingsView from './views/SettingsView';
import StandaloneArtifact from './components/StandaloneArtifact';

const TITLES: Record<ViewKey, string> = {
  chat: '深度探索', agents: '智能体编排', skills: '技能仓库',
  knowledge: '云端知识库', connectors: '连接器 / MCP', models: '模型配置',
  workspace: '本地工作区', tasks: '定时任务', settings: '设置与账号',
};
const SUBTITLES: Record<ViewKey, string> = {
  chat: '与本地 / 云端智能体连续对话', agents: '单智能体 · 团队 · 目标 · SOP',
  skills: '本地与云端技能双向同步', knowledge: '统一使用云端知识库',
  connectors: 'MCP 与平台连接器', models: '自定义模型与密钥',
  workspace: 'agentscope LocalWorkspace', tasks: '桌面端独有的定时任务',
  settings: '统一账号、模式与权限',
};

/** 视图级兜底：数据形状意外时只让这一块降级成错误卡，不能整窗白屏（React 卸载是不回报的） */
class ViewGuard extends React.Component<{ watch: string; children: React.ReactNode },
  { err: string | null }> {
  // useDefineForClassFields:true 下不能直写 state 字段（TS2612 会和基类属性冲突），走构造器
  constructor(props: { watch: string; children: React.ReactNode }) {
    super(props);
    this.state = { err: null };
  }

  static getDerivedStateFromError(e: any) {
    return { err: e?.message || String(e) };
  }

  componentDidUpdate(prev: { watch: string }) {
    if (prev.watch !== this.props.watch && this.state.err) this.setState({ err: null });
  }

  render() {
    if (!this.state.err) return this.props.children;
    return (
      <div className="page">
        <div className="error-card">
          <div className="error-head"><AlertTriangle size={14} /> 这个页面没渲染出来</div>
          <div className="error-text">{this.state.err}</div>
          <div className="small faint mt8">你的会话与数据没有受影响，换个页面或重新载入即可恢复。</div>
          <div className="error-actions">
            <button className="btn sm" onClick={() => this.setState({ err: null })}>再试一次</button>
            <button className="btn sm" onClick={() => window.location.reload()}>重新载入界面</button>
          </div>
        </div>
      </div>
    );
  }
}

function MainApp() {
  const { watchRuntime, view, mode, permissionMode, toast, pollApprovals,
    sessions, activeSessionId, setCloseDialogOpen, setView, exportSession } = useAppStore();
  useEffect(() => {
    // 不在这里直接 init()：本地 harness 可能还在引导，此时所有请求都会 502
    watchRuntime();
    const timer = setInterval(() => {
      if (useAppStore.getState().runtime.state === 'ready') pollApprovals();
    }, 2500);
    // 主进程拦截到关闭（策略为 ask）时推这里，弹关闭询问框
    const offCloseAsk = window.dragonDesktop?.onCloseAsk?.(() => setCloseDialogOpen(true));
    return () => {
      clearInterval(timer);
      offCloseAsk?.();
    };
  }, []);

  const View = {
    chat: ChatView, agents: AgentsView, skills: SkillsView, knowledge: KnowledgeView,
    models: ModelsView, connectors: ConnectorsView, workspace: WorkspaceView,
    tasks: TasksView, settings: SettingsView,
  }[view];

  return (
    <div className="app-shell">
      <TitleBar />
      <div className="workspace-body">
        <Sidebar />
        <div className="main-area">
          <div className="topbar">
            <div className="topbar-heading">
              {/* 对话页顶栏改挂会话标题：切会话时这里要有反馈，而不是常驻一句说明文案 */}
              <h2>{view === 'chat'
                ? cleanSessionTitle(sessions.find((s) => s.id === activeSessionId)?.title) || '深度探索'
                : TITLES[view]}</h2>
              <span className="small faint">{view === 'chat'
                ? (mode === 'local' ? '本地智能体 · 本机工作区' : '云端智能体 · AI 中台')
                : SUBTITLES[view]}</span>
            </div>
            {/* 对话页顶栏右侧：导出会话；管理页：模式/权限胶囊可点击跳设置 */}
            {view === 'chat' ? (
              <div className="topbar-actions">
                <button className="pill clickable" title="导出当前会话为 Markdown"
                  onClick={exportSession}>
                  <Download size={12} /> 导出
                </button>
              </div>
            ) : (
              <div className="topbar-actions">
                <button className={`pill clickable ${mode === 'local' ? 'accent' : ''}`}
                  title="到设置页切换运行模式"
                  onClick={() => setView('settings')}>
                  <Radio size={12} /> {mode === 'local' ? '本地运行' : '云端运行'}
                </button>
                <button className="pill clickable" title="到设置页调整工具权限"
                  onClick={() => setView('settings')}>
                  <Shield size={12} /> {permissionMode === 'ask' ? '每次询问' : '全部放开'}
                </button>
              </div>
            )}
          </div>
          <ViewGuard watch={`${view}:${activeSessionId ?? 0}:${mode}`}>
            <View />
          </ViewGuard>
        </div>
      </div>
      {toast && (
        <div className="toast" role="status">
          <span>{toast.text}</span>
          {toast.actionLabel && toast.onAction && (
            <button className="toast-action" onClick={() => {
              const fn = toast.onAction;
              useAppStore.setState({ toast: null });
              fn?.();
            }}>{toast.actionLabel}</button>
          )}
        </div>
      )}
      <CloseDialog />
      <ConfirmDialog />
      <BootGate />
    </div>
  );
}

/**
 * 入口分流：主窗口走完整应用；独立预览窗口（Electron openStandaloneArtifact 打开）
 * 带 ?artifactStandalone=1&path=&name=，只渲染 StandaloneArtifact，不启动主应用 store。
 */
export default function App() {
  const params = new URLSearchParams(window.location.search);
  if (params.get('artifactStandalone') === '1') {
    return <StandaloneArtifact path={params.get('path') || ''} name={params.get('name') || ''} />;
  }
  return <MainApp />;
}
