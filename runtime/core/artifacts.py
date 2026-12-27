# -*- coding: utf-8 -*-
"""轮次内产出文件实时发现：文件一边写、前端一边看到预览。

对齐 WorkBuddy 的 artifact created/updated 事件 + FileWatchService：
- 桌面端智能体通过 Write / Edit / Bash 重定向 / Python 脚本把文件落到工作区；
  如果只在轮末 present_output 才登记，用户要等整轮结束才能看到预览。
- 这里在轮初拷一份工作区快照（忽略技能库、记忆库、tmp、附件、依赖目录等），
  轮中每 350ms 扫一遍，新建或改写的文件立刻登记并推累积的 turn.artifacts 帧；
- 预览页打开后的「内容级」实时刷新由 /workspace/watch SSE 负责，这里只负责
  发现文件（避免在 turn 帧里重复传正文，长文件会把 SSE 撑爆）。
"""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Awaitable, Callable

log = logging.getLogger("dragon.desktop.artifacts")

POLL_INTERVAL = 0.35
# 这些目录不是「交付物」：技能仓库/长期记忆/临时目录/用户上传附件/依赖目录
IGNORED_DIRS = {
    "skills", "Memory", "tmp", "attachments", ".venv", "venv",
    "node_modules", "__pycache__", ".git", ".idea", ".pytest_cache",
}
IGNORED_SUFFIXES = {".pyc", ".pyo", ".tmp", ".part", ".swp", ".lock", ".crdownload"}
IGNORED_NAMES = {"Thumbs.db", "desktop.ini", ".DS_Store"}
# 单轮自动发现的产出文件上限：够覆盖常见多文件交付，又不至于把临时脚本全弹出来
MAX_DISCOVERED = 30


def _walk_files(root: Path):
    """遍历工作区文件（跳过忽略目录与隐藏目录），返回 DirEntry 迭代。"""
    stack = [root]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if (entry.name in IGNORED_DIRS
                                    or entry.name.startswith(".")):
                                continue
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            yield entry
                    except OSError:
                        continue
        except OSError:
            continue


def snapshot_workspace(root: str | Path) -> dict[str, tuple[int, int]]:
    """工作区当前文件签名表：绝对路径 → (mtime_ns, size)。"""
    base = Path(root).resolve()
    snap: dict[str, tuple[int, int]] = {}
    for entry in _walk_files(base):
        name = entry.name
        if name in IGNORED_NAMES or name.startswith(".") or name.startswith("~$"):
            continue
        if Path(name).suffix.lower() in IGNORED_SUFFIXES:
            continue
        try:
            st = entry.stat(follow_symlinks=False)
            key = str(Path(entry.path).resolve())
            snap[key] = (st.st_mtime_ns, st.st_size)
        except OSError:
            continue
    return snap


class WorkspaceArtifactWatcher:
    """轮次工作区文件监视器：发现新文件/改动文件后回调一次。"""

    def __init__(self, root: str | Path, max_discovered: int = MAX_DISCOVERED):
        self.root = Path(root).resolve()
        self.max_discovered = max_discovered
        # 轮初基线：已存在且未改动的文件不算本轮产出
        self._known: dict[str, tuple[int, int]] = snapshot_workspace(self.root)
        self._emitted: set[str] = set()
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._on_files: Callable[[list[str]], Awaitable[None]] | None = None

    def start(self, on_files: Callable[[list[str]], Awaitable[None]]) -> None:
        self._on_files = on_files
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="dragon-artifact-watch")

    async def stop(self) -> None:
        self._stop_event.set()
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    def scan(self) -> list[str]:
        """扫一遍工作区，返回本次新发现的文件（绝对路径，按修改时间排序）。"""
        found: list[tuple[int, str]] = []
        current: dict[str, tuple[int, int]] = {}
        for entry in _walk_files(self.root):
            name = entry.name
            if name in IGNORED_NAMES or name.startswith(".") or name.startswith("~$"):
                continue
            if Path(name).suffix.lower() in IGNORED_SUFFIXES:
                continue
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            key = str(Path(entry.path).resolve())
            sig = (st.st_mtime_ns, st.st_size)
            current[key] = sig
            if key in self._emitted:
                self._known[key] = sig
                continue
            prev = self._known.get(key)
            if prev is not None and prev == sig:
                continue
            if sig[1] <= 0:
                # 刚创建还没写内容（或刚被清空）：等下一次轮询，避免预览空白闪烁
                self._known[key] = sig
                continue
            self._known[key] = sig
            if len(self._emitted) >= self.max_discovered:
                continue
            self._emitted.add(key)
            found.append((sig[0], key))
        # 被删除的基线文件从 known 移除（重新出现时按新文件对待）
        for key in list(self._known):
            if key not in current and key not in self._emitted:
                self._known.pop(key, None)
        found.sort(key=lambda x: (x[0], x[1]))
        return [p for _, p in found]

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.sleep(POLL_INTERVAL)
                # 扫盘是同步文件系统 IO：丢到线程池，工作区大/网络盘时不阻塞事件循环
                files = await asyncio.to_thread(self.scan)
                if files and self._on_files is not None:
                    await self._on_files(files)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001  监视失败不能把整轮打断
                log.exception("artifact watcher poll failed")


def merge_present_artifacts(existing: list[dict], cleaned: list[dict]) -> list[dict]:
    """把 present_output 的正式清单与自动发现的产出合并。

    - present_output 的顺序优先（模型认定的主次关系在最前）；
    - 同一个路径用正式条目覆盖自动发现条目（补上 description/name）；
    - 自动发现但不在正式清单里的文件保留在末尾，不丢用户已经看到的东西。
    """
    by_path = {a["path"]: a for a in existing}
    merged: list[dict] = []
    seen: set[str] = set()
    for item in cleaned:
        path = item["path"]
        if path in seen:
            continue
        seen.add(path)
        prev = by_path.get(path) or {}
        row = {**prev, **{k: v for k, v in item.items() if v not in ("", None)}}
        row["path"] = path
        merged.append(row)
    for a in existing:
        path = a.get("path")
        if not path or path in seen:
            continue
        seen.add(path)
        merged.append(a)
    return merged
