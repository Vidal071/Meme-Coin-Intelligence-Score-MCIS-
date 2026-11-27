"""Process-local sliding window rate limiter."""

import asyncio
import time
from collections import deque
from collections.abc import Awaitable, Callable


class SlidingWindowLimiter:
    """Allow at most `limit` acquisitions per `period_seconds`."""

    def __init__(
        self,
        limit: int,
        period_seconds: float = 60,
        *,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        self._limit = limit
        self._period = period_seconds
        self._clock = clock or time.monotonic
        self._sleep = sleep or asyncio.sleep
        self._events: deque[float] = deque()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        while True:
            async with self._lock:
                now = self._clock()
                while self._events and now - self._events[0] >= self._period:
                    self._events.popleft()
                if len(self._events) < self._limit:
                    self._events.append(now)
                    return
                delay = self._period - (now - self._events[0])
            await self._sleep(max(delay, 0))
