"""Wait and retry while a cloud model reports that it is overloaded."""

from __future__ import annotations

import asyncio
import time
from typing import Any, AsyncIterator, Callable, Iterable

# Seconds between attempts: about 90 seconds in total.
RETRY_DELAYS = (2, 4, 8, 15, 30, 30)

OVERLOADED_MESSAGE = (
    "Модель сейчас перегружена. Я подождал, но ответа нет. "
    "Отправьте сообщение ещё раз чуть позже."
)


def is_overloaded(exc: BaseException) -> bool:
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    text = str(exc)
    return code == 503 or "503 UNAVAILABLE" in text or "(HTTP 503)" in text


def call_with_retry(call: Callable[[], Any]) -> Any:
    for delay in RETRY_DELAYS:
        try:
            return call()
        except Exception as exc:
            if not is_overloaded(exc):
                raise
            time.sleep(delay)
    return call()


async def stream_with_retry(make: Callable[[], Iterable[Any]]) -> AsyncIterator[Any]:
    """Retry a blocking stream, but only while nothing has been received yet."""
    for delay in (*RETRY_DELAYS, None):
        received = False
        try:
            for item in make():
                received = True
                yield item
            return
        except Exception as exc:
            if received or delay is None or not is_overloaded(exc):
                raise
            await asyncio.sleep(delay)
