# -*- coding: utf-8 -*-
"""内置电脑操控（Computer Use）实机验证：真实桌面端 + 真实点击/拖拽 + 屏顶提示 + ESC 中断。

用法（Windows，真实桌面环境）：
    venv\\Scripts\\python.exe scripts\\computer_use_live_verify.py [--click X,Y]

流程（对齐「提示只在真正操控期间显示 + 最短可见时长」的语义）：
1. 若 17890 上已有健康的 DRAGON-AI sidecar（桌面端已运行）则直接复用；否则用独立
   user-data（user-data-cu-live）拉起真实 Electron（脚本结束时收掉自己起的进程树）；
2. 起本地 mock OpenAI 服务：第一回合返回 computer_use_click(界面空白点) 工具调用；
   第二回合先延迟 3.5 秒（模拟模型思考间隙）再返回 4 秒的 computer_use_drag；
   第三回合挂起（模拟模型长时间响应，验证取消把挂起请求一起掐断）；
3. 通过 sidecar HTTP API 注册模型、建会话，挂载内置「电脑操控」连接器发一句话；
4. 断言：真实点击生效（光标落到点击点、命中/前台窗口为 DRAGON-AI）；click 结束后
   活跃态保留最短可见时长（ACTION_MIN_SHOW_S）再撤掉，等模型的 3.5 秒间隙中段
   /computer-use/status 为 inactive、屏顶提示窗不显示；拖拽执行期间 status 为 active、
   Electron 屏顶弹出提示窗「DRAGON-AI正在操作，ESC取消」——提示窗开了内容保护
   （setContentProtection），截屏像素里看不到绿字，O1 按窗口标题枚举确认可见；
5. 用 SendInput 真实按 ESC：Electron 全局热键日志出现、在途拖拽被立即打断（光标没到
   终点、左键已松开）、本轮变 INTERRUPTED、状态回 inactive、屏顶提示窗隐藏。

注意：运行时会真实移动鼠标到 --click 指定的界面内空白点点击一次，再缓慢拖拽
100x60 像素（中途被 ESC 取消），并真实按一次 ESC。
截图输出到 ux-review-screenshots/CU-LIVE-*.png。
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
from ctypes import wintypes
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "runtime"))
from core import computer_use  # noqa: E402

from PIL import ImageChops, ImageGrab  # noqa: E402

LIVE_DIR = ROOT / "user-data-cu-live"
SHOTS_DIR = ROOT / "ux-review-screenshots"
BASE = "http://127.0.0.1:17890"
PORT = 17890
WINDOW_TITLE = "DRAGON-AI Desktop"
DEFAULT_CLICK = (520, 420)  # 首页空态主内容区左侧空白（不落在任何按钮/卡片上）
BAND_H = 260                # 屏顶提示所在的顶部条带高度（物理像素，覆盖 100%~200% 缩放）
ESC_TEXT = "DRAGON-AI正在操作，ESC取消"
OVERLAY_WINDOW_TITLE = "DRAGON-AI 正在操作"  # electron/main.ts 提示窗的窗口标题
DRAG_GAP_S = 3.5     # 「等模型」间隙：mock 延迟这么久才发下一个工具调用，期间不该显示提示
DRAG_SECONDS = 4.0   # 拖拽时长：提供足够长的「操控中」观察 / 截图 / ESC 窗口
DRAG_END_DX, DRAG_END_DY = 100, 60  # 拖拽终点相对起点的偏移（仍在窗口内空白处）

_CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _bind_user32():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.IsWindowVisible.argtypes = [wintypes.HWND]
    u.IsWindowVisible.restype = wintypes.BOOL
    u.WindowFromPoint.argtypes = [wintypes.POINT]
    u.WindowFromPoint.restype = wintypes.HWND
    u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    u.GetAncestor.restype = wintypes.HWND
    u.GetForegroundWindow.argtypes = []
    u.GetForegroundWindow.restype = wintypes.HWND
    u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    u.GetCursorPos.restype = wintypes.BOOL
    u.EnumWindows.argtypes = [_CB, wintypes.LPARAM]
    u.EnumWindows.restype = wintypes.BOOL
    u.GetSystemMetrics.argtypes = [ctypes.c_int]
    u.GetSystemMetrics.restype = ctypes.c_int
    return u


_U = _bind_user32()


# ==================== HTTP / 日志 / 进程辅助 ====================

def http_json(path: str, payload: dict | None = None, timeout: float = 15.0) -> dict:
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method="POST" if payload is not None else "GET",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def health_ok() -> bool:
    try:
        with urllib.request.urlopen(BASE + "/health", timeout=1.2) as resp:
            j = json.loads(resp.read().decode("utf-8"))
        return (j.get("data") or {}).get("status") == "ok"
    except Exception:  # noqa: BLE001
        return False


def port_busy() -> bool:
    with socket.socket() as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def status_of() -> dict:
    try:
        return http_json("/computer-use/status", timeout=3).get("data") or {}
    except Exception:  # noqa: BLE001
        return {}


def frames_of(turn_id: str) -> list[dict]:
    try:
        return http_json(f"/chat/{turn_id}/frames", timeout=5).get("data") or []
    except Exception:  # noqa: BLE001
        return []


def main_log_text() -> str:
    try:
        return (LIVE_DIR / "logs" / "main.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def turn_state(turn_id: str):
    con = sqlite3.connect(str(LIVE_DIR / "dragon_desktop.db"), timeout=3)
    try:
        return con.execute(
            "SELECT status, error FROM messages WHERE turn_id=? AND role='ASSISTANT'",
            (turn_id,)).fetchone()
    finally:
        con.close()


def wait_until(fn, timeout: float, interval: float = 0.1):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            last = fn()
        except Exception:  # noqa: BLE001
            last = None
        if last:
            return last
        time.sleep(interval)
    return last


def _venv_healthy() -> bool:
    py = LIVE_DIR / "runtime" / "python-venv" / "Scripts" / "python.exe"
    if not py.exists():
        return True  # 不存在也可以：bootstrap 会走随包 Python（current-python）
    try:
        r = subprocess.run([str(py), "-c", "import fastapi, agentscope, uvicorn, "
                            "uvicorn.protocols.websockets.auto"],
                           capture_output=True, timeout=60)
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def ensure_runtime():
    """返回 (attached, electron_proc)。已有健康 sidecar 直接复用，否则自己拉起 Electron。"""
    if port_busy() and health_ok():
        print("[0] 检测到已运行的 DRAGON-AI sidecar（17890/health ok），直接复用（结束时不关闭它）")
        return True, None
    if port_busy():
        raise RuntimeError("17890 被占用但不是健康的 DRAGON-AI sidecar，请先处理掉占用进程")
    LIVE_DIR.mkdir(parents=True, exist_ok=True)
    dbp = LIVE_DIR / "dragon_desktop.db"
    if not dbp.exists():
        # 空库占位：Electron 的 migrateLegacyUserData 见目标库已存在就不会把真实 user-data 搬进来
        dbp.write_bytes(b"")
    if not _venv_healthy():
        stale = LIVE_DIR / "runtime" / f"python-venv.stale-{int(time.time())}"
        (LIVE_DIR / "runtime" / "python-venv").rename(stale)
        print(f"[0] 检测到不完整的 runtime venv，已改名移开：{stale.name}")
    env = os.environ.copy()
    env["DRAGON_USER_DATA"] = str(LIVE_DIR)
    for k in ("DRAGON_PYTHON", "DRAGON_RENDERER_URL", "DRAGON_HARNESS_PORT", "ELECTRON_RUN_AS_NODE"):
        env.pop(k, None)
    exe = ROOT / "node_modules" / "electron" / "dist" / "electron.exe"
    log = open(LIVE_DIR / "electron-console.log", "ab")
    proc = subprocess.Popen([str(exe), str(ROOT)], cwd=str(ROOT), env=env,
                            stdout=log, stderr=subprocess.STDOUT)
    end = time.time() + 120
    while time.time() < end:
        if proc.poll() is not None:
            raise RuntimeError(f"Electron 提前退出 code={proc.returncode}，详见 {LIVE_DIR / 'logs' / 'main.log'}")
        if health_ok() and "本地运行时已就绪" in main_log_text():
            print("[0] 已拉起真实 Electron 桌面端，sidecar /health ok")
            return False, proc
        time.sleep(0.5)
    raise RuntimeError("等待 sidecar /health 超时")


# ==================== 窗口 / 坐标 / 截图 ====================

def class_of(hwnd: int) -> str:
    b = ctypes.create_unicode_buffer(128)
    _U.GetClassNameW(hwnd, b, 128)
    return b.value


def root_of(hwnd: int) -> int:
    return int(_U.GetAncestor(hwnd, 2) or hwnd)


def foreground_root() -> int:
    return root_of(int(_U.GetForegroundWindow() or 0))


def cursor_pos() -> tuple[int, int]:
    pt = wintypes.POINT()
    _U.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def find_window(title: str, timeout: float = 20.0) -> dict | None:
    end = time.time() + timeout
    while time.time() < end:
        hits: list[dict] = []

        def cb(h, _l):
            if _U.IsWindowVisible(h):
                t = ctypes.create_unicode_buffer(160)
                _U.GetWindowTextW(h, t, 160)
                if t.value == title:
                    hits.append({"hwnd": int(h)})
            return True

        _U.EnumWindows(_CB(cb), 0)
        if hits:
            return hits[0]
        time.sleep(0.3)
    return None


def bring_to_front(hwnd: int) -> bool:
    """把 DRAGON-AI 主窗口带到前台：被 IDE 等最大化窗口遮挡时 WindowFromPoint 会命中对方。"""
    try:
        computer_use._user32.ShowWindow(hwnd, 9)  # SW_RESTORE：恢复最小化/原尺寸
    except Exception:  # noqa: BLE001
        pass
    try:
        computer_use._focus_window(hwnd)
    except Exception:  # noqa: BLE001
        pass
    end = time.time() + 3.0
    while time.time() < end:
        if foreground_root() == hwnd:
            return True
        time.sleep(0.15)
    return False


def window_hit_root(x: int, y: int) -> int:
    hwnd = int(_U.WindowFromPoint(wintypes.POINT(int(x), int(y))) or 0)
    return root_of(hwnd)


def screen_size() -> tuple[int, int]:
    return int(_U.GetSystemMetrics(0)), int(_U.GetSystemMetrics(1))


def grab_band(w: int):
    return ImageGrab.grab(bbox=(0, 0, int(w), BAND_H)).convert("RGB")


def green_count(img, step: int = 2) -> int:
    """统计偏 #22c55e 的绿色像素（步长采样），提示文案与呼吸圆点都是这个色系。"""
    px = img.load()
    w, h = img.size
    n = 0
    for y in range(0, h, step):
        for x in range(0, w, step):
            r, g, b = px[x, y]
            if g >= 120 and g - r >= 40 and g - b >= 30:
                n += 1
    return n


