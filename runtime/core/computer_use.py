# -*- coding: utf-8 -*-
"""内置电脑操控（Computer Use）：Windows 窗口枚举 / 截图 / 鼠标键盘输入。

以「内置 MCP 连接器」的形式挂载：连接器行 source='builtin'、command='computer_use'，
runner._build_mounted 把它展开成 computer_use_* 工具组（不走上游 MCP 协议）。

实现原理（截图驱动的视觉闭环「看 → 动 → 看」）：
- 坐标一律是屏幕绝对像素（多显示器为虚拟桌面坐标），与模型看到的数字 1:1；截图叠加
  坐标网格并把网格线的真实屏幕坐标直接画在图上，模型读数字即得坐标，无需心算缩放。
- 动作与观察合一：click/drag/scroll/type_text/press_key/activate_window 成功后自动等
  界面稳定并返回一张最新截图（DataBlock），模型一步一动作用新截图确认，省掉
  「动作 → 再调截图」的整轮 LLM 往返；工具动作本身瞬时到位（拖动默认 0.25s）。
- 只读工具（list_windows/list_apps/get_window_state/screenshot）不算操控：不亮屏顶
  提示，截图也不会把提示条截进去。
- 历史截图由 PruneOldScreenshots 中间件在每轮推理前裁剪，上下文只留最新一张。

控制状态机（供 Electron 屏幕顶部提示与 ESC 全局热键使用）：
- 操控类工具（非只读）真正执行前 begin(turn_id, action) 登记；动作结束（成功/失败/
  取消）调 end_action(turn_id)，本轮活跃态再保留最短可见时长 ACTION_MIN_SHOW_S 后
  自动过期：单个动作通常只有几十毫秒，Electron 300ms 轮询否则几乎采不到提示、或
  采到一拍就收起；同轮下一个动作 begin 会刷新活跃态，提示保持连续。模型思考/输字
  等间隙到期后自动不显示；runner 轮次收尾再调 end_control 立即兜底清掉。
- cancel() 把当前活跃轮次全部标记取消并清空活跃态；操作内部的长循环（拖拽/滚动/
  长文本输入等）检查取消标记尽快收手，路由层再把对应 turn 置为 INTERRUPTING。
- turn_id 每轮唯一、不复用，所以取消标记不随 end_control 清掉，避免「已取消」
  的后台线程在轮次收尾后读不到标记继续操作；过期由 _cleanup_expired 统一回收。
"""
from __future__ import annotations

import asyncio
import base64
import ctypes
import io
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

from agentscope.message import Base64Source, DataBlock, TextBlock
from agentscope.permission import (
    PermissionBehavior, PermissionDecision,
)
from agentscope.tool import ToolBase, ToolChunk

from . import config
from .purpose import PURPOSE_DESCRIPTION

IS_WINDOWS = os.name == "nt"
BUILTIN_KEY = "computer_use"

OVERLAY_LABEL = "DRAGON-AI正在操作"
OVERLAY_HINT = "ESC取消"
# Electron 顶栏文案与之一致（改这里记得同步 electron/main.ts）
OVERLAY_TEXT = "DRAGON-AI正在操作，ESC取消"

# 活跃轮次在该时长内无工具调用即视为孤儿（runner 异常退出等），自动清理
IDLE_TIMEOUT = 300.0

# 屏顶提示最短可见时长：单个动作往往只有几十毫秒（点击/按键），Electron 每 300ms
# 轮询一次 /computer-use/status，动作一结束就撤掉活跃态会导致提示几乎采不到，偶尔
# 采到也是瞬间弹出就消失。end_action 后活跃态再保留这段时长（hold）才过期；轮次
# 收尾（end_control）与 ESC 取消（cancel）仍立即清空，不拖延。
ACTION_MIN_SHOW_S = 1.2

# 动作后自动截图：等待界面初步稳定的宽限。hold 期间屏顶提示本身仍在显示，但 Electron
# 提示窗开了内容保护（setContentProtection → WDA_EXCLUDEFROMCAPTURE，Win10 2004+），
# 截屏里被排除、不会截到绿字；再配合 _grab_settled 的稳定性判定拿到稳定画面。
OBSERVE_GRACE_S = 0.4
OBSERVE_SETTLE_INTERVAL_S = 0.06
OBSERVE_SETTLE_DEADLINE_S = 0.9

# 截图坐标网格：候选步长（真实像素）与最多的线数；线太多会糊住界面
_GRID_STEPS = (50, 100, 200, 250, 500, 1000)
_GRID_MAX_LINES = 12
COORDINATE_HINT = (
    "坐标一律用屏幕绝对像素（多显示器为虚拟桌面坐标）：截图上网格线与标注的数字就是"
    "屏幕坐标，直接取数字传给 click/move_mouse/drag/scroll 的 x/y，无需按缩放换算")


# ==================== 控制状态机 ====================

class ComputerUseCancelled(Exception):
    """用户按下 ESC 取消了当前操控。"""


_state_lock = threading.Lock()
# turn_id → {startedAt, lastActive, updatedAt, action, holdUntil?}
_active: dict[str, dict] = {}
# turn_id → 取消时刻：轮次唯一，保留到过期清理，保证在途后台线程也能读到取消
_cancelled: dict[str, float] = {}


def begin(turn_id: str, action: str) -> None:
    """登记某轮正在操控桌面；已被取消的轮次再调工具直接拒绝。"""
    now = time.time()
    with _state_lock:
        _cleanup_expired(now)
        if turn_id and turn_id in _cancelled:
            raise ComputerUseCancelled()
        rec = _active.get(turn_id)
        if rec is None:
            rec = {"startedAt": now}
            _active[turn_id] = rec
        rec.pop("holdUntil", None)
        rec["lastActive"] = now
        rec["updatedAt"] = now
        rec["action"] = action


def is_cancelled(turn_id: str) -> bool:
    with _state_lock:
        return bool(turn_id) and turn_id in _cancelled


def _check_cancel(turn_id: str) -> None:
    if is_cancelled(turn_id):
        raise ComputerUseCancelled()


def end_action(turn_id: str) -> None:
    """单个操控动作执行结束：保留最短可见时长（hold）后再收起屏顶提示。

    动作本身常常只有几十毫秒，Electron 300ms 轮询几乎采不到，所以这里不立刻撤销
    活跃态，而是记一个 holdUntil 由 _cleanup_expired 到期回收；同轮下一个动作 begin
    会清掉 hold 继续显示。已被取消（cancel）或轮次收尾（end_control）清掉的轮次这里
    查不到记录，什么都不做（幂等）。
    """
    if not turn_id:
        return
    now = time.time()
    with _state_lock:
        rec = _active.get(turn_id)
        if rec is None:
            return
        rec["holdUntil"] = now + ACTION_MIN_SHOW_S
        rec["updatedAt"] = now


def end_control(turn_id: str) -> None:
    """轮次收尾（runner finally 兜底）：无论如何撤掉屏顶提示；取消标记留着给在途线程读。"""
    if not turn_id:
        return
    with _state_lock:
        _active.pop(turn_id, None)


