"""BFF: content hubs, for ui/hub.py (jp-parent docs/spec-content-hub.md S-6): what they hold, adding from them, and
publishing one of the project's styles to the folder on this machine.

Everyone signed in may look (D-23); owner and editor add to their project; only admins publish.
"""
from __future__ import annotations

from pytincture.dataclass import backend_for_frontend


def _failed(exc) -> dict:
    from bifrost.hub import HubError

    from bff.portraits import _failed as others
    if isinstance(exc, HubError):
        return {"ok": False, "error": exc.detail[:1].upper() + exc.detail[1:]}
    return others(exc)


@backend_for_frontend
class HubPage:
    def __init__(self, _user: dict = None) -> None:
        self._user = _user or {}

    async def _access(self, project_id: str, need: str, admin: bool = False):
        import main
        from fastapi import HTTPException
        from pantheon_web.auth import ctx_for

        cur = await ctx_for(self._user)
        if cur is None:
            raise HTTPException(401, "not signed in")
        self._admin = cur.user.role == "admin"
        if admin and not self._admin:
            raise HTTPException(403, "only an admin publishes to this hub")
        return await main._project_access(project_id or "", cur, need)

    async def items(self, project_id: str) -> dict:
        """The styles and characters in the hubs, each with what the project has of it already (`here`)."""
        import main
        from services import hub
        try:
            a = await self._access(project_id, "read")

            def go():
                h, st = hub.hub(), main._store()
                got, npcs, own = h.list(), st.npcs(project_id), st.templates(project_id)
                items = [{**hub.about(x), "here": hub.here(x, npcs, own)} for x in got.items
                         if x.manifest.kind in hub.KINDS]
                shelf = next((s.name for s in h.sources if isinstance(s, hub.Folder)), "")
                return {"items": items, "problems": [{"source": p.source, "detail": p.detail} for p in got.problems],
                        "hubs": len(h.sources), "shelf": shelf,
                        "styles": [{"id": t.id, "name": t.doc.get("name", ""),
                                    "published": hub.published(t).get("version") or 0} for t in own]}
            out = await main._db_raw(go)
        except Exception as exc:  # noqa: BLE001 - every failure is an answer the page shows
            return _failed(exc)
        return {"ok": True, **out, "can_write": a.can("write"), "can_publish": self._admin and a.can("write")}

    async def add(self, project_id: str, kind: str, item_id: str, version: int, source: str,
                  name_taken: str = "keep") -> dict:
        import main
        from services import hub
        try:
            await self._access(project_id, "write")
            if kind not in hub.KINDS:
                raise ValueError("npc_maker adds styles and characters")
            pick = [{"id": item_id, "version": version, "source": source, "name_taken": name_taken}]
            got = await main.hub_add(project_id, pick if kind == "style" else [], pick if kind == "character" else [])
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
        return {"ok": True, "added": (got["styles"] + got["characters"])[0], "notes": got["notes"]}

    @staticmethod
    def _said(about: dict) -> dict:
        from pantheon_web.api_v1 import HubAbout
        from pydantic import ValidationError
        try:
            return HubAbout(**about).model_dump()
        except (ValidationError, TypeError):
            raise ValueError("say who made it, what it is based on, its licence and who it is for") from None

    async def preview(self, project_id: str, template_id: str, about: dict) -> dict:
        """Every text that would go out. Saves nothing."""
        import main
        from services import hub
        try:
            await self._access(project_id, "write", admin=True)
            said = self._said(about)
            return {"ok": True, **await main._db_raw(lambda: hub.preview(main._store(), project_id, template_id, said))}
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)

    async def publish(self, project_id: str, template_id: str, about: dict) -> dict:
        """Admins: the style's next version, into the folder on this machine."""
        import main
        from services import hub
        try:
            await self._access(project_id, "write", admin=True)
            said = self._said(about)

            def go():
                h = hub.hub()
                hub.shelf(h)                       # nowhere to put it: said before a version is used up
                data, _ = hub.make_style(main._store(), project_id, template_id, said)
                return hub.publish(h, data)
            return {"ok": True, "item": await main._db_raw(go)}
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
