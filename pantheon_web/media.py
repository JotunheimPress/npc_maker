"""Plain routes beside the BFF: card portraits, card import and export, and the guide.

Why not BFF: the BFF is JSON (8 MiB requests), and an image belongs in an ``<img src>``
the browser can cache; uploads are multipart files. These routes read the signed-in user from
pytincture's session (``request.session["user"]``, the claims ``pantheon_web.auth``
returned at login), and every path names a project that must be that user's: another
account's project is "not found", as in the BFF.

Caching: a strong ETag from the NPC's ``updated_at``, which a new portrait moves too.
"""
from __future__ import annotations

import hashlib
import hmac
import re

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import Response

router = APIRouter(prefix="/pmedia")

_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


async def _ctx(request: Request):
    from pantheon_web.auth import ctx_for

    session = getattr(request, "session", None) or {}
    user = session.get("user")
    cur = await ctx_for(user if isinstance(user, dict) else None)
    if cur is None:
        raise HTTPException(status_code=401, detail="not signed in")
    return cur


def _etag(n) -> str:
    return '"' + hashlib.sha1(f"{n.id}:{n.updated_at}".encode()).hexdigest()[:20] + '"'


@router.get("/p/{project_id}/card/{card_id}.png")
async def card_portrait(project_id: str, card_id: str, request: Request):
    import main

    if not (_ID.match(project_id) and _ID.match(card_id)):
        raise HTTPException(status_code=404, detail="no such card")
    n, picture = await main.card_portrait(project_id, card_id, await _ctx(request))
    if picture is None:
        raise HTTPException(status_code=404, detail="no image")
    etag = _etag(n)
    headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(content=picture[0], media_type=picture[1], headers=headers)


@router.get("/p/{project_id}/card/{card_id}/export.png")
async def card_export(project_id: str, card_id: str, request: Request, version: int = 2, secrets: int = 0):
    """The NPC as a V2/V3 PNG card (download); its secrets only with ``secrets=1``."""
    import main

    if not (_ID.match(project_id) and _ID.match(card_id)) or version not in (2, 3):
        raise HTTPException(status_code=404, detail="no such card")
    return await main.export_card(project_id, card_id, version, bool(secrets), cur=await _ctx(request))


@router.get("/p/{project_id}/candidate/{candidate_id}.png")
async def portrait_candidate(project_id: str, candidate_id: str, request: Request):
    """A generated portrait waiting for approval (N3_PLAN.md S-4), for owner and editor."""
    import main
    from services.cast_store import NotFound

    if not (_ID.match(project_id) and _ID.match(candidate_id)):
        raise HTTPException(status_code=404, detail="no such candidate")
    await main._project_access(project_id, await _ctx(request), "write")
    try:
        data, kind = await main._db_raw(lambda: main._store().candidate_image(project_id, candidate_id))
    except NotFound:
        raise HTTPException(status_code=404, detail="no such candidate") from None
    return Response(content=data, media_type=kind, headers={"Cache-Control": "private, max-age=86400"})


# --- uploads (Studio, Phase 4) -------------------------------------------------------
def _require_csrf(request: Request) -> None:
    """These POSTs never pass through pytincture's BFF handler, which is what checks
    CSRF there; mirror it. The page sends the token from its CSRF cookie."""
    session = getattr(request, "session", None) or {}
    expected = str(session.get("csrf_token") or "")
    supplied = request.headers.get("x-csrf-token", "")
    if not expected or not supplied or not hmac.compare_digest(expected, supplied):
        raise HTTPException(status_code=403, detail="CSRF validation failed")


@router.post("/p/{project_id}/import")
async def import_card(project_id: str, request: Request, file: UploadFile = File(...)):
    """A V2/V3 PNG or JSON card -> a new NPC in the project. Any other text file answers
    ``{"convert": true}``: the Studio then converts it with the model and opens a draft."""
    import main

    cur = await _ctx(request)
    _require_csrf(request)
    if not _ID.match(project_id):
        raise HTTPException(status_code=404, detail="no such project")
    try:
        card = await main.import_card(project_id, file, cur=cur)
    except HTTPException as exc:
        if exc.status_code == 409:              # not a standard card: Studio.convert
            return {"ok": False, "convert": True}
        raise
    return {"ok": True, "id": card["id"], "name": card["name"]}


