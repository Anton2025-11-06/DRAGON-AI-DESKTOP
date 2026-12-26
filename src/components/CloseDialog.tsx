import React, { useEffect, useState } from 'react';
import { LogOut, Cloud, X } from 'lucide-react';
import { useAppStore } from '../store/useAppStore';

type Behavior = 'quit' | 'background';

/**
 * 关闭询问弹窗：主进程拦截到 close（标题栏 X / Alt+F4）后推 window:close-ask，
 * 这里让用户选「立即退出」还是「后台运行」，可勾选记住策略。
 *
 * 勾选后写回主进程 window.json，下次直接按策略执行、不再弹本框；
 * 不勾选只处理这一次，closeBehavior 仍是 ask。
 */
export default function CloseDialog() {
  const { closeDialogOpen, setCloseDialogOpen } = useAppStore();
  const [remember, setRemember] = useState(false);
  const desktop = !!window.dragonDesktop;

  useEffect(() => {
    if (closeDialogOpen) setRemember(false);
  }, [closeDialogOpen]);

  if (!closeDialogOpen || !desktop) return null;

  const choose = async (b: Behavior) => {
    if (remember) {
      try { await window.dragonDesktop!.setCloseBehavior(b); } catch { /* 忽略写盘失败 */ }
    }
    setCloseDialogOpen(false);
    // 关掉本框后真正执行动作：quit 直接退；background 走 hide（会建托盘）
    if (b === 'quit') await window.dragonDesktop!.quit();
    else await window.dragonDesktop!.hide();
  };

  return (
    <div className="modal-mask" onClick={() => setCloseDialogOpen(false)}>
      <div className="modal close-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <span>关闭 DRAGON-AI Desktop</span>
          <button className="icon-btn" title="取消" onClick={() => setCloseDialogOpen(false)}>
            <X size={15} />
          </button>
        </div>
        <div className="modal-body">
          <p className="close-lead">关闭窗口后，你希望应用怎么处理？</p>
          <div className="close-options">
            <button className="close-opt" onClick={() => choose('background')}>
              <span className="close-opt-ic bg"><Cloud size={18} /></span>
              <span className="close-opt-tx">
                <b>后台运行</b>
                <em>缩到系统托盘，随时点图标唤回，后台任务不中断</em>
              </span>
            </button>
            <button className="close-opt" onClick={() => choose('quit')}>
              <span className="close-opt-ic quit"><LogOut size={18} /></span>
              <span className="close-opt-tx">
                <b>立即退出</b>
                <em>结束应用与本地运行时进程</em>
              </span>
            </button>
          </div>
          <label className="close-remember">
            <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
            记住我的选择，以后关闭不再询问（可在「设置与账号」里改回）
          </label>
        </div>
      </div>
    </div>
  );
}
