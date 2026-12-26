import React from 'react';
import { Minus, Square, X, Sun, Moon } from 'lucide-react';

import { useAppStore } from '../store/useAppStore';
import BrandMark from './BrandMark';

export default function TitleBar() {
  const { theme, setTheme } = useAppStore();
  const desktop = !!window.dragonDesktop;
  return (
    <div className="titlebar">
      <div className="titlebar-left">
        <span className="brand"><BrandMark size={20} /> DRAGON-AI</span>
      </div>
      {/* 模式与权限都搬进了对话页输入框底栏（设置页另有一份），顶栏只留窗口控制 */}
      <div className="titlebar-right">
        <button className="win-btn" title="切换主题" onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}>
          {theme === 'dark' ? <Sun size={14} /> : <Moon size={14} />}
        </button>
        {desktop && <>
          <button className="win-btn" onClick={() => window.dragonDesktop!.minimize()}><Minus size={14} /></button>
          <button className="win-btn" onClick={() => window.dragonDesktop!.maximize()}><Square size={12} /></button>
          <button className="win-btn close" onClick={() => window.dragonDesktop!.close()}><X size={14} /></button>
        </>}
      </div>
    </div>
  );
}