def cancel() -> list[str]:
    """ESC 取消：标记全部活跃轮次并清空活跃态，返回需要中断的 turn id。"""
    now = time.time()
    with _state_lock:
        turns = list(_active.keys())
        for tid in turns:
            _cancelled[tid] = now
        _active.clear()
        return turns


def _cleanup_expired(now: float) -> None:
    for tid, rec in list(_active.items()):
        hold_until = rec.get("holdUntil")
        if hold_until is not None:
            # 动作已结束：最短可见时长到期就收起
            if now >= float(hold_until):
                _active.pop(tid, None)
            continue
        if now - float(rec.get("lastActive") or 0) > IDLE_TIMEOUT:
            _active.pop(tid, None)
    for tid, ts in list(_cancelled.items()):
        if now - float(ts or 0) > IDLE_TIMEOUT:
            _cancelled.pop(tid, None)


def snapshot() -> dict:
    """顶栏提示轮询口径：active + 文案 + 当前动作。"""
    now = time.time()
    with _state_lock:
        _cleanup_expired(now)
        latest: Optional[dict] = None
        for rec in _active.values():
            if latest is None or rec.get("updatedAt", 0) >= latest.get("updatedAt", 0):
                latest = rec
        return {
            "active": bool(_active),
            "label": OVERLAY_LABEL,
            "hint": OVERLAY_HINT,
            "text": OVERLAY_TEXT,
            "turnIds": list(_active.keys()),
            "action": (latest or {}).get("action") or "",
            "since": (latest or {}).get("startedAt"),
            "supported": IS_WINDOWS,
        }


# ==================== Win32 绑定（仅 Windows 加载） ====================

_dpi_ready = False

if IS_WINDOWS:
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        _dwmapi: Any = ctypes.WinDLL("dwmapi")
    except OSError:
        _dwmapi = None

    class _RECT(ctypes.Structure):
        _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                    ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

    class _POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    _ULONG_PTR = ctypes.c_size_t

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                    ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR)]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                    ("dwExtraInfo", _ULONG_PTR)]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD),
                    ("wParamH", wintypes.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT),
                    ("hi", _HARDWAREINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    _INPUT_MOUSE = 0
    _INPUT_KEYBOARD = 1

    _MOUSEEVENTF_MOVE = 0x0001
    _MOUSEEVENTF_LEFTDOWN = 0x0002
    _MOUSEEVENTF_LEFTUP = 0x0004
    _MOUSEEVENTF_RIGHTDOWN = 0x0008
    _MOUSEEVENTF_RIGHTUP = 0x0010
    _MOUSEEVENTF_MIDDLEDOWN = 0x0020
    _MOUSEEVENTF_MIDDLEUP = 0x0040
    _MOUSEEVENTF_WHEEL = 0x0800
    _MOUSEEVENTF_HWHEEL = 0x1000

    _KEYEVENTF_EXTENDEDKEY = 0x0001
    _KEYEVENTF_KEYUP = 0x0002
    _KEYEVENTF_UNICODE = 0x0004

    _VK_MENU = 0x12
    _VK_RETURN = 0x0D
    _VK_TAB = 0x09

    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _DWMWA_CLOAKED = 14
    # 窗口可见边界（不含 Win10/11 窗口四周那圈不可见/透明的调整边框），截图/坐标靠它对齐
    _DWMWA_EXTENDED_FRAME_BOUNDS = 9

    _SM_XVIRTUALSCREEN = 76
    _SM_YVIRTUALSCREEN = 77
    _SM_CXVIRTUALSCREEN = 78
    _SM_CYVIRTUALSCREEN = 79

    _user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
    _user32.SendInput.restype = wintypes.UINT
    _user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    _user32.SetCursorPos.restype = wintypes.BOOL
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL
    _user32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
    _user32.EnumWindows.restype = wintypes.BOOL
    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.IsWindow.restype = wintypes.BOOL
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                                 ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.BringWindowToTop.argtypes = [wintypes.HWND]
    _user32.BringWindowToTop.restype = wintypes.BOOL
    _user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    _user32.AttachThreadInput.restype = wintypes.BOOL
    _user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
    _user32.VkKeyScanW.restype = ctypes.c_short
    _user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    _user32.MapVirtualKeyW.restype = wintypes.UINT
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int

    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD)]
    _kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.GetCurrentThreadId.argtypes = []
    _kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    if _dwmapi is not None:
        try:
            _dwmapi.DwmGetWindowAttribute.argtypes = [
                wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
            _dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
        except AttributeError:
            _dwmapi = None


def _ensure_dpi_aware() -> None:
    """进程级 DPI 感知：坐标/截图统一按物理像素，和窗口矩形 1:1。"""
    global _dpi_ready
    if _dpi_ready or not IS_WINDOWS:
        return
    _dpi_ready = True
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
    except Exception:  # noqa: BLE001
        try:
            _user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass


def _require_windows() -> None:
    if not IS_WINDOWS:
        raise RuntimeError("内置电脑操控仅支持 Windows 桌面端")
    _ensure_dpi_aware()


# ==================== Win32 底层操作 ====================

def _send_input(inp: Any) -> None:
    sent = _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))
    if sent != 1:
        raise RuntimeError(f"SendInput 失败（错误码 {ctypes.get_last_error()}）")


def _send_inputs(items: list) -> None:
    """一次 SendInput 批量注入多个输入事件（长文本输入提速的关键）。"""
    n = len(items)
    if n <= 0:
        return
    arr = (_INPUT * n)(*items)
    sent = int(_user32.SendInput(n, arr, ctypes.sizeof(_INPUT)))
    if sent != n:
        raise RuntimeError(f"SendInput 失败（已注入 {sent}/{n}，错误码 {ctypes.get_last_error()}）")


def _mouse_input(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> Any:
    inp = _INPUT()
    inp.type = _INPUT_MOUSE
    inp.u.mi = _MOUSEINPUT(dx=int(dx), dy=int(dy),
                           mouseData=int(data) & 0xFFFFFFFF,
                           dwFlags=flags, time=0, dwExtraInfo=0)
    return inp


def _key_input(vk: int = 0, scan: int = 0, flags: int = 0) -> Any:
    inp = _INPUT()
    inp.type = _INPUT_KEYBOARD
    inp.u.ki = _KEYBDINPUT(wVk=int(vk), wScan=int(scan) & 0xFFFF,
                           dwFlags=flags, time=0, dwExtraInfo=0)
    return inp


def _vk_scan(vk: int) -> int:
    try:
        return int(_user32.MapVirtualKeyW(vk, 0)) & 0xFF
    except Exception:  # noqa: BLE001
        return 0


def _set_cursor(x: int, y: int) -> None:
    if not _user32.SetCursorPos(int(x), int(y)):
        raise RuntimeError(f"移动鼠标失败：({x}, {y}) 不在可用的屏幕坐标范围内")


_BUTTON_FLAGS = {
    "left": (_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP),
    "right": (_MOUSEEVENTF_RIGHTDOWN, _MOUSEEVENTF_RIGHTUP),
    "middle": (_MOUSEEVENTF_MIDDLEDOWN, _MOUSEEVENTF_MIDDLEUP),
}


def _process_path(pid: int) -> str:
    if not pid:
        return ""
    handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        _kernel32.CloseHandle(handle)


def _window_title(hwnd: int) -> str:
    length = _user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 2)
    _user32.GetWindowTextW(hwnd, buf, length + 2)
    return buf.value


