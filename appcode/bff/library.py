"""BFF: one cast member — the profile modal's data, and deleting a card.

Every call names the project the page is showing; another account's project answers "not
found". Holds nothing between calls (pytincture re-executes this module per call).
"""
from __future__ import annotations

from pytincture.dataclass import backend_for_frontend


def _err(exc) -> dict:
    return {"ok": False, "error": str(getattr(exc, "detail", exc)),
            "unavailable": getattr(exc, "status_code", 0) == 503}


@backend_for_frontend
class Library:
    def __init__(self, _user: dict = None) -> None:
        self._user = _user or {}

    async def _cur(self):
        from pantheon_web.auth import ctx_for

        return await ctx_for(self._user)

    async def profile(self, project_id: str, card_id: str) -> dict:
        """Everything the profile modal shows, for one cast member."""
        import main
        from fastapi import HTTPException
        from pantheon_web.present import tagline
        from services import card_io, npc
        from services.card_text import card_people, substitute_macros

        cur = await self._cur()
        if cur is None:
            return {"ok": False, "error": "not signed in", "signed_out": True}
        try:
            a = await main._project_access(project_id, cur)
            n = await main._cast(lambda: main._store().npc(project_id or "", card_id or ""))
        except HTTPException as exc:
            if exc.status_code == 404:
                return {"ok": False, "error": "that cast member no longer exists"}
            return _err(exc)
        whole = main.card_of(n)
        card = whole if a.secrets else card_io.without_secrets(whole)      # D-4

        def sub(text: str) -> str:
            return substitute_macros(text or "", card.name, "the player")

        f = npc.fields(card)
        return {
            "ok": True,
            "card": {
                "id": card.id, "name": card.name, "tagline": tagline(card),
                "secrets": len(card_io.secret_ids(whole)) if a.secrets else 0,   # what an export leaves out
                "description": sub(card.description), "personality": sub(card.personality),
                "appearance": sub(card.appearance), "scenario": sub(card.scenario),
                "greetings": [sub(g) for g in [card.first_mes, *card.alternate_greetings] if g],
                "speech_style": f.get("speech_style", ""), "goals": f.get("goals", []),
                "people": card_people(card),
                "tags": list(card.tags or []), "creator": card.creator,
                "has_portrait": n.has_portrait, "updated_at": n.updated_at, "archived_at": n.archived_at,
            },
            "role": a.role, "can_write": a.can("write"), "can_read_secrets": a.secrets,
        }

    async def delete_card(self, project_id: str, card_id: str) -> dict:
        import main
        from fastapi import HTTPException

        cur = await self._cur()
        if cur is None:
            return {"ok": False, "error": "not signed in", "signed_out": True}
        try:
            await main.delete_card(project_id or "", card_id or "", cur=cur)
        except HTTPException as exc:
            if exc.status_code == 404:
                return {"ok": False, "error": "that cast member no longer exists"}
            return _err(exc)
        return {"ok": True}

    async def archived(self, project_id: str) -> dict:
        """The project's archived NPCs (N2_PLAN.md D-8): archived by a client through the API, kept
        out of the Cast until restored here."""
        import main
        from fastapi import HTTPException

        cur = await self._cur()
        if cur is None:
            return {"ok": False, "error": "not signed in", "signed_out": True}
        try:
            a = await main._project_access(project_id or "", cur)
            cards = await main.list_cards(project_id or "", archived=True, cur=cur)
        except HTTPException as exc:
            return _err(exc)
        return {"ok": True, "can_write": a.can("write"), "characters": [
            {"id": c["id"], "name": c["name"], "tags": list(c.get("tags") or [])[:6],
             "archived_at": c["archived_at"], "has_portrait": c["has_portrait"]} for c in cards]}

    async def restore(self, project_id: str, card_id: str) -> dict:
        import main
        from fastapi import HTTPException

        cur = await self._cur()
        if cur is None:
            return {"ok": False, "error": "not signed in", "signed_out": True}
        try:
            await main.restore_card(project_id or "", card_id or "", cur=cur)
        except HTTPException as exc:
            return _err(exc)
        return {"ok": True}
