"""One GPU turn at a time (N2_PLAN.md D-13, N3_PLAN.md D-6, R-28).

Every KoboldCPP generation and every ComfyUI drawing npc_maker asks for holds `turn()`, one lock per event
loop shared by every caller in the process, so npc_maker never puts two loads on the GPU at once.
Re-entrant within one task: a stream falling back to a plain call, or a portrait job that already holds it.
Other apps using the same GPU aren't npc_maker's to queue.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import weakref

_HOLDING = contextvars.ContextVar("npc_maker_holding_gpu", default=False)
_LOCKS: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()    # event loop -> its lock


def _lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _LOCKS.get(loop)
    if lock is None:
        lock = _LOCKS[loop] = asyncio.Lock()
    return lock


def busy() -> bool:
    """Someone in this process holds the GPU now (for a status line; never to decide)."""
    try:
        return _lock().locked()
    except RuntimeError:
        return False


@contextlib.asynccontextmanager
async def turn():
    if _HOLDING.get():
        yield
        return
    async with _lock():
        token = _HOLDING.set(True)
        try:
            yield
        finally:
            try:
                _HOLDING.reset(token)
            except ValueError:                  # an async generator closed from another context
                _HOLDING.set(False)
