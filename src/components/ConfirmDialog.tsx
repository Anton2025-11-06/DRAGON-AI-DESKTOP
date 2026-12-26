import React from 'react';
import { AlertTriangle, X } from 'lucide-react';
import { useAppStore } from '../store/useAppStore';

/**
 * 全局确认弹窗：删除会话/编排/模型/任务、切换运行模式等高影响操作统一入口。
 * 原生 confirm() 是系统白框、与主题割裂且无法带说明文案，这里用应用内弹窗替代。
 */
export default function ConfirmDialog() {
  const { confirm, closeConfirm } = useAppStore();
  if (!confirm) return null;
  const run = async () => {
    const fn = confirm.onConfirm;
    closeConfirm();
    await fn();
  };
  return (
    <div className="modal-mask" onClick={closeConfirm}>
      <div className="modal confirm-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <span className="row">
            {confirm.danger && <AlertTriangle size={15} style={{ color: 'var(--red)' }} />}
            {confirm.title}
          </span>
          <button className="icon-btn" title="取消" onClick={closeConfirm}><X size={15} /></button>
        </div>
        {confirm.message && <div className="modal-body confirm-message">{confirm.message}</div>}
        <div className="modal-foot">
          <button className="btn" onClick={closeConfirm}>取消</button>
          <button className={`btn ${confirm.danger ? 'danger' : 'primary'}`}
            onClick={() => { void run(); }}>
            {confirm.confirmLabel || '确定'}
          </button>
        </div>
      </div>
    </div>
  );
}