def diff_pixels(a, b) -> int:
    hist = ImageChops.difference(a, b).convert("L").histogram()
    return sum(hist[31:])


# ==================== mock OpenAI 服务 ====================

class MockState:
    def __init__(self, click: tuple[int, int]) -> None:
        self.lock = threading.Lock()
        self.click = click
        self.round1_count = 0
        self.round1_tools: list[str] = []
        # 第 2 次请求（click 已结束）：先延迟 DRAG_GAP_S 模拟模型思考间隙，再返回拖拽动作
        self.gap_started_at: float | None = None
        self.gap_finished_at: float | None = None
        self.drag_sent = False
        # 第 3 次请求（拖拽被 ESC 取消后）：挂起，验证轮次中断把挂起请求掐断
        self.round3_requests = 0
        self.round3_started: float | None = None
        self.round3_aborted_at: float | None = None
        self.round3_finished_at: float | None = None


class MockHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # 静音
        return

    # ---- SSE 基础 ----
    def _sse_head(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def _sse(self, payload) -> None:
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        self.wfile.write(("data: " + text + "\n\n").encode("utf-8"))
        self.wfile.flush()

    @staticmethod
    def _chunk(delta: dict | None = None, finish: str | None = None,
               usage: dict | None = None) -> dict:
        obj = {"id": "chatcmpl-cu-live", "object": "chat.completion.chunk",
               "created": int(time.time()), "model": "cu-live-mock",
               "choices": [] if usage else [
                   {"index": 0, "delta": delta or {}, "finish_reason": finish}]}
        if usage:
            obj["usage"] = usage
        return obj

    # ---- 两回合 ----
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:  # noqa: BLE001
            body = {}
        st: MockState = self.server.state  # type: ignore[attr-defined]
        msgs = body.get("messages") or []
        has_tool_result = any(isinstance(m, dict) and m.get("role") == "tool" for m in msgs)
        if not has_tool_result:
            names: list[str] = []
            for t in body.get("tools") or []:
                fn = (t or {}).get("function") or {}
                if fn.get("name"):
                    names.append(str(fn["name"]))
            with st.lock:
                st.round1_count += 1
                st.round1_tools = names
            self._send_click_call(st.click)
            return
        with st.lock:
            send_drag = not st.drag_sent
            if send_drag and st.gap_started_at is None:
                st.gap_started_at = time.time()
        if send_drag:
            # 模拟模型思考/输出：延迟期间没有任何工具在跑，/computer-use/status 必须保持 inactive
            time.sleep(DRAG_GAP_S)
            with st.lock:
                st.drag_sent = True
                st.gap_finished_at = time.time()
            self._send_drag_call(st.click)
            return
        with st.lock:
            st.round3_requests += 1
            if st.round3_started is None:
                st.round3_started = time.time()
        self._hold(st)

    def _send_click_call(self, click: tuple[int, int]) -> None:
        args = json.dumps({"x": int(click[0]), "y": int(click[1]),
                           "purpose": "点击 DRAGON-AI 界面空白处（电脑操控实机验证）"},
                          ensure_ascii=False)
        try:
            self._sse_head()
            self._sse(self._chunk({"role": "assistant", "content": None, "tool_calls": [{
                "index": 0, "id": "call_cu_live_click", "type": "function",
                "function": {"name": "computer_use_click", "arguments": args}}]}))
            self._sse(self._chunk(finish="tool_calls"))
            self._sse(self._chunk(usage={"prompt_tokens": 128, "completion_tokens": 24,
                                         "total_tokens": 152}))
            self._sse("[DONE]")
        except OSError:
            return

    def _send_drag_call(self, click: tuple[int, int]) -> None:
        args = json.dumps({
            "from_x": int(click[0]), "from_y": int(click[1]),
            "to_x": int(click[0]) + DRAG_END_DX, "to_y": int(click[1]) + DRAG_END_DY,
            "duration": DRAG_SECONDS,
            "purpose": "在界面空白处缓慢拖拽 4 秒（电脑操控实机验证）",
        }, ensure_ascii=False)
        try:
            self._sse_head()
            self._sse(self._chunk({"role": "assistant", "content": None, "tool_calls": [{
                "index": 0, "id": "call_cu_live_drag", "type": "function",
                "function": {"name": "computer_use_drag", "arguments": args}}]}))
            self._sse(self._chunk(finish="tool_calls"))
            self._sse(self._chunk(usage={"prompt_tokens": 256, "completion_tokens": 28,
                                         "total_tokens": 284}))
            self._sse("[DONE]")
        except OSError:
            return

    def _hold(self, st: MockState) -> None:
        """第三回合故意挂起：发 SSE 心跳探测客户端断开（ESC 取消会把模型请求一起掐掉）。"""
        started = time.time()
        aborted = None
        try:
            self._sse_head()
            while time.time() - started < 75.0:
                self.wfile.write(b": keep-alive\n\n")
                self.wfile.flush()
                time.sleep(0.2)
        except OSError:
            aborted = time.time()
        with st.lock:
            if aborted is not None:
                st.round3_aborted_at = aborted
            else:
                st.round3_finished_at = time.time()
        if aborted is None:
            # 75 秒仍未被取消（说明 ESC 没生效）：正常收尾，让轮次 COMPLETED，验证判失败
            try:
                self._sse(self._chunk({"role": "assistant", "content": "拖拽完成。"}))
                self._sse(self._chunk(finish="stop"))
                self._sse("[DONE]")
            except OSError:
                pass


def start_mock(click: tuple[int, int]):
    state = MockState(click)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
    srv.daemon_threads = True
    srv.state = state  # type: ignore[attr-defined]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, state


# ==================== 主流程 ====================

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--click", default=",".join(map(str, DEFAULT_CLICK)),
                    help="被 computer_use_click 点击的屏幕坐标 x,y（须在 DRAGON-AI 窗口内空白处）")
    args = ap.parse_args()
    click_x, click_y = (int(v) for v in args.click.split(",", 1))

    ok: list[bool] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        ok.append(bool(cond))
        print(("PASS " if cond else "FAIL ") + name + ((" | " + detail) if detail else ""))

    computer_use._ensure_dpi_aware()
    SHOTS_DIR.mkdir(parents=True, exist_ok=True)

    electron_proc = None
    mock_srv = None
    try:
        attached, electron_proc = ensure_runtime()
        st = status_of()

        # ---------- 1. 内置连接器 ----------
        conns = (http_json("/connectors").get("data") or {}).get("items") or []
        builtin = next((c for c in conns if c.get("source") == "builtin"), None)
        check("E1 内置「电脑操控」连接器存在且已启用",
              bool(builtin) and builtin.get("name") == "电脑操控" and bool(builtin.get("status")),
              str(builtin and {k: builtin.get(k) for k in ("id", "name", "type", "status", "source")}))
        if not builtin:
            raise RuntimeError("找不到内置电脑操控连接器")
        bid = int(builtin["id"])
        check("E2 初始 /computer-use/status 为 inactive", st.get("active") is False, str(st))

        # ---------- 2. 窗口与点击点 ----------
        win = find_window(WINDOW_TITLE, timeout=20)
        check("E3 找到 DRAGON-AI Desktop 主窗口", bool(win), str(win))
        if not win:
            raise RuntimeError("找不到 DRAGON-AI Desktop 窗口（界面可能未显示）")
        ewin = int(win["hwnd"])
        brought = bring_to_front(ewin)
        check("E3b DRAGON-AI 窗口已带到前台（避免被 IDE 等窗口遮挡）", brought,
              f"fg={foreground_root()}({class_of(foreground_root())})")
        hit_root = window_hit_root(click_x, click_y)
        check(f"E4 点击点 ({click_x},{click_y}) 落在 DRAGON-AI 窗口内",
              hit_root == ewin, f"hit_root={hit_root} class={class_of(hit_root)}")
        if hit_root != ewin:
            raise RuntimeError("点击点不在 DRAGON-AI 窗口内，请用 --click 指定窗口内空白点")

        w, h = screen_size()
        base_band = grab_band(w)
        base_green = green_count(base_band)
        cursor_before = cursor_pos()
        fg_before = foreground_root()
        print(f"[1] 屏幕 {w}x{h}；点击前光标={cursor_before} 前台hwnd={fg_before}({class_of(fg_before)})；"
              f"基线绿色像素={base_green}")

        # ---------- 3. mock 模型 + 会话 ----------
        mock_srv, mstate = start_mock((click_x, click_y))
        mock_port = mock_srv.server_address[1]
        mid = http_json("/models", {
            "name": "CU-LIVE-Mock", "provider": "openai", "modelName": "cu-live-mock",
            "baseUrl": f"http://127.0.0.1:{mock_port}/v1", "apiKey": "sk-cu-live",
            "supportsFunctionCall": True, "status": True,
        }).get("data", {}).get("id")
        sid = http_json("/session", {"title": "电脑操控实机验证"}).get("data", {}).get("id")
        check("E5 注册 mock 模型并创建会话", bool(mid) and bool(sid), f"modelId={mid} sessionId={sid}")

        # ---------- 4. 挂载「电脑操控」发消息 ----------
        chat = http_json("/chat", {
            "sessionId": sid, "message": "请点击界面空白处一次，验证电脑操控。",
            "orchMode": "single", "orchConfigId": 0, "modelId": mid,
            "mounts": {"mcpIds": [bid]},
        })
        turn_id = (chat.get("data") or {}).get("turnId")
        check("T1 POST /chat 挂载内置「电脑操控」并创建轮次",
              chat.get("code") == 200 and bool(turn_id), f"turnId={turn_id}")

        # 第一回合模型请求确实带上了 computer_use_click 工具
        wait_until(lambda: mstate.round1_count >= 1, 20, 0.1)
        check("T2 模型请求的工具清单包含 computer_use_click（挂载展开成功）",
              mstate.round1_count >= 1 and "computer_use_click" in mstate.round1_tools,
              f"tools={len(mstate.round1_tools)} has_click={'computer_use_click' in mstate.round1_tools}")

        # 等真实点击完成的工具帧
        click_frame = wait_until(
            lambda: next((f for f in frames_of(turn_id)
                          if f.get("type") == "tool.result.completed"
                          and f.get("tool") == "computer_use_click"), None),
            25, 0.15)
        check("T3 真实执行 computer_use_click 并成功入帧",
              bool(click_frame) and click_frame.get("state") == "success",
              str(click_frame and {k: click_frame.get(k) for k in ("tool", "state", "durationMs", "resultPreview")}))

        # 点击生效证据：光标移到点击点、命中/前台窗口仍是 DRAGON-AI
        time.sleep(0.3)
        cursor_after = cursor_pos()
        fg_after = foreground_root()
        hit_after = window_hit_root(click_x, click_y)
        check("T4 点击真实生效（光标落到点击点，命中与前台窗口为 DRAGON-AI Desktop）",
              cursor_after == (click_x, click_y) and fg_after == ewin and hit_after == ewin,
              f"cursor={cursor_after} fg={fg_after}({class_of(fg_after)}) hit={hit_after} ewin={ewin}")

        # ---------- 4. 动作结束 → 立即不在操控：等模型间隙（mock 延迟 3.5s 才发拖拽） ----------
        gap_snap = {}
        end = time.time() + 6
        while time.time() < end:
            gap_snap = status_of()
            in_gap = (mstate.gap_started_at is not None
                      and (mstate.gap_finished_at is None or time.time() < mstate.gap_finished_at))
            if gap_snap.get("active") is False and (gap_snap.get("turnIds") or []) == [] and in_gap:
                break
            time.sleep(0.1)
        in_gap = (mstate.gap_started_at is not None
                  and (mstate.gap_finished_at is None or time.time() < mstate.gap_finished_at))
        check("T5 动作结束保留最短可见时长后撤掉活跃态（等模型间隙中段 inactive）",
              gap_snap.get("active") is False and (gap_snap.get("turnIds") or []) == [] and in_gap,
              f"snap={gap_snap} in_gap={in_gap}")

        time.sleep(0.9)  # Electron 300ms 轮询 + 隐藏
        band_gap = grab_band(w)
        green_gap = green_count(band_gap)
        ImageGrab.grab(bbox=(0, 0, w, h)).convert("RGB").save(
            SHOTS_DIR / "CU-LIVE-01-等模型间隙-提示不显示.png")
        check("T6 等模型间隙屏顶不显示提示（提示窗不可见且绿色像素≈基线）",
              find_window(OVERLAY_WINDOW_TITLE, timeout=0.2) is None
              and green_gap <= base_green + 30, f"green {base_green}->{green_gap}")

        # ---------- 5. 拖拽动作期间：提示出现 ----------
        drag_snap = wait_until(
            lambda: (lambda s: s if s.get("active") and s.get("action") == "拖拽鼠标" else None)(status_of()),
            15, 0.1)
        check("T7 拖拽执行期间 /computer-use/status 为 active 且文案/动作/轮次正确",
              bool(drag_snap) and drag_snap.get("text") == ESC_TEXT
              and turn_id in (drag_snap.get("turnIds") or []),
              str(drag_snap))

        time.sleep(0.9)  # Electron 300ms 轮询 + 显示
        band = grab_band(w)
        green_now = green_count(band)
        changed = diff_pixels(band, base_band)
        full = ImageGrab.grab(bbox=(0, 0, w, h)).convert("RGB")
        full.save(SHOTS_DIR / "CU-LIVE-02-拖拽动作中-屏顶绿色大字.png")
        band.save(SHOTS_DIR / "CU-LIVE-02b-屏顶提示特写.png")
        check("O1 屏顶出现悬浮提示窗：窗口按标题枚举可见（内容保护下截屏看不到绿字）",
              find_window(OVERLAY_WINDOW_TITLE, timeout=1.5) is not None,
              f"green {base_green}->{green_now} (+{green_now - base_green}) changed={changed}")
        check("O1b 内容保护生效：提示窗不会出现在截屏里（绿色像素未出现提示条量级的增长）",
              green_now - base_green < 80,
              f"green {base_green}->{green_now} (+{green_now - base_green})")
        check("O2 ESC 全局热键注册成功（main.log 无注册失败）",
              "ESC 全局热键注册失败" not in main_log_text() and "ESC 热键注册异常" not in main_log_text())

        # ---------- 6. 真实按 ESC ----------
        t_esc = time.time()
        computer_use._send_combo([computer_use._vk_of_name("esc")])
        print(f"[2] 已发送真实 ESC 按键 t={t_esc:.3f}")

        row = wait_until(lambda: (lambda r: r if r and r[0] in ("COMPLETED", "FAILED", "INTERRUPTED") else None)(
            turn_state(turn_id)), 8, 0.05)
        t_term = time.time()
        status_val = row[0] if row else "?"
        error_val = row[1] if row else "?"
        check("S1 按 ESC 后本轮立即进入 INTERRUPTED（error=本轮已中断）",
              bool(row) and status_val == "INTERRUPTED" and error_val == "本轮已中断",
              f"status={status_val} err={error_val} 用时={t_term - t_esc:.2f}s")
        check("S2 中断响应及时（ESC -> INTERRUPTED ≤ 4s）", t_term - t_esc <= 4.0,
              f"{t_term - t_esc:.2f}s")

        # Electron 主进程侧的 ESC 热键日志（证明取消是 ESC 全局热键触发的）
        esc_line = None
        esc_ts = None
        end = time.time() + 3
        while time.time() < end and esc_line is None:
            for line in main_log_text().splitlines():
                if "[computer-use] 用户按下 ESC" not in line:
                    continue
                m = re.match(r"\[(\d{4}-\d{2}-\d{2}T[\d:.]+Z)\]", line)
                try:
                    ts = datetime.fromisoformat(m.group(1).replace("Z", "+00:00")).timestamp() if m else None
                except ValueError:
                    ts = None
                if ts is None or ts >= t_esc - 1.5:
                    esc_line = line.strip()
                    esc_ts = ts
                    break
            time.sleep(0.1)
        check("S3 Electron 主进程捕获 ESC 全局热键并触发取消（main.log 记录）",
              esc_line is not None and esc_ts is not None and -0.2 <= (esc_ts - t_esc) <= 2.5,
              f"日志偏差={None if esc_ts is None else round(esc_ts - t_esc, 3)}s | {(esc_line or '')[-70:]}")

        # ESC 立即打断在途拖拽：正常跑满 4 秒光标会到终点；被取消则停在半路且左键已松开
        drag_end = (click_x + DRAG_END_DX, click_y + DRAG_END_DY)
        wait_until(lambda: not (ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000), 2.0, 0.05)
        cur_after_esc = cursor_pos()
        lbtn_down = bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)
        round3 = (f"round3_started={mstate.round3_started is not None} "
                  f"aborted_after={None if mstate.round3_aborted_at is None else round(mstate.round3_aborted_at - t_esc, 2)}s")
        check("S4 ESC 立即打断在途拖拽（光标未到终点且左键已松开）",
              cur_after_esc != drag_end and not lbtn_down,
              f"cursor={cur_after_esc} 终点={drag_end} 左键按下={lbtn_down} {round3}")

        # 终态帧
        interrupted_frame = wait_until(
            lambda: next((f for f in frames_of(turn_id) if f.get("type") == "turn.interrupted"), None),
            3, 0.1)
        check("S5 轮次带 turn.interrupted 终态帧", bool(interrupted_frame))

        # 状态回 inactive
        inactive = wait_until(lambda: (lambda s: s if s.get("active") is False else None)(status_of()), 4, 0.1)
        check("S6 取消后 /computer-use/status 回到 inactive", bool(inactive), str(status_of()))

        # 屏顶提示消失
        time.sleep(1.0)
        band_after = grab_band(w)
        green_after = green_count(band_after)
        full_after = ImageGrab.grab(bbox=(0, 0, w, h)).convert("RGB")
        full_after.save(SHOTS_DIR / "CU-LIVE-03-ESC取消后-屏顶提示消失.png")
        check("S7 屏顶悬浮提示已隐藏（提示窗不可见且绿色像素回落至基线附近）",
              find_window(OVERLAY_WINDOW_TITLE, timeout=0.2) is None
              and green_after <= base_green + 30,
              f"green {green_now}->{green_after} (基线 {base_green})")

        print("\n证据文件：")
        for name in ("CU-LIVE-01-等模型间隙-提示不显示.png",
                     "CU-LIVE-02-拖拽动作中-屏顶绿色大字.png",
                     "CU-LIVE-02b-屏顶提示特写.png",
                     "CU-LIVE-03-ESC取消后-屏顶提示消失.png"):
            p = SHOTS_DIR / name
            print(("  OK " if p.exists() else "  缺 ") + str(p))
        print(f"模式：{'attach（复用已运行桌面端）' if attached else 'spawn（脚本自行启动桌面端）'}")
    finally:
        if mock_srv is not None:
            try:
                mock_srv.shutdown()
                mock_srv.server_close()
            except Exception:  # noqa: BLE001
                pass
        if electron_proc is not None and electron_proc.poll() is None:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(electron_proc.pid)],
                           capture_output=True)
            end = time.time() + 10
            while time.time() < end and port_busy():
                time.sleep(0.25)
            print("[9] 已收掉本次拉起的 Electron 进程树")

    print(f"\nRESULT: {sum(ok)} / {len(ok)} passed")
    sys.exit(0 if all(ok) else 1)


if __name__ == "__main__":
    main()
