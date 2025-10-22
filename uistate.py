# src/services/uistate.py
from __future__ import annotations
import asyncio
from typing import Optional

class UIState:
    """Quản lý UI theo user:
    - menu_msg: id tin nhắn menu hiện tại
    - stack: ngăn xếp tên màn hình để hỗ trợ nút Quay lại
    """
    def __init__(self):
        self._menu_msg: dict[int, int] = {}
        self._stack: dict[int, list[str]] = {}
        self._lock = asyncio.Lock()

    # Menu message id
    async def get_menu_id(self, user_id: int) -> Optional[int]:
        async with self._lock:
            return self._menu_msg.get(user_id)

    async def set_menu_id(self, user_id: int, msg_id: int) -> None:
        async with self._lock:
            self._menu_msg[user_id] = msg_id

    # Screen stack
    async def push(self, user_id: int, screen: str) -> None:
        async with self._lock:
            lst = self._stack.setdefault(user_id, [])
            # Avoid pushing the same screen twice in a row; this prevents needing
            # to press Back multiple times when the same view is pushed repeatedly.
            if lst and lst[-1] == screen:
                return
            lst.append(screen)

    async def pop(self, user_id: int) -> Optional[str]:
        async with self._lock:
            lst = self._stack.get(user_id)
            if not lst:
                return None
            return lst.pop()

    async def clear(self, user_id: int) -> None:
        async with self._lock:
            self._menu_msg.pop(user_id, None)
            self._stack.pop(user_id, None)

    async def clear_stack(self, user_id: int) -> None:
        """Clear only the navigation stack, keep current menu message id."""
        async with self._lock:
            if user_id in self._stack:
                self._stack[user_id].clear()