def _is_cloaked(hwnd: int) -> bool:
    if _dwmapi is None:
        return False
    cloaked = ctypes.c_int(0)
    try:
        res = _dwmapi.DwmGetWindowAttribute(hwnd, _DWMWA_CLOAKED,
                                            ctypes.byref(cloaked),
                                            ctypes.sizeof(cloaked))
    except Exception:  # noqa: BLE001
        return False
    return res == 0 and cloaked.value != 0


def _enum_top_windows() -> list[int]:
    out: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _lparam):
        out.append(int(hwnd or 0))
        return True

    _user32.EnumWindows(_cb, 0)
    return out


def _window_rect(hwnd: int) -> _RECT:
    """窗口可见矩形：优先 DWM 扩展边框（去掉不可见拖拽边），失败退回 GetWindowRect。"""
    rect = _RECT()
    if _dwmapi is not None:
        try:
            res = _dwmapi.DwmGetWindowAttribute(
                hwnd, _DWMWA_EXTENDED_FRAME_BOUNDS,
                ctypes.byref(rect), ctypes.sizeof(rect))
        except Exception:  # noqa: BLE001
            res = -1
        if res == 0 and rect.right > rect.left and rect.bottom > rect.top:
            return rect
    _user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect


def _window_info(hwnd: int, foreground: int = 0) -> Optional[dict]:
    if not hwnd or not _user32.IsWindow(hwnd):
        return None
    title = _window_title(hwnd)
    if not title:
        return None
    pid = wintypes.DWORD(0)
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    exe = _process_path(int(pid.value))
    rect = _window_rect(hwnd)
    return {
        "id": int(hwnd),
        "title": title,
        "app": os.path.basename(exe) if exe else "",
        "exe": exe,
        "pid": int(pid.value),
        "rect": {"left": rect.left, "top": rect.top, "right": rect.right,
                 "bottom": rect.bottom,
                 "width": max(0, rect.right - rect.left),
                 "height": max(0, rect.bottom - rect.top)},
        "minimized": bool(_user32.IsIconic(hwnd)),
        "focused": bool(foreground and hwnd == foreground),
    }


def _resolve_window(window: Any) -> dict:
    """按句柄 / 标题 / 应用名定位窗口；window 为空时取当前前台窗口。"""
    _require_windows()
    if window in (None, "", 0):
        fg = int(_user32.GetForegroundWindow() or 0)
        info = _window_info(fg, fg)
        if not info:
            raise RuntimeError("当前没有前台窗口")
        return info
    text = str(window).strip()
    if text.isdigit():
        info = _window_info(int(text))
        if not info:
            raise RuntimeError(f"窗口 {text} 不存在或已关闭")
        return info
    kw = text.lower()
    fg = int(_user32.GetForegroundWindow() or 0)
    candidates: list[tuple[int, int, dict]] = []
    for hwnd in _enum_top_windows():
        if not _user32.IsWindowVisible(hwnd) or _is_cloaked(hwnd):
            continue
        info = _window_info(hwnd, fg)
        if not info:
            continue
        title = info["title"].lower()
        app = info["app"].lower()
        exe = info["exe"].lower()
        if kw == title:
            score = 0
        elif kw in title:
            score = 1
        elif app == kw or app == f"{kw}.exe":
            score = 2
        elif kw in app or (exe and kw in exe):
            score = 3
        else:
            continue
        candidates.append((score, 0 if not info["minimized"] else 1, info))
    if not candidates:
        raise RuntimeError(f"没有找到匹配「{text}」的窗口，请先用 computer_use_list_windows 查看")
    candidates.sort(key=lambda item: (item[0], item[1]))
    return candidates[0][2]


def _focus_window(hwnd: int) -> None:
    if int(_user32.GetForegroundWindow() or 0) == hwnd:
        return
    fg = int(_user32.GetForegroundWindow() or 0)
    cur_tid = int(_kernel32.GetCurrentThreadId())
    fg_tid = int(_user32.GetWindowThreadProcessId(fg, None)) if fg else 0
    attached = False
    try:
        if fg_tid and fg_tid != cur_tid:
            attached = bool(_user32.AttachThreadInput(cur_tid, fg_tid, True))
        _user32.BringWindowToTop(hwnd)
        _user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            _user32.AttachThreadInput(cur_tid, fg_tid, False)
    if int(_user32.GetForegroundWindow() or 0) != hwnd:
        # 系统前台锁定（如刚切过窗口）：补发一次 Alt 轻敲再置前
        _send_input(_key_input(vk=_VK_MENU, scan=_vk_scan(_VK_MENU)))
        _user32.SetForegroundWindow(hwnd)
        _send_input(_key_input(vk=_VK_MENU, scan=_vk_scan(_VK_MENU),
                               flags=_KEYEVENTF_KEYUP))


# ==================== 截图与坐标网格 ====================

def _virtual_screen_box() -> tuple[tuple[int, int, int, int], dict]:
    """整个虚拟桌面（多显示器合起来）的盒子与元信息。"""
    ox = int(_user32.GetSystemMetrics(_SM_XVIRTUALSCREEN))
    oy = int(_user32.GetSystemMetrics(_SM_YVIRTUALSCREEN))
    w = int(_user32.GetSystemMetrics(_SM_CXVIRTUALSCREEN))
    h = int(_user32.GetSystemMetrics(_SM_CYVIRTUALSCREEN))
    return (ox, oy, ox + w, oy + h), {"originX": ox, "originY": oy,
                                       "width": w, "height": h}


def _pick_grid_step(width: int, height: int) -> int:
    """选网格步长：让最长边上的线数不超过 _GRID_MAX_LINES，数字不至于糊成一片。"""
    longest = max(1, int(width), int(height))
    for step in _GRID_STEPS:
        if longest / float(step) <= _GRID_MAX_LINES:
            return step
    return _GRID_STEPS[-1]


