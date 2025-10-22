# src/bot/nav.py
from __future__ import annotations
import asyncio
from typing import Callable, Dict, List, Tuple, Any

# Kiểu hàm renderer: nhận deps (vd. inv) -> trả (text, keyboard)
Renderer = Callable[..., Tuple[str, Any]]

class NavStack:
    def __init__(self):
        self._s: Dict[int, List[Renderer]] = {}
        self._lock = asyncio.Lock()

    async def reset(self, uid: int, renderer: Renderer):
        async with self._lock:
            self._s[uid] = [renderer]

    async def push(self, uid: int, renderer: Renderer):
        async with self._lock:
            self._s.setdefault(uid, []).append(renderer)

    async def back(self, uid: int) -> Renderer | None:
        async with self._lock:
            stack = self._s.get(uid)
            if not stack:
                return None
            if len(stack) > 1:
                stack.pop()         # bỏ màn hiện tại
                return stack[-1]    # màn trước đó
            return stack[-1]        # đã ở gốc

    async def current(self, uid: int) -> Renderer | None:
        async with self._lock:
            st = self._s.get(uid)
            return st[-1] if st else None