# --- cast export and import (N3_PLAN.md S-6, D-9) ------------------------------------------
@router.get("/p/{project_id}/cast.zip")
async def cast_export(project_id: str, request: Request, ids: str = "", skip: str = "", secrets: int = 0):
    """The chosen NPCs as an npc_maker_cast zip: `ids` (comma-separated), or every one but `skip`, or all.
    The page sends whichever list is shorter, so the address stays short for any cast. Secrets only for a
    role that reads them."""
    import main
    from starlette.background import BackgroundTask
    from starlette.responses import FileResponse

    from services import access
    from services.cast_store import NotFound

    if not _ID.match(project_id):
        raise HTTPException(status_code=404, detail="no such project")
    acc = await main._project_access(project_id, await _ctx(request), "read")
    if secrets and not access.can(acc.role, "read_secrets"):
        raise HTTPException(status_code=403, detail="your role can't export secrets")
    wanted = [i for i in (x.strip() for x in ids.split(",")) if _ID.match(i)] or None
    unwanted = {i for i in (x.strip() for x in skip.split(",")) if _ID.match(i)}
    if unwanted and not wanted:
        everyone = await main._db_raw(lambda: main._store().npcs(project_id))
        wanted = [n.id for n in everyone if n.id not in unwanted]
        if not wanted:
            raise HTTPException(status_code=400, detail="choose at least one NPC")
    try:
        path = await main.export_cast(project_id, wanted, bool(secrets))
    except NotFound:
        raise HTTPException(status_code=404, detail="no such NPC") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return FileResponse(path, media_type="application/zip", filename="cast.zip",
                        background=BackgroundTask(lambda: path.unlink(missing_ok=True)))


async def _importer(project_id: str, request: Request):
    import main
    cur = await _ctx(request)
    _require_csrf(request)
    if not _ID.match(project_id):
        raise HTTPException(status_code=404, detail="no such project")
    await main._project_access(project_id, cur, "write")
    return cur


@router.post("/p/{project_id}/imports/start")
async def cast_import_start(project_id: str, request: Request):
    """A new cast upload; the page sends it in parts of at most `part_max` bytes, in order."""
    import asyncio

    import main
    cur = await _importer(project_id, request)
    return {"upload": await asyncio.to_thread(main.import_begin, project_id, cur.user.id),
            "part_max": main.IMPORT_PART_MAX}


@router.post("/p/{project_id}/imports/{import_id}/part")
async def cast_import_part(project_id: str, import_id: str, request: Request, offset: int):
    import asyncio

    import main
    from services.cast_store import NotFound, Stale
    cur = await _importer(project_id, request)
    data = await request.body()
    try:
        size = await asyncio.to_thread(main.import_part, project_id, cur.user.id, import_id, offset, data)
    except NotFound:
        raise HTTPException(status_code=404, detail="no such import") from None
    except Stale as exc:
        raise HTTPException(status_code=409, detail=f"a part out of order: {exc.current} bytes so far") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"size": size}


@router.post("/p/{project_id}/imports/{import_id}/finish")
async def cast_import_finish(project_id: str, import_id: str, request: Request):
    """Add the uploaded cast's NPCs as new ones: {"ok", "added", "renamed"}, or {"ok": false, "error"}."""
    import main
    from services import cast_io
    from services.cast_store import NotFound, Unavailable
    cur = await _importer(project_id, request)
    try:
        out = await main.import_finish(project_id, cur.user.id, import_id)
    except Unavailable:
        raise HTTPException(status_code=503, detail="the cast can't be reached; try finishing again") from None
    except NotFound:
        raise HTTPException(status_code=404, detail="no such import") from None
    except (cast_io.CastFileError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    except HTTPException as exc:
        return {"ok": False, "error": str(exc.detail)}
    return {"ok": True, **out}


@router.get("/help.html")
async def help_page(request: Request):
    """The in-app guide (pantheon_web/assets/help.html)."""
    from pathlib import Path

    await _ctx(request)
    raw = (Path(__file__).resolve().parent / "assets" / "help.html").read_text(encoding="utf-8")
    return Response(content=raw, media_type="text/html; charset=utf-8",
                    headers={"Cache-Control": "no-cache"})