def _draw_grid(img: Any, step: int, origin_x: int, origin_y: int,
               scale: float, src_w: int, src_h: int) -> Any:
    """在缩好的截图上画坐标网格，并把真实屏幕坐标直接标在线上（不是缩略图坐标）。"""
    from PIL import Image, ImageDraw, ImageFont

    w, h = img.size
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    try:
        font = ImageFont.load_default(size=13)
    except TypeError:  # 老 PIL 没有 size 参数
        font = ImageFont.load_default()
    line_color = (239, 68, 68, 90)
    label_bg = (17, 24, 39, 205)
    label_fg = (255, 255, 255, 255)

    def _label(px: int, py: int, text: str) -> None:
        try:
            box = draw.textbbox((0, 0), text, font=font)
            tw, th = box[2] - box[0], box[3] - box[1]
        except Exception:  # noqa: BLE001
            tw, th = 7 * len(text), 12
        px = max(0, min(int(px), w - tw - 6))
        py = max(0, min(int(py), h - th - 4))
        draw.rectangle([px, py, px + tw + 4, py + th + 3], fill=label_bg)
        draw.text((px + 2, py + 1), text, fill=label_fg, font=font)

    # 竖线：绝对坐标是 step 的整数倍
    x_abs = ((origin_x + step - 1) // step) * step
    while x_abs < origin_x + src_w:
        px = int(round((x_abs - origin_x) * scale))
        if 0 <= px < w:
            draw.line([(px, 0), (px, h - 1)], fill=line_color, width=1)
            _label(px + 2, 2, str(int(x_abs)))
        x_abs += step
    # 横线
    y_abs = ((origin_y + step - 1) // step) * step
    while y_abs < origin_y + src_h:
        py = int(round((y_abs - origin_y) * scale))
        if 0 <= py < h:
            draw.line([(0, py), (w - 1, py)], fill=line_color, width=1)
            _label(2, py + 2, str(int(y_abs)))
        y_abs += step
    return Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")


def _grab_raw(box: Optional[tuple[int, int, int, int]]) -> Any:
    from PIL import ImageGrab

    return ImageGrab.grab(bbox=box, all_screens=True)


def _frames_stable(a: Any, b: Any, max_ratio: float = 0.001) -> bool:
    """两帧是否已稳定：允许极小面积变化（光标闪烁/时钟跳秒），大变化（弹窗/动画）不算稳定。"""
    if a.size != b.size:
        return False
    try:
        from PIL import ImageChops

        diff = ImageChops.difference(a.convert("L"), b.convert("L"))
        hist = diff.histogram()
        total = a.size[0] * a.size[1]
        changed = sum(hist[24:])
        return changed <= max(64, int(total * max_ratio))
    except Exception:  # noqa: BLE001
        return a.tobytes() == b.tobytes()


def _grab_settled(box: Optional[tuple[int, int, int, int]], turn_id: str = "",
                  min_wait: float = 0.0, deadline: float = OBSERVE_SETTLE_DEADLINE_S) -> Any:
    """动作后的观察帧：至少等过 min_wait（屏顶提示收起宽限），
    且连续两帧基本一致才认为界面已经稳定（弹窗/动画到位），返回稳定后的那一帧。"""
    started = time.time()
    end = started + max(0.0, float(deadline))
    img = _grab_raw(box)
    while time.time() < end:
        _check_cancel(turn_id)
        time.sleep(OBSERVE_SETTLE_INTERVAL_S)
        nxt = _grab_raw(box)
        elapsed = time.time() - started
        if elapsed >= min_wait and _frames_stable(img, nxt):
            return nxt
        img = nxt
    return img


def _grab_png(box: Optional[tuple[int, int, int, int]], max_width: int = 0, *,
              grid: bool = True, origin: Optional[tuple[int, int]] = None,
              settle: bool = False, min_wait: float = 0.0,
              turn_id: str = "") -> dict:
    """截取 box 区域（虚拟屏幕绝对坐标）：可等稳定、缩到 max_width（<=0 为原生）、
    叠加带真实坐标数字的网格，落盘并返回 base64。"""
    x0, y0 = (int(box[0]), int(box[1])) if box else (0, 0)
    origin_x, origin_y = origin if origin is not None else (x0, y0)
    if settle:
        img = _grab_settled(box, turn_id=turn_id, min_wait=min_wait)
    else:
        img = _grab_raw(box)
    _check_cancel(turn_id)
    orig_w, orig_h = img.size
    scale = 1.0
    mw = int(max_width or 0)
    if mw > 0 and orig_w > mw:
        from PIL import Image

        target_w = max(1, int(round(orig_w * (mw / float(orig_w)))))
        target_h = max(1, int(round(orig_h * (mw / float(orig_w)))))
        img = img.resize((target_w, target_h), Image.LANCZOS)
        scale = target_w / float(orig_w)
    step = _pick_grid_step(orig_w, orig_h)
    if grid:
        img = _draw_grid(img, step, origin_x, origin_y, scale, orig_w, orig_h)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    raw = buf.getvalue()
    out_dir = Path(config.WORKSPACE) / "tmp" / "computer-use"
    out_dir.mkdir(parents=True, exist_ok=True)
    ms = int(time.time() * 1000)
    path = out_dir / f"shot-{ms}.png"
    if path.exists():
        path = out_dir / f"shot-{ms}-{time.time_ns() % 1000000}.png"
    path.write_bytes(raw)
    return {
        "imageBase64": base64.b64encode(raw).decode("ascii"),
        "path": str(path),
        "width": img.size[0],
        "height": img.size[1],
        "sourceWidth": orig_w,
        "sourceHeight": orig_h,
        "scale": scale,
        "gridStep": step if grid else 0,
        "originX": origin_x,
        "originY": origin_y,
    }


def _shot_meta(shot: dict, extra_hint: str = "") -> dict:
    hint = COORDINATE_HINT + (("；" + extra_hint) if extra_hint else "")
    return {
        "path": shot["path"], "width": shot["width"], "height": shot["height"],
        "sourceWidth": shot["sourceWidth"], "sourceHeight": shot["sourceHeight"],
        "scale": round(shot["scale"], 4),
        "gridStep": shot.get("gridStep", 0),
        "originX": shot.get("originX", 0), "originY": shot.get("originY", 0),
        "coordinateHint": hint,
    }


def _capture(turn_id: str, window: Any = None, max_width: int = 1600,
             grid: bool = True, settle: bool = False,
             min_wait: float = 0.0) -> dict:
    """窗口/整屏统一截图入口：window 为空截虚拟桌面，否则截该窗口可见区域。
    所有截图上的网格数字都是屏幕绝对坐标（窗口截图亦然）。"""
    _require_windows()
    _check_cancel(turn_id)
    mw = int(max_width) if max_width is not None else 0
    if mw < 0:
        mw = 0
    out: dict = {"ok": True}
    if window not in (None, "", 0):
        info = _resolve_window(window)
        rect = info["rect"]
        if info["minimized"] or rect["width"] <= 0 or rect["height"] <= 0:
            raise RuntimeError("窗口已最小化或尺寸为 0，先 computer_use_activate_window 再截图")
        box = (rect["left"], rect["top"], rect["right"], rect["bottom"])
        out["window"] = info if settle else {"id": info["id"], "title": info["title"]}
    else:
        box, screen = _virtual_screen_box()
        out["screen"] = screen
    shot = _grab_png(box, mw, grid=bool(grid), settle=settle,
                     min_wait=min_wait, turn_id=turn_id)
    hint = ("这是动作完成后自动截取的最新画面" if settle
            else "需要确认结果时也可单独调 computer_use_screenshot")
    out["screenshot"] = _shot_meta(shot, extra_hint=hint)
    out["_imageB64"] = shot["imageBase64"]
    return out


# ==================== 动作实现（可被测试 monkeypatch） ====================

def _act_list_windows(turn_id: str = "", filter: str = "",
                      include_minimized: bool = True, limit: int = 40) -> dict:
    _require_windows()
    _check_cancel(turn_id)
    fg = int(_user32.GetForegroundWindow() or 0)
    kw = str(filter or "").strip().lower()
    cap = max(1, min(int(limit or 40), 100))
    rows: list[dict] = []
    for hwnd in _enum_top_windows():
        _check_cancel(turn_id)
        if not _user32.IsWindowVisible(hwnd) or _is_cloaked(hwnd):
            continue
        info = _window_info(hwnd, fg)
        if not info:
            continue
        if not include_minimized and info["minimized"]:
            continue
        if kw and kw not in info["title"].lower() and kw not in info["app"].lower() \
                and kw not in info["exe"].lower():
            continue
        rows.append(info)
        if len(rows) >= cap:
            break
    return {"ok": True, "count": len(rows), "windows": rows,
            "note": "windows 按前后层级排序；id 为窗口句柄，可直接作为其它工具的 window 参数"}


def _act_list_apps(turn_id: str = "") -> dict:
    _require_windows()
    _check_cancel(turn_id)
    fg = int(_user32.GetForegroundWindow() or 0)
    apps: dict[str, dict] = {}
    for hwnd in _enum_top_windows():
        if not _user32.IsWindowVisible(hwnd) or _is_cloaked(hwnd):
            continue
        info = _window_info(hwnd, fg)
        if not info:
            continue
        key = info["exe"] or info["app"] or str(info["pid"])
        rec = apps.setdefault(key, {"app": info["app"], "exe": info["exe"],
                                    "pids": [], "windows": 0, "titles": []})
        if info["pid"] not in rec["pids"]:
            rec["pids"].append(info["pid"])
        rec["windows"] += 1
        if len(rec["titles"]) < 3:
            rec["titles"].append(info["title"])
    rows = sorted(apps.values(), key=lambda r: (-r["windows"], r["app"].lower()))
    return {"ok": True, "count": len(rows), "apps": rows}


def _act_get_window_state(turn_id: str = "", window: Any = None,
                          include_screenshot: bool = True,
                          max_width: int = 1400, grid: bool = True) -> dict:
    _require_windows()
    _check_cancel(turn_id)
    info = _resolve_window(window)
    out: dict = {"ok": True, "window": info}
    if include_screenshot:
        try:
            rect = info["rect"]
            if info["minimized"] or rect["width"] <= 0 or rect["height"] <= 0:
                raise RuntimeError("窗口已最小化或尺寸为 0，先 computer_use_activate_window 再截图")
            _check_cancel(turn_id)
            box = (rect["left"], rect["top"], rect["right"], rect["bottom"])
            shot = _grab_png(box, int(max_width) if max_width is not None else 1400,
                             grid=bool(grid))
            out["screenshot"] = _shot_meta(shot)
            out["_imageB64"] = shot["imageBase64"]
        except ComputerUseCancelled:
            raise
        except Exception as e:  # noqa: BLE001
            out["screenshotError"] = str(e)
    return out


def _act_screenshot(turn_id: str = "", window: Any = None,
                    max_width: int = 1600, grid: bool = True) -> dict:
    return _capture(turn_id, window=window, max_width=max_width, grid=grid,
                    settle=False)


def _act_observe(turn_id: str = "", window: Any = None,
                 max_width: int = 1400, grid: bool = True) -> dict:
    """动作后的自动观察：等界面初步稳定后截一张最新图（至少等 min_wait 宽限）。

    只读屏不操控、不重新 begin；动作结束后提示条处于 hold 期间也照常截屏——提示窗
    开了内容保护（setContentProtection），截屏里不会出现绿字。
    """
    return _capture(turn_id, window=window, max_width=max_width, grid=grid,
                    settle=True, min_wait=OBSERVE_GRACE_S)


def _act_activate_window(turn_id: str = "", window: Any = None) -> dict:
    _require_windows()
    _check_cancel(turn_id)
    info = _resolve_window(window)
    hwnd = info["id"]
    if info["minimized"]:
        _user32.ShowWindow(hwnd, 9)   # SW_RESTORE
    else:
        _user32.ShowWindow(hwnd, 5)   # SW_SHOW
    _focus_window(hwnd)
    time.sleep(0.08)
    _check_cancel(turn_id)
    after = _window_info(hwnd, int(_user32.GetForegroundWindow() or 0)) or info
    return {"ok": True, "window": after, "activated": bool(after.get("focused"))}


def _act_click(turn_id: str = "", x: int = 0, y: int = 0,
               button: str = "left", clicks: int = 1) -> dict:
    _require_windows()
    _check_cancel(turn_id)
    btn = str(button or "left").lower()
    if btn not in _BUTTON_FLAGS:
        raise RuntimeError(f"不支持的鼠标按键：{button}（可用 left/right/middle）")
    down_flag, up_flag = _BUTTON_FLAGS[btn]
    ax, ay = int(x), int(y)
    count = max(1, min(int(clicks or 1), 5))
    _set_cursor(ax, ay)
    time.sleep(0.008)
    for i in range(count):
        _check_cancel(turn_id)
        _send_input(_mouse_input(down_flag))
        time.sleep(0.012)
        _send_input(_mouse_input(up_flag))
        if i + 1 < count:
            time.sleep(0.05)
    return {"ok": True, "screenX": ax, "screenY": ay,
            "button": btn, "clicks": count}


def _act_move_mouse(turn_id: str = "", x: int = 0, y: int = 0) -> dict:
    _require_windows()
    _check_cancel(turn_id)
    ax, ay = int(x), int(y)
    _set_cursor(ax, ay)
    return {"ok": True, "screenX": ax, "screenY": ay}


def _act_drag(turn_id: str = "", from_x: int = 0, from_y: int = 0,
              to_x: int = 0, to_y: int = 0, button: str = "left",
              duration: float = 0.25) -> dict:
    _require_windows()
    _check_cancel(turn_id)
    btn = str(button or "left").lower()
    if btn not in _BUTTON_FLAGS:
        raise RuntimeError(f"不支持的鼠标按键：{button}（可用 left/right/middle）")
    down_flag, up_flag = _BUTTON_FLAGS[btn]
    sx, sy, ex, ey = int(from_x), int(from_y), int(to_x), int(to_y)
    raw_dur = 0.25 if duration is None else float(duration)
    total = max(0.03, min(raw_dur, 5.0))
    # 默认 0.25s 瞬时到位（瞬时拖动让系统更快响应）；主动传大 duration 时仍平滑可分步取消
    steps = max(4, min(int(total / 0.012), 30))
    _set_cursor(sx, sy)
    time.sleep(0.012)
    _send_input(_mouse_input(down_flag))
    try:
        for i in range(1, steps + 1):
            _check_cancel(turn_id)
            t = i / steps
            _set_cursor(int(round(sx + (ex - sx) * t)),
                        int(round(sy + (ey - sy) * t)))
            time.sleep(total / steps)
    finally:
        # 无论正常结束还是被 ESC 取消，都必须把按键松开，别让桌面停在「按着鼠标」状态
        _send_input(_mouse_input(up_flag))
    _check_cancel(turn_id)
    return {"ok": True, "from": [sx, sy], "to": [ex, ey],
            "button": btn, "duration": round(total, 3)}


def _act_scroll(turn_id: str = "", direction: str = "down", amount: int = 3,
                x: Optional[int] = None, y: Optional[int] = None,
                window: Any = None) -> dict:
    _require_windows()
    _check_cancel(turn_id)
    d = str(direction or "down").lower()
    notches = max(1, min(int(amount or 3), 30))
    if d in ("up", "down"):
        flag = _MOUSEEVENTF_WHEEL
        unit = 120 if d == "up" else -120
    elif d in ("left", "right"):
        flag = _MOUSEEVENTF_HWHEEL
        unit = 120 if d == "right" else -120
    else:
        raise RuntimeError(f"不支持的滚动方向：{direction}（可用 up/down/left/right）")
    px: Optional[int] = None
    py: Optional[int] = None
    if x is not None and y is not None:
        px, py = int(x), int(y)
    elif window not in (None, "", 0):
        info = _resolve_window(window)
        if info["minimized"]:
            raise RuntimeError("窗口已最小化，请先 computer_use_activate_window 恢复后再操作")
        rect = info["rect"]
        px = rect["left"] + rect["width"] // 2
        py = rect["top"] + rect["height"] // 2
    if px is not None and py is not None:
        _set_cursor(px, py)
        time.sleep(0.008)
    for _ in range(notches):
        _check_cancel(turn_id)
        _send_input(_mouse_input(flag, data=unit))
        time.sleep(0.008)
    return {"ok": True, "direction": d, "notches": notches,
            "screenX": px, "screenY": py}


def _tap_vk(vk: int) -> None:
    scan = _vk_scan(vk)
    _send_input(_key_input(vk=vk, scan=scan))
    _send_input(_key_input(vk=vk, scan=scan, flags=_KEYEVENTF_KEYUP))


def _char_inputs(code: int) -> list:
    """单个 UTF-16 码元 → SendInput 事件序列（Unicode 直达焦点控件，不依赖输入法）。"""
    if code == 0x000D:
        return []   # \r 忽略（文本里的 \r\n 由 \n 产生一次回车）
    if code == 0x000A:
        vk = _VK_RETURN
        return [_key_input(vk=vk, scan=_vk_scan(vk)),
                _key_input(vk=vk, scan=_vk_scan(vk), flags=_KEYEVENTF_KEYUP)]
    if code == 0x0009:
        vk = _VK_TAB
        return [_key_input(vk=vk, scan=_vk_scan(vk)),
                _key_input(vk=vk, scan=_vk_scan(vk), flags=_KEYEVENTF_KEYUP)]
    return [_key_input(scan=code, flags=_KEYEVENTF_UNICODE),
            _key_input(scan=code, flags=_KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP)]


def _act_type_text(turn_id: str = "", text: str = "", interval: float = 0.0) -> dict:
    _require_windows()
    _check_cancel(turn_id)
    content = str(text or "")
    if not content:
        return {"ok": True, "typed": 0}
    delay_s = max(0.0, min(float(interval or 0), 0.5))
    typed = 0
    # UTF-16 码元逐个用 KEYEVENTF_UNICODE 输入：中文 / emoji 不依赖输入法，直达焦点控件
    units = content.encode("utf-16-le")
    codes = [units[i] | (units[i + 1] << 8) for i in range(0, len(units), 2)]
    if delay_s > 0:
        for code in codes:
            _check_cancel(turn_id)
            items = _char_inputs(code)
            if not items:
                continue
            _send_inputs(items)
            typed += 1
            time.sleep(delay_s)
        return {"ok": True, "typed": typed}
    # 默认零间隔：一次 SendInput 批量注入几十个字符（比逐字符单发快一个数量级）
    chunk: list = []
    chunk_chars = 0
    for code in codes:
        items = _char_inputs(code)
        if not items:
            continue
        chunk.extend(items)
        chunk_chars += 1
        if chunk_chars >= 48:
            _check_cancel(turn_id)
            _send_inputs(chunk)
            typed += chunk_chars
            chunk = []
            chunk_chars = 0
    if chunk:
        _check_cancel(turn_id)
        _send_inputs(chunk)
        typed += chunk_chars
    return {"ok": True, "typed": typed}


_KEY_ALIASES: dict[str, int] = {
    "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B,
    "tab": 0x09, "space": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
    "insert": 0x2D, "ins": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "menu": 0x12,
    "win": 0x5B, "meta": 0x5B, "cmd": 0x5B, "super": 0x5B,
    "capslock": 0x14, "caps": 0x14, "numlock": 0x90, "scrolllock": 0x91,
    "printscreen": 0x2C, "prtsc": 0x2C, "pause": 0x13, "apps": 0x5D,
    "plus": 0xBB, "minus": 0xBD, "comma": 0xBC, "period": 0xBE, "dot": 0xBE,
    "slash": 0xBF, "backslash": 0xDC, "semicolon": 0xBA, "quote": 0xDE,
    "leftbracket": 0xDB, "rightbracket": 0xDD, "grave": 0xC0,
}
for _idx in range(1, 25):
    _KEY_ALIASES[f"f{_idx}"] = 0x6F + _idx

# 需要带 EXTENDEDKEY 标志的键：方向键 / 编辑区六键 / Win 键 / NumLock 等
_EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,
                 0x2C, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0x90}


def _vk_of_name(name: str) -> int:
    key = str(name or "").strip().lower()
    if not key:
        raise RuntimeError("按键名不能为空")
    if key in _KEY_ALIASES:
        return _KEY_ALIASES[key]
    if len(key) == 1:
        ch = key.upper()
        if ch.isdigit() or "A" <= ch <= "Z":
            return ord(ch)
        res = int(_user32.VkKeyScanW(ch))
        if res != -1:
            return res & 0xFF
    raise RuntimeError(f"不认识的按键：{name}")


def _send_combo(vks: list[int]) -> None:
    for vk in vks:
        flags = _KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED_VKS else 0
        _send_input(_key_input(vk=vk, scan=_vk_scan(vk), flags=flags))
        time.sleep(0.012)
    for vk in reversed(vks):
        flags = _KEYEVENTF_KEYUP | (_KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED_VKS else 0)
        _send_input(_key_input(vk=vk, scan=_vk_scan(vk), flags=flags))
        time.sleep(0.012)


def _act_press_key(turn_id: str = "", key: str = "", repeat: int = 1) -> dict:
    _require_windows()
    _check_cancel(turn_id)
    parts = [p for p in str(key or "").replace(" ", "").split("+") if p]
    if not parts:
        raise RuntimeError("按键组合不能为空，例如 enter、ctrl+c、alt+f4")
    vks = [_vk_of_name(p) for p in parts]
    count = max(1, min(int(repeat or 1), 20))
    for i in range(count):
        _check_cancel(turn_id)
        _send_combo(vks)
        if i + 1 < count:
            time.sleep(0.05)
    return {"ok": True, "key": key, "repeat": count}


# ==================== 工具定义 ====================

_PURPOSE_PROP = {"type": "string", "description": PURPOSE_DESCRIPTION}
_WINDOW_PROP = {
    "type": "string",
    "description": ("目标窗口：窗口句柄 id（如 \"18351660\"）、标题关键词或应用名（如 chrome.exe）；"
                    "省略则取当前前台窗口"),
}
_OBSERVE_PROP = {
    "type": "boolean",
    "description": ("动作完成后是否自动返回最新屏幕截图，默认 true；一般无需传，"
                    "只有确定不需要看结果时才设 false"),
}

TOOL_LABELS: dict[str, str] = {
    "computer_use_list_windows": "查看窗口列表",
    "computer_use_list_apps": "查看运行中的应用",
    "computer_use_get_window_state": "查看窗口状态与截图",
    "computer_use_screenshot": "截取屏幕",
    "computer_use_activate_window": "激活窗口",
    "computer_use_click": "点击鼠标",
    "computer_use_move_mouse": "移动鼠标",
    "computer_use_drag": "拖拽鼠标",
    "computer_use_scroll": "滚动滚轮",
    "computer_use_type_text": "输入文本",
    "computer_use_press_key": "按下按键",
}

_TOOL_SPECS: list[dict] = [
    {
        "name": "computer_use_list_windows",
        "description": ("列出当前桌面上可见的顶层窗口（按前后层级排序）：窗口 id（句柄）、标题、"
                        "所属应用与进程路径、可见区域屏幕坐标、是否最小化。操作桌面之前先用它确认目标窗口。"),
        "schema": {"type": "object", "properties": {
            "filter": {"type": "string", "description": "按标题 / 应用名 / 进程路径关键词过滤，可省略"},
            "include_minimized": {"type": "boolean", "description": "是否包含已最小化的窗口，默认 true"},
            "limit": {"type": "integer", "description": "最多返回条数，默认 40"},
            "purpose": _PURPOSE_PROP,
        }},
        "read_only": True,
    },
    {
        "name": "computer_use_list_apps",
        "description": "列出当前正在运行且有可见窗口的应用（进程 exe、窗口数量、标题示例）。",
        "schema": {"type": "object", "properties": {"purpose": _PURPOSE_PROP}},
        "read_only": True,
    },
    {
        "name": "computer_use_get_window_state",
        "description": ("查看指定窗口的当前状态并返回窗口截图（默认包含截图，window 省略取当前前台窗口）。"
                        "截图叠加坐标网格，网格线上标注的数字就是屏幕绝对坐标，可直接传给"
                        " click/move_mouse/drag/scroll。"),
        "schema": {"type": "object", "properties": {
            "window": _WINDOW_PROP,
            "include_screenshot": {"type": "boolean", "description": "是否截图，默认 true"},
            "max_width": {"type": "integer", "description": "截图最大宽度（像素），默认 1400；<=0 不缩放"},
            "grid": {"type": "boolean", "description": "是否叠加坐标网格，默认 true"},
            "purpose": _PURPOSE_PROP,
        }},
        "read_only": True,
    },
    {
        "name": "computer_use_screenshot",
        "description": ("截取整个屏幕（多显示器为虚拟桌面全图）；传入 window 时只截该窗口。"
                        "截图叠加坐标网格并标注真实屏幕坐标；只读不亮屏顶提示。动作工具成功后已自动"
                        "返回截图，通常无需专门调它。"),
        "schema": {"type": "object", "properties": {
            "window": _WINDOW_PROP,
            "max_width": {"type": "integer", "description": "截图最大宽度（像素），默认 1600；<=0 不缩放"},
            "grid": {"type": "boolean", "description": "是否叠加坐标网格，默认 true"},
            "purpose": _PURPOSE_PROP,
        }},
        "read_only": True,
    },
    {
        "name": "computer_use_activate_window",
        "description": "把指定窗口恢复（最小化时）/显示并激活为前台窗口；成功后自动返回该窗口最新截图。之后对它点击或输入。",
        "schema": {"type": "object", "properties": {
            "window": _WINDOW_PROP,
            "observe": _OBSERVE_PROP,
            "purpose": _PURPOSE_PROP,
        }, "required": ["window"]},
        "read_only": False,
        "observe": True,
    },
    {
        "name": "computer_use_click",
        "description": ("在屏幕绝对坐标 (x, y) 点击鼠标（直接取截图网格线上标注的数字，多显示器为虚拟桌面坐标）。"
                        "成功后自动返回最新截图，直接看新截图确认结果。"),
        "schema": {"type": "object", "properties": {
            "x": {"type": "integer", "description": "横坐标（屏幕绝对像素，取截图网格数字）"},
            "y": {"type": "integer", "description": "纵坐标（屏幕绝对像素，取截图网格数字）"},
            "button": {"type": "string", "enum": ["left", "right", "middle"],
                       "description": "鼠标按键，默认 left"},
            "clicks": {"type": "integer", "description": "点击次数，默认 1；2 为双击"},
            "observe": _OBSERVE_PROP,
            "purpose": _PURPOSE_PROP,
        }, "required": ["x", "y"]},
        "read_only": False,
        "observe": True,
    },
    {
        "name": "computer_use_move_mouse",
        "description": "移动鼠标到屏幕绝对坐标 (x, y)（不点击、不截图）。一般用不到：click 会直接移过去再点。",
        "schema": {"type": "object", "properties": {
            "x": {"type": "integer", "description": "横坐标（屏幕绝对像素）"},
            "y": {"type": "integer", "description": "纵坐标（屏幕绝对像素）"},
            "purpose": _PURPOSE_PROP,
        }, "required": ["x", "y"]},
        "read_only": False,
    },
    {
        "name": "computer_use_drag",
        "description": ("按住鼠标从 (from_x, from_y) 拖到 (to_x, to_y)（屏幕绝对坐标，取截图网格数字）。"
                        "默认 0.25 秒瞬时到位；成功后自动返回最新截图。"),
        "schema": {"type": "object", "properties": {
            "from_x": {"type": "integer", "description": "起点横坐标（屏幕绝对像素）"},
            "from_y": {"type": "integer", "description": "起点纵坐标（屏幕绝对像素）"},
            "to_x": {"type": "integer", "description": "终点横坐标（屏幕绝对像素）"},
            "to_y": {"type": "integer", "description": "终点纵坐标（屏幕绝对像素）"},
            "button": {"type": "string", "enum": ["left", "right", "middle"],
                       "description": "鼠标按键，默认 left"},
            "duration": {"type": "number", "description": "拖拽时长（秒），默认 0.25；一般无需改"},
            "observe": _OBSERVE_PROP,
            "purpose": _PURPOSE_PROP,
        }, "required": ["from_x", "from_y", "to_x", "to_y"]},
        "read_only": False,
        "observe": True,
    },
    {
        "name": "computer_use_scroll",
        "description": ("在目标位置滚动滚轮。给 x/y（屏幕绝对坐标）在指定点滚动；省略 x/y 但传 window 时"
                        "在窗口中心滚动；都省略则在当前鼠标位置。成功后自动返回最新截图。"),
        "schema": {"type": "object", "properties": {
            "direction": {"type": "string", "enum": ["up", "down", "left", "right"],
                          "description": "滚动方向，默认 down"},
            "amount": {"type": "integer", "description": "滚动格数（每格 120 单位），默认 3"},
            "x": {"type": "integer", "description": "滚动点横坐标（屏幕绝对像素，可省略）"},
            "y": {"type": "integer", "description": "滚动点纵坐标（屏幕绝对像素，可省略）"},
            "window": _WINDOW_PROP,
            "observe": _OBSERVE_PROP,
            "purpose": _PURPOSE_PROP,
        }},
        "read_only": False,
        "observe": True,
    },
    {
        "name": "computer_use_type_text",
        "description": ("把一段文本一次性输入到当前键盘焦点控件（支持中文与 Unicode，不依赖输入法，"
                        "\\n 为回车）。输入前确保目标输入框已聚焦（可先 click）。成功后自动返回最新截图。"),
        "schema": {"type": "object", "properties": {
            "text": {"type": "string", "description": "要输入的文本（整段一次输入，越长越省时）"},
            "interval": {"type": "number", "description": "每个字符间隔秒数，默认 0（不间隔）"},
            "observe": _OBSERVE_PROP,
            "purpose": _PURPOSE_PROP,
        }, "required": ["text"]},
        "read_only": False,
        "observe": True,
    },
    {
        "name": "computer_use_press_key",
        "description": ("按下按键或组合键，如 enter、tab、esc、backspace、ctrl+c、ctrl+shift+t、"
                        "alt+f4、win+d、f5、ctrl+v；组合键用 + 连接。能用快捷键就不点鼠标。成功后自动返回最新截图。"),
        "schema": {"type": "object", "properties": {
            "key": {"type": "string", "description": "按键或组合键，例如 enter、ctrl+s、alt+tab"},
            "repeat": {"type": "integer", "description": "重复次数，默认 1"},
            "observe": _OBSERVE_PROP,
            "purpose": _PURPOSE_PROP,
        }, "required": ["key"]},
        "read_only": False,
        "observe": True,
    },
]

# 工具名 → 动作实现：测试可 monkeypatch 这里的条目，避免真实移动鼠标/点击
_ACTIONS: dict[str, Any] = {
    "computer_use_list_windows": _act_list_windows,
    "computer_use_list_apps": _act_list_apps,
    "computer_use_get_window_state": _act_get_window_state,
    "computer_use_screenshot": _act_screenshot,
    "computer_use_activate_window": _act_activate_window,
    "computer_use_click": _act_click,
    "computer_use_move_mouse": _act_move_mouse,
    "computer_use_drag": _act_drag,
    "computer_use_scroll": _act_scroll,
    "computer_use_type_text": _act_type_text,
    "computer_use_press_key": _act_press_key,
}

# 动作后自动观察的入口：单独放全局变量，测试可 monkeypatch 它验证自动截图链路
_OBSERVE_ACTION: Any = _act_observe

# 全局操作锁：同一时刻只允许一个桌面动作（含多轮/多参与者并发），避免鼠标互相打架
_op_lock = threading.Lock()


def _run_locked(turn_id: str, action: Any, kwargs: dict) -> dict:
    waited = 0.0
    while not _op_lock.acquire(timeout=0.1):
        _check_cancel(turn_id)
        waited += 0.1
        if waited >= 10.0:
            raise RuntimeError("桌面正被另一轮操作占用，请稍后重试")
    try:
        _check_cancel(turn_id)
        if action is None:
            raise RuntimeError("未知的电脑操控动作")
        return action(turn_id=turn_id, **kwargs) or {"ok": True}
    finally:
        _op_lock.release()


def _cancelled_chunk() -> ToolChunk:
    return ToolChunk(
        content=[TextBlock(text="操作已被用户按 ESC 取消：立刻停止电脑操控，把控制权交还用户，"
                                "不要重试同一动作。")],
        metadata={"state": "error", "cancelled": True},
    )


def _merge_observe(result: dict, obs: Any) -> Optional[str]:
    """把动作后自动观察到的截图元信息合入动作结果，返回图片 base64。"""
    if not isinstance(obs, dict):
        return None
    image = obs.pop("_imageB64", None)
    shot = obs.get("screenshot")
    if isinstance(shot, dict):
        result["screenshot"] = shot
    if obs.get("window"):
        result["observedWindow"] = obs["window"]
    if obs.get("screen"):
        result["observedScreen"] = obs["screen"]
    if obs.get("screenshotError"):
        result["observeError"] = obs["screenshotError"]
    return str(image) if image else None


class ComputerUseTool(ToolBase):
    """把单个电脑操控动作桥成 agentscope ToolBase（阻塞动作丢线程池执行）。"""

    is_concurrency_safe = False
    is_state_injected = False
    is_external_tool = False

    def __init__(self, spec: dict, turn_id: str):
        super().__init__()
        self.name = spec["name"]
        self.description = spec["description"]
        self.input_schema = spec["schema"]
        self.is_read_only = bool(spec.get("read_only"))
        self._observe = bool(spec.get("observe"))
        self._turn_id = turn_id

    async def check_permissions(self, tool_input, context):
        return PermissionDecision(behavior=PermissionBehavior.ALLOW,
                                  message="内置电脑操控工具（操控动作期间屏顶提示，ESC 可取消）")

    async def call(self, **kwargs):
        kwargs.pop("purpose", None)
        observe_req = kwargs.pop("observe", None)
        turn_id = self._turn_id
        # ESC 取消后本轮任何工具（含只读）都不再执行
        if turn_id and is_cancelled(turn_id):
            return _cancelled_chunk()
        label = TOOL_LABELS.get(self.name, self.name)
        mutating = not self.is_read_only
        if mutating:
            try:
                begin(turn_id, label)
            except ComputerUseCancelled:
                return _cancelled_chunk()
        action = _ACTIONS.get(self.name)
        try:
            result = await asyncio.to_thread(_run_locked, turn_id, action, kwargs)
        except ComputerUseCancelled:
            return _cancelled_chunk()
        except Exception as e:  # noqa: BLE001
            return ToolChunk(
                content=[TextBlock(text=f"电脑操控失败（{self.name}）：{e}")],
                metadata={"state": "error"},
            )
        finally:
            # 动作结束立刻撤掉「正在操作」提示：只有真正操控期间才显示，等模型不算
            if mutating:
                end_action(turn_id)
        if not isinstance(result, dict):
            result = {"ok": True}
        image_b64 = result.pop("_imageB64", None)
        # 动作+观察合一：动作成功后自动等界面稳定并回传最新截图（省一轮模型往返）。
        # 观察本身不 begin，不亮屏顶提示；被 ESC 取消则同样回取消块。
        want_observe = self._observe if observe_req is None else bool(observe_req)
        if mutating and self._observe and want_observe:
            obs_window = (kwargs.get("window")
                          if self.name == "computer_use_activate_window" else None)
            try:
                obs = await asyncio.to_thread(
                    _run_locked, turn_id, _OBSERVE_ACTION, {"window": obs_window})
            except ComputerUseCancelled:
                return _cancelled_chunk()
            except Exception as e:  # noqa: BLE001
                result["observeError"] = str(e)
            else:
                image_b64 = _merge_observe(result, obs) or image_b64
        blocks: list = [TextBlock(text=json.dumps(result, ensure_ascii=False))]
        if image_b64:
            blocks.append(DataBlock(source=Base64Source(data=str(image_b64),
                                                        media_type="image/png")))
        return ToolChunk(content=blocks, metadata={"state": "success"})


def build_tools(turn_id: str) -> list:
    """内置连接器挂载时展开的工具组；所有工具绑定到本轮 turn_id 以便状态/取消联动。"""
    return [ComputerUseTool(spec, turn_id) for spec in _TOOL_SPECS]


def tool_names() -> list[str]:
    return [spec["name"] for spec in _TOOL_SPECS]
