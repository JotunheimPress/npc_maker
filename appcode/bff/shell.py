"""BFF: what the shell (rail + top bar) and the Cast screen need, the project picker, and the theme.

``shell(project_id)`` is one round trip: the account, its projects, the project shown (the one
asked for if it is yours, else the one used last) and its cast (name, tagline, tags, portrait
flag), and the theme. Holds nothing between calls (pytincture re-executes this module per call).
"""
from __future__ import annotations

from pytincture.dataclass import backend_for_frontend

THEMES = ("bone", "ember", "moss", "dusk", "harbor")


def _err(exc) -> dict:
    """main's HTTPException as a BFF answer."""
    return {"ok": False, "error": str(getattr(exc, "detail", exc)),
            "unavailable": getattr(exc, "status_code", 0) == 503}


@backend_for_frontend
class Shell:
    def __init__(self, _user: dict = None) -> None:
        self._user = _user or {}

    async def _cur(self):
        from pantheon_web.auth import ctx_for

        return await ctx_for(self._user)

    async def shell(self, project_id: str = "") -> dict:
        import main
        from fastapi import HTTPException
        from pantheon_web.present import tagline

        try:
            cur = await self._cur()
        except HTTPException as exc:
            # The session is kept in the cast database: down, the page still draws and says so (R-26).
            return {**_err(exc), "ok": True, "me": {}, "theme": "bone", "projects": [], "project": None,
                    "characters": []}
        if cur is None:
            return {"ok": False, "error": "not signed in", "signed_out": True}
        settings = main._load_settings(cur)
        base = {"me": {"username": cur.user.username, "role": cur.user.role,
                       "can_create_projects": cur.user.can_create_projects},
                "theme": settings.ui_theme if settings.ui_theme in THEMES else "bone"}
        try:
            if project_id:
                try:
                    await main.use_project(project_id, cur)
                except HTTPException as exc:
                    if exc.status_code != 404:
                        raise
            project = await main.current_project(cur)
            projects = await main.list_projects(cur=cur)
            if project is None:                 # no project yet, and can't make one (S-4)
                return {"ok": True, **base, "projects": projects, "project": None, "characters": [],
                        "no_project": True}
            role = next((p["role"] for p in projects if p["id"] == project["id"]), project.get("role"))
            project = {**project, "role": role, "archived": 0}
            cards = await main.list_cards(project["id"], cur=cur)
            project["archived"] = len(await main.list_cards(project["id"], archived=True, cur=cur))
        except HTTPException as exc:
            # The page still draws, and says the cast can't be reached (R-26).
            return {**_err(exc), **base, "ok": True, "projects": [], "project": None, "characters": []}
        characters = [{
            "id": c["id"], "name": c["name"], "tags": list(c.get("tags") or [])[:6],
            "tagline": tagline(main.CharacterCard(**{k: v for k, v in c.items()
                                                     if k not in ("revision", "has_portrait", "archived_at")})),
            "has_portrait": c["has_portrait"], "updated_at": c["updated_at"],
        } for c in cards]
        return {"ok": True, **base, "projects": projects, "project": project, "characters": characters}

    async def create_project(self, name: str) -> dict:
        return await self._call("create_project", {"name": name or ""}, use=True)

    async def rename_project(self, project_id: str, name: str) -> dict:
        return await self._call("rename_project", project_id or "", {"name": name or ""})

    async def delete_project(self, project_id: str) -> dict:
        """Delete a project and its NPCs; the page has named how many."""
        return await self._call("delete_project", project_id or "")

    async def _call(self, handler: str, *args, use: bool = False) -> dict:
        import main
        from fastapi import HTTPException

        cur = await self._cur()
        if cur is None:
            return {"ok": False, "error": "not signed in", "signed_out": True}
        try:
            out = await getattr(main, handler)(*args, cur=cur)
            if use:
                await main.use_project(out["id"], cur)
        except HTTPException as exc:
            return _err(exc)
        return {"ok": True, "data": out}

    async def status(self) -> dict:
        """KoboldCPP's status (5 s timeout)."""
        import main

        return {"ok": True, "kobold": await main.kobold.check_status()}

    async def set_theme(self, theme: str) -> dict:
        import main

        if theme not in THEMES:
            return {"ok": False, "error": f"unknown theme: {theme!r}"}
        cur = await self._cur()
        if cur is None:
            return {"ok": False, "error": "not signed in"}
        await main.put_settings({"ui_theme": theme}, cur=cur)
        return {"ok": True, "theme": theme}
