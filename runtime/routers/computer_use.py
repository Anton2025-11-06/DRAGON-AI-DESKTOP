# -*- coding: utf-8 -*-
"""内置电脑操控（Computer Use）状态与取消接口：供 Electron 屏幕顶部提示与 ESC 热键调用。"""
from __future__ import annotations

from fastapi import APIRouter

from core import computer_use, db

router = APIRouter(prefix="/computer-use", tags=["内置电脑操控"])


def _ok(data=None, message: str = "success"):
    return {"code": 200, "data": data, "message": message}


@router.get("/status")
async def computer_use_status():
    """当前是否有活跃的电脑操控轮次（含屏顶提示文案与动作名）。"""
    return _ok(computer_use.snapshot())


@router.post("/cancel")
async def computer_use_cancel(body: dict = None):
    """ESC 取消：把活跃的操控轮次标记取消，并请求中断对应轮次。

    标记取消要早于 interrupt_turn：runner 的 0.35s 停监视还会等一拍，在途的桌面
    动作线程靠取消标记提前收手；已经结束/不存在的轮次 interrupt_turn 返回 False 不影响结果。
    """
    _ = body
    turns = computer_use.cancel()
    interrupted: list[str] = []
    for tid in turns:
        try:
            if db.interrupt_turn(tid):
                interrupted.append(tid)
        except Exception:  # noqa: BLE001
            continue
    return _ok({"cancelled": True, "turnIds": turns, "interrupted": interrupted},
               "已取消电脑操控" if turns else "当前没有进行中的电脑操控")
