"""BFF: the chat test console (N2_PLAN.md S-9, D-14), for ui/console.py.

Holds nothing: the page sends the persona and the whole conversation with each turn, and gets the reply
as a stream of ``{"text"}`` pieces, then ``{"done"}`` or ``{"error"}``. Nothing is written anywhere.
"""
from __future__ import annotations

from pytincture.dataclass import backend_for_frontend, bff_stream


@backend_for_frontend
class Console:
    def __init__(self, _user: dict = None) -> None:
        self._user = _user or {}

    @bff_stream()
    async def reply(self, project_id: str, npc_id: str, persona: dict, turns: list):
        import main
        from fastapi import HTTPException
        from pantheon_web.auth import ctx_for

        cur = await ctx_for(self._user)
        if cur is None:
            yield {"error": "not signed in", "signed_out": True}
            return
        try:
            events = await main.console_for(project_id or "", npc_id or "", persona, turns, cur)
        except HTTPException as exc:
            yield {"error": str(exc.detail)}
            return
        async for ev in events:
            yield ev
