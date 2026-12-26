import React, { useEffect, useState } from 'react';
import { Settings, User, Cloud, Shield, Sun, Moon, CheckCircle2, AlertCircle } from 'lucide-react';
import { api, setCloud } from '../api/client';
import { useAppStore } from '../store/useAppStore';

type CloseBehavior = 'ask' | 'background' | 'quit';

export default function SettingsView() {
  const { auth, mode, setMode, permissionMode, setPermissionMode, theme, setTheme,
    refreshAuth, notify, setView } = useAppStore();
  const [cloudUrl, setCloudUrl] = useState(auth.cloudUrl || 'http://8.146.233.56:12345');
  // 过期/失效清掉 token 后 cloudUser 还留着：预填上次登录的用户名，少打一次字
  const [username, setUsername] = useState(auth.user?.username || auth.user?.user_name || '');
  const [password, setPassword] = useState('');
  const [runtime, setRuntime] = useState<any>(null);
  const [closeBehavior, setCloseBehavior] = useState<CloseBehavior>('ask');

  useEffect(() => {
    api.runtimeInfo().then(setRuntime).catch(() => {});
    window.dragonDesktop?.getCloseBehavior?.().then((v) => v && setCloseBehavior(v)).catch(() => {});
  }, []);

  const pickCloseBehavior = async (v: CloseBehavior) => {
    setCloseBehavior(v);
    try { await window.dragonDesktop?.setCloseBehavior?.(v); notify('窗口关闭行为已保存'); }
    catch { notify('保存失败，可能不是桌面端环境'); }
  };

  const saveUrl = async () => {
    try {
      await api.setCloudUrl(cloudUrl);
      setCloud({ cloudUrl });
      await refreshAuth();
      notify('云端地址已保存');
    } catch (e: any) { notify(e.message); }
  };
  const login = async () => {
    try {
      const res = await api.login(username, password);
      setCloud({ token: res.token });
      await refreshAuth();
      setPassword('');
      notify('云端账号登录成功，账号/智能体/知识库/技能已统一');
    } catch (e: any) { notify(`登录失败：${e.message}`); }
  };
  const logout = async () => {
    await api.logout();
    setCloud({ token: '' });
    await refreshAuth();
    notify('已登出云端账号');
  };

  return (
    <div className="page"><div className="page-narrow">
      <div className="grid grid-2 settings-grid">
        <div className="card">
          <div className="row"><User size={16} /> <strong>统一账号（与云端同源）</strong></div>
          <div className="small muted mt8">桌面端与云端共用同一套账号。登录后即可共享智能体编排、云端知识库与技能仓库。</div>
          {auth.token ? (
            <div className="mt12">
              <div className="row"><CheckCircle2 size={15} style={{ color: 'var(--green)' }} />
                <strong>{auth.user?.username || auth.user?.user_name || '云端用户'}</strong>
                <span className="badge ok">已登录</span>
              </div>
              <div className="small faint mono mt8">{auth.cloudUrl}</div>
              <div className="small faint mt8">智能体 / 知识库 / 技能 / 连接器均与云端同账号互通。</div>
              <button className="btn mt12" onClick={logout}>退出云端登录</button>
            </div>
          ) : (
            <div className="col mt12">
              {auth.tokenExpired && (
                <div className="small err">云端登录已过期（登录凭证 8 小时有效），请重新登录。</div>
              )}
              <div className="field"><label>云端地址</label>
                <div className="row">
                  <input className="input" value={cloudUrl} onChange={(e) => setCloudUrl(e.target.value)} />
                  <button className="btn sm" onClick={saveUrl}>保存</button>
                </div>
              </div>
              <div className="grid grid-2">
                <div className="field"><label>用户名</label>
                  <input className="input" value={username} onChange={(e) => setUsername(e.target.value)} placeholder="viewer" /></div>
                <div className="field"><label>密码</label>
                  <input className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} /></div>
              </div>
              <button className="btn primary" onClick={login}><Cloud size={14} /> 登录云端账号</button>
            </div>
          )}
        </div>

        <div className="card">
          <div className="row"><Shield size={16} /> <strong>运行模式与工具权限</strong></div>
          <div className="field mt12"><label>运行模式</label>
            <div className="mode-switch" style={{ alignSelf: 'flex-start' }}>
              <button className={mode === 'local' ? 'active' : ''} onClick={() => setMode('local')}>本地运行</button>
              <button className={mode === 'cloud' ? 'active' : ''} onClick={() => setMode('cloud')}>云端运行</button>
            </div>
            <div className="small faint">本地：智能体在你电脑上执行，文件留在本机；云端：由 AI 中台执行，随时随地可访问。</div>
          </div>
          <div className="field mt12"><label>工具执行权限</label>
            <div className="mode-switch" style={{ alignSelf: 'flex-start' }}>
              <button className={permissionMode === 'ask' ? 'active' : ''} onClick={() => setPermissionMode('ask')}>每次询问</button>
              <button className={permissionMode === 'bypass' ? 'active' : ''} onClick={() => setPermissionMode('bypass')}>全部放开</button>
            </div>
            <div className="small faint">「每次询问」会在执行命令、写入文件前弹出确认；「全部放开」跳过逐次确认。</div>
          </div>
          <div className="field mt12"><label>界面主题</label>
            <div className="mode-switch" style={{ alignSelf: 'flex-start' }}>
              <button className={theme === 'dark' ? 'active' : ''} onClick={() => setTheme('dark')}><Moon size={12} /> 深色</button>
              <button className={theme === 'light' ? 'active' : ''} onClick={() => setTheme('light')}><Sun size={12} /> 浅色</button>
            </div>
          </div>
          <div className="field mt12"><label>关闭窗口时</label>
            <div className="mode-switch" style={{ alignSelf: 'flex-start' }}>
              <button className={closeBehavior === 'ask' ? 'active' : ''} onClick={() => pickCloseBehavior('ask')}>每次询问</button>
              <button className={closeBehavior === 'background' ? 'active' : ''} onClick={() => pickCloseBehavior('background')}>后台运行</button>
              <button className={closeBehavior === 'quit' ? 'active' : ''} onClick={() => pickCloseBehavior('quit')}>直接退出</button>
            </div>
            <div className="small faint">「后台运行」缩到系统托盘，定时任务不中断；「直接退出」结束应用。</div>
          </div>
        </div>
      </div>

      <div className="card mt16">
        <div className="row-between">
          <div className="row"><Settings size={16} /> <strong>本地运行时</strong>
            <span className={`badge ${runtime ? 'ok' : ''}`}>{runtime ? '运行中' : '读取中'}</span>
          </div>
          <div className="row">
            <button className="btn sm" onClick={() => setView('workspace')}>打开本地工作区</button>
            <button className="btn sm" onClick={() => setView('models')}>配置本地模型</button>
          </div>
        </div>
        {/* 端口/解释器路径/wheel 数是排障信息，不是设置项：默认折叠，需要时展开 */}
        <details className="diag mt12">
          <summary>诊断信息（端口、运行时路径、离线依赖）</summary>
          {runtime ? (
            <div className="grid grid-2 mt12 small">
              <div>端口：<span className="mono">{runtime.port || '未知'}</span></div>
              <div>服务：<span className="mono">{runtime.baseUrl || '未知'}</span></div>
              <div>用户数据目录：<span className="mono break">{runtime.userData || '未知'}</span></div>
              <div>工作区：<span className="mono break">{runtime.workspace || runtime.workdir || '未知'}</span></div>
              <div>Python：<span className="mono break">{runtime.python || '未就绪'}</span></div>
              <div>Node.js：<span className="mono break">{runtime.node || '未就绪'}</span></div>
              {(runtime.wheelCount ?? 0) > 0 && (
                <div>离线依赖：<span className="mono">{runtime.wheelCount} 个 wheel</span></div>
              )}
            </div>
          ) : <div className="small muted mt12"><AlertCircle size={12} /> 正在读取运行时信息...</div>}
        </details>
      </div>
    </div></div>
  );
}
