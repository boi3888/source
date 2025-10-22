import asyncio
import time
from typing import Any, Callable, Optional


class TTLCache:
    """A tiny async-friendly in-memory TTL cache.

    Methods are intentionally simple: get, set, get_or_set (async loader).
    """
    def __init__(self, default_ttl: int = 5):
        self._data: dict[str, tuple[float, Any]] = {}
        self._ttl = default_ttl
        self._lock = asyncio.Lock()

    async def get(self, key: str) -> Optional[Any]:
        async with self._lock:
            v = self._data.get(key)
            if not v:
                return None
            expires_at, val = v
            if expires_at < time.time():
                del self._data[key]
                return None
            return val

    async def set(self, key: str, value: Any, ttl: Optional[int] = None) -> None:
        ttl = ttl or self._ttl
        async with self._lock:
            self._data[key] = (time.time() + ttl, value)

    async def get_or_set(self, key: str, loader: Callable[[], Any], ttl: Optional[int] = None):
        """Return cached value or call loader() to produce and cache the value.

        If loader is a coroutine function it will be awaited.
        """
        val = await self.get(key)
        if val is not None:
            return val
        # load outside of lock to avoid deadlocks inside loader
        maybe_coro = loader()
        if asyncio.iscoroutine(maybe_coro):
            val = await maybe_coro
        else:
            val = maybe_coro
        await self.set(key, val, ttl=ttl)
        return val
