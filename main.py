"""npc_maker — FastAPI app.

A GM's tool for creating casts of NPCs (REQUIREMENTS.md). Talks to KoboldCPP (text) on the
shared `ai-net` Podman network.

Accounts are jp-auth's (N2_PLAN.md D-1): people sign in through it (`pantheon_web/auth.py`), and
an admin manages accounts through it. The cast — projects and their NPCs — is in PostgreSQL
(`services/cast_pg.py`, N1_PLAN.md S-4/S-5). Settings and Create with AI interviews stay files per
account (data/u/<jp-auth account id>/).
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import os
import re
import threading
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, UploadFile, File, HTTPException, Depends
from fastapi.responses import StreamingResponse, Response

from models.schema import (
    CharacterCard, InterviewStart, InterviewAnswer, InterviewEdit, InterviewSourceUpload, AppSettings, BasisIn,
)
from services.kobold import KoboldClient
from services import card_io, atomic
import sqlalchemy

from services import cast_store, db_settings, portraits
from services import access
from services.cast_store import Archived, CastStore, NotFound, Npc, Stale, Unavailable
from services import creator, creator_kinds  # noqa: F401 - registers the kinds (#63)

# --------------------------------------------------------------------------
BASE = Path(__file__).parent
# PANTHEON_DATA_DIR points a dev or test instance at a throwaway library. Unset in the
# container, where data/ is the mounted volume.
DATA = Path(os.environ.get("PANTHEON_DATA_DIR") or (BASE / "data"))
UROOT = DATA / "u"                       # per-account roots: data/u/<jp-auth account id>/<subdir>/
SUBDIRS = ("settings",)
UROOT.mkdir(parents=True, exist_ok=True)

KOBOLD_URL = os.environ.get("KOBOLD_URL", "http://koboldcpp:5001")
kobold = KoboldClient(KOBOLD_URL)

# The route table is no longer served (2026-10-26, pytincture switch-over): service.py
# serves the page, whose BFF classes (appcode/bff/) and plain routes (pantheon_web/) call
# these handlers directly with the signed-in user's Ctx. The decorators remain as the
# handlers' contract and for the unit tests; the classic page and its cookie login are gone.
app = FastAPI(title="npc_maker")


# --------------------------------------------------------------------------
# Who is signed in, and their context
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Person:
    """A jp-auth account (N2_PLAN.md S-3). `role` is "admin" or "user" (jp-auth's `is_admin`); a role
    in a project is something else, and comes with each project (`_project_access`)."""
    id: str
    username: str
    role: str = "user"
    can_create_projects: bool = False


@dataclass
class Ctx:
    """Per-request handle to the signed-in person and their own settings."""
    user: Person
    settings: Path
    session: str = ""            # their web session's id hash (pantheon_web/auth.py); "" in tests


def _user_root(uid: str) -> Path:
    root = UROOT / uid
    for s in SUBDIRS:
        (root / s).mkdir(parents=True, exist_ok=True)
    return root


def _ctx_for(user: Person, session: str = "") -> Ctx:
    r = _user_root(user.id)
    return Ctx(user, r / "settings", session)


async def current_user() -> Person:
    """main.app isn't served (see below): the page signs people in through jp-auth, and S-5's
    /api/v1 checks jp-auth tokens. These dependencies only keep the old route table importable."""
    raise HTTPException(401, "sign in through the page")


async def require_admin(user: Person = Depends(current_user)) -> Person:
    if user.role != "admin":
        raise HTTPException(403, "admin only")
    return user


async def get_ctx(user: Person = Depends(current_user)) -> Ctx:
    return _ctx_for(user)


# --------------------------------------------------------------------------
# Per-user settings (take the request Ctx)
# --------------------------------------------------------------------------
def _load_settings(cur: Ctx) -> AppSettings:
    p = cur.settings / "app.json"
    if p.exists():
        try:
            return AppSettings.model_validate_json(p.read_text())
        except Exception:
            pass
    return AppSettings()


def _save_settings(cur: Ctx, s: AppSettings) -> None:
    atomic.write_text(cur.settings / "app.json", s.model_dump_json(indent=2))



@app.on_event("shutdown")
async def _shutdown():
    await kobold.close()


# --------------------------------------------------------------------------
# Status (auth required)
# --------------------------------------------------------------------------
@app.get("/api/status")
async def status(_: Person = Depends(current_user)):
    return await kobold.check_status()


@app.get("/api/settings")
async def get_settings(cur: Ctx = Depends(get_ctx)):
    return _load_settings(cur).model_dump()


@app.put("/api/settings")
async def put_settings(body: dict, cur: Ctx = Depends(get_ctx)):
    data = _load_settings(cur).model_dump()
    data.update({k: v for k, v in body.items() if k in data})   # ignore unknown keys
    s = AppSettings(**data)
    _save_settings(cur, s)
    return s.model_dump()


# --------------------------------------------------------------------------
# The cast: projects and their NPCs, in the store (services/cast_store.py)
# --------------------------------------------------------------------------
log = logging.getLogger("npc_maker")
_STORE_LOCK = threading.Lock()
STORE: Optional[CastStore] = None        # the service's PgStore, opened on first use; tests set a MemoryStore
DEFAULT_PROJECT = "My cast"


def _store() -> CastStore:
    """The store, connecting (and migrating) on first use: a database that is down at start
    only makes the cast unavailable until it is back (REQUIREMENTS.md R-26)."""
    global STORE
    if STORE is None:
        with _STORE_LOCK:                       # requests arriving together open it once
            if STORE is None:
                from services import cast_pg
                STORE = cast_pg.connect()
    return STORE


@contextlib.contextmanager
def _cast_errors():
    """Store errors as the handlers' HTTP answers."""
    try:
        yield
    except NotFound as exc:
        raise HTTPException(404, str(exc))
    except Stale as exc:
        raise HTTPException(409, "stale: this NPC was changed elsewhere since you opened it")
    except Archived as exc:
        raise HTTPException(409, str(exc))
    except Unavailable:
        raise HTTPException(503, "the cast database can't be reached; nothing was changed")
    except (cast_store.StoreError, db_settings.SettingsError) as exc:
        # The store can't be opened: a schema too new or missing, the settings file gone (R-26).
        raise HTTPException(503, f"the cast can't be reached: {exc}")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except sqlalchemy.exc.SQLAlchemyError as exc:
        log.warning("cast database: %s", type(exc).__name__)
        raise HTTPException(503, "the cast database answered with an error; nothing was changed")


async def _cast(fn, *args, **kw):
    """A store call off the event loop, with its errors as HTTP answers."""
    with _cast_errors():
        return await asyncio.to_thread(fn, *args, **kw)


def _project_view(p, count: Optional[int] = None) -> dict:
    """A jp-auth project (services.jp_auth.Project) as the page shows it: name and your role in it."""
    out = {"id": p.id, "name": p.name, "role": p.role, "created_at": p.created_at.isoformat()}
    if count is not None:
        out["npcs"] = count
    return out


def card_of(n: Npc) -> CharacterCard:
    """The stored card as the app's model (no picture: that's `portrait`)."""
    card = CharacterCard(**n.doc)
    card.updated_at = n.updated_at
    return card


def _card_view(n: Npc, secrets: bool = True) -> dict:
    """The card as a reader gets it: without its secrets unless their role reads them (D-4)."""
    card = card_of(n) if secrets else card_io.without_secrets(card_of(n))
    return {**card.model_dump(exclude={"image"}), "revision": n.revision, "has_portrait": n.has_portrait,
            "archived_at": n.archived_at}


def _doc(card: CharacterCard) -> dict:
    return card.model_dump(exclude={"image"})


# --------------------------------------------------------------------------
# Projects are jp-auth's; the caller's role in one comes with a token for it (N2_PLAN.md S-4, D-4)
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Access:
    project_id: str
    role: str

    def can(self, action: str) -> bool:
        return access.can(self.role, action)

    @property
    def secrets(self) -> bool:
        return self.can("read_secrets")


_AUTH_STATUS = {"not-found": 404, "forbidden": 403, "invalid-request": 400, "conflict": 409,
                "unauthenticated": 401, "account-disabled": 401, "too-many-attempts": 429}
_CANT = {"read": "see", "read_secrets": "see the secrets in", "write": "change", "test": "test NPCs in",
         "manage": "manage"}


@contextlib.asynccontextmanager
async def _jp_auth():
    """jp-auth's answers as the handlers' HTTP answers."""
    from pantheon_web.auth import SignedOut
    from services.jp_auth import AuthRefused, AuthUnavailable
    try:
        yield
    except SignedOut:
        raise HTTPException(401, "not signed in")
    except AuthUnavailable:
        raise HTTPException(503, "sign-in can't be reached right now; nothing was changed")
    except AuthRefused as exc:
        status = _AUTH_STATUS.get(exc.code, 400)
        raise HTTPException(status, "no such project" if status == 404 else (exc.detail or exc.code))


async def _account_token(cur: Ctx) -> str:
    from pantheon_web import auth
    async with _jp_auth():
        return await auth.access_token(cur.session)


async def _project_access(project_id: str, cur: Ctx, need: str = "read") -> Access:
    """The caller's role in a jp-auth project, from a token for it. No role, or a project deleted here
    (its tombstone, D-9), is a 404, as if it weren't there; a role that can't do `need`, a 403."""
    from pantheon_web import auth
    if not project_id:
        raise HTTPException(404, "no such project")
    rec = await _cast(lambda: _store().project(project_id))
    if rec is not None and rec.deleted_at:
        raise HTTPException(404, "no such project")
    async with _jp_auth():
        claims = await auth.client().verify(await auth.access_token(cur.session, project_id))
    role = claims.role if claims.project_id == project_id else None
    if not access.visible(role):
        raise HTTPException(404, "no such project")
    if not access.can(role, need):
        raise HTTPException(403, f"as {role} in this project you can't {_CANT.get(need, need)} it")
    if need in ("write", "manage"):
        await _cast(lambda: _store().ensure_project(project_id))
    return Access(project_id, role)


@app.get("/api/projects")
async def list_projects(cur: Ctx = Depends(get_ctx)):
    """Your projects at jp-auth, with your role in each and how many NPCs each holds here."""
    from pantheon_web import auth
    token = await _account_token(cur)
    async with _jp_auth():
        mine = await auth.client().projects(token)
    counts = await _cast(lambda: _store().npc_counts([p.id for p in mine]))
    return [_project_view(p, counts.get(p.id, 0)) for p in mine]


@app.post("/api/projects")
async def create_project(body: dict, cur: Ctx = Depends(get_ctx)):
    from pantheon_web import auth
    token = await _account_token(cur)
    async with _jp_auth():
        p = await auth.client().create_project(token, str((body or {}).get("name") or "").strip())
    await _cast(lambda: _store().ensure_project(p.id))
    return _project_view(p, 0)


@app.put("/api/projects/{project_id}")
async def rename_project(project_id: str, body: dict, cur: Ctx = Depends(get_ctx)):
    from pantheon_web import auth
    await _project_access(project_id, cur, "manage")
    token = await _account_token(cur)
    async with _jp_auth():
        p = await auth.client().rename_project(token, project_id, str((body or {}).get("name") or "").strip())
    return _project_view(p)


@app.delete("/api/projects/{project_id}")
async def delete_project(project_id: str, cur: Ctx = Depends(get_ctx)):
    """At jp-auth first, then its NPCs here, leaving a tombstone (D-9). How many NPCs went."""
    from pantheon_web import auth
    await _project_access(project_id, cur, "manage")
    token = await _account_token(cur)
    async with _jp_auth():
        await auth.client().delete_project(token, project_id)
    n = await _cast(lambda: _store().delete_project_data(project_id))
    settings = _load_settings(cur)
    if settings.last_project == project_id:
        settings.last_project = ""
        _save_settings(cur, settings)
    return {"ok": True, "deleted": n}


async def current_project(cur: Ctx) -> Optional[dict]:
    """The project the account last used; else its first; else, if it may, a new "My cast"; else None
    (someone who has no project yet and can't make one: an owner has to add them)."""
    settings = _load_settings(cur)
    mine = await list_projects(cur=cur)
    p = next((x for x in mine if x["id"] == settings.last_project), None) or (mine[0] if mine else None)
    if p is None:
        if not cur.user.can_create_projects:
            return None
        p = await create_project({"name": DEFAULT_PROJECT}, cur=cur)
    if p["id"] != settings.last_project:
        settings.last_project = p["id"]
        _save_settings(cur, settings)
    return p


async def use_project(project_id: str, cur: Ctx) -> dict:
    a = await _project_access(project_id, cur)
    settings = _load_settings(cur)
    settings.last_project = a.project_id
    _save_settings(cur, settings)
    return {"id": a.project_id, "role": a.role}


@app.get("/api/projects/{project_id}/cards")
async def list_cards(project_id: str, search: str = "", tags: Optional[list] = None, archived: bool = False,
                     cur: Ctx = Depends(get_ctx)):
    a = await _project_access(project_id, cur)
    npcs = await _cast(lambda: _store().npcs(project_id, search=search or "", tags=list(tags or []),
                                             archived=bool(archived)))
    return [_card_view(n, a.secrets) for n in npcs]


@app.get("/api/projects/{project_id}/cards/{card_id}")
async def get_card(project_id: str, card_id: str, cur: Ctx = Depends(get_ctx)):
    a = await _project_access(project_id, cur)
    return _card_view(await _cast(lambda: _store().npc(project_id, card_id)), a.secrets)


def _picture(card: CharacterCard) -> Optional[tuple[bytes, str]]:
    """A card's base64 `image` as a checked, cleaned portrait (S-6), or None for no picture.
    A picture that isn't one, or is over 8 MiB, is a 400 that says so."""
    if not card.image:
        return None
    try:
        raw = base64.b64decode(str(card.image).partition(",")[2] if str(card.image).startswith("data:")
                               else card.image)
    except ValueError:
        raise HTTPException(400, "the card's picture isn't readable")
    try:
        return portraits.portrait(raw)
    except portraits.PortraitError as exc:
        raise HTTPException(400, f"the card's picture: {exc}")


async def _create(project_id: str, card: CharacterCard) -> Npc:
    picture = _picture(card)                       # checked before anything is written

    return await _cast(lambda: _store().create(project_id, _doc(card), picture))


@app.post("/api/projects/{project_id}/cards/import")
async def import_card(project_id: str, file: UploadFile = File(...), cur: Ctx = Depends(get_ctx)):
    await _project_access(project_id, cur, "write")
    raw = await file.read()
    try:
        card = card_io.import_card_bytes(raw, file.filename or "")
    except card_io.NeedsConversion:
        # Not a standard card: the page offers to convert it with the model (#26).
        raise HTTPException(409, "convert")
    except Exception as e:
        raise HTTPException(400, f"could not parse card: {e}")
    return _card_view(await _create(project_id, card))


@app.post("/api/projects/{project_id}/cards")
async def create_card(project_id: str, card: CharacterCard, cur: Ctx = Depends(get_ctx)):
    await _project_access(project_id, cur, "write")
    return _card_view(await _create(project_id, card))


@app.put("/api/projects/{project_id}/cards/{card_id}")
async def update_card(project_id: str, card_id: str, card: CharacterCard, revision: int,
                      cur: Ctx = Depends(get_ctx)):
    """Save the card over the stored one, if `revision` is still the stored one (D-5); a 409
    starting "stale" otherwise. The portrait is left as it is."""
    return await save_card(project_id, card_id, card, revision, cast_store.KEEP, cur)


async def save_card(project_id: str, card_id: str, card: CharacterCard, revision: int, picture, cur: Ctx) -> dict:
    """`update_card` with the portrait in the same write (S-6): raw upload bytes (checked and
    cleaned here), `None` to remove it, or `cast_store.KEEP`."""
    await _project_access(project_id, cur, "write")
    if isinstance(picture, (bytes, bytearray)):
        try:
            picture = portraits.portrait(bytes(picture))
        except portraits.PortraitError as exc:
            raise HTTPException(400, str(exc))
    return _card_view(await _cast(lambda: _store().update(project_id, card_id, _doc(card), int(revision), picture)))


@app.post("/api/projects/{project_id}/cards/{card_id}/duplicate")
async def duplicate_card(project_id: str, card_id: str, cur: Ctx = Depends(get_ctx)):
    await _project_access(project_id, cur, "write")
    return _card_view(await _cast(lambda: _store().duplicate(project_id, card_id)))


@app.delete("/api/projects/{project_id}/cards/{card_id}")
async def delete_card(project_id: str, card_id: str, cur: Ctx = Depends(get_ctx)):
    await _project_access(project_id, cur, "write")
    await _cast(lambda: _store().delete(project_id, card_id))
    return {"ok": True}


@app.post("/api/projects/{project_id}/cards/{card_id}/archive")
async def archive_card(project_id: str, card_id: str, cur: Ctx = Depends(get_ctx)):
    """Out of the lists and read-only, until restored (D-8)."""
    a = await _project_access(project_id, cur, "write")
    return _card_view(await _cast(lambda: _store().archive(project_id, card_id)), a.secrets)


@app.post("/api/projects/{project_id}/cards/{card_id}/restore")
async def restore_card(project_id: str, card_id: str, cur: Ctx = Depends(get_ctx)):
    a = await _project_access(project_id, cur, "write")
    return _card_view(await _cast(lambda: _store().restore(project_id, card_id)), a.secrets)


async def card_portrait(project_id: str, card_id: str, cur: Ctx) -> tuple[Npc, Optional[tuple[bytes, str]]]:
    await _project_access(project_id, cur)

    def run():
        st = _store()
        return st.npc(project_id, card_id), st.portrait(project_id, card_id)
    return await _cast(run)


@app.get("/api/projects/{project_id}/cards/{card_id}/export")
async def export_card(project_id: str, card_id: str, version: int = 2, secrets: bool = False,
                      cur: Ctx = Depends(get_ctx)):
    """A V2/V3 PNG card. Without `secrets` (the default, S-7) the NPC's secrets and hidden lore
    are left out, so the file can go to the players. Only a role that reads secrets gets them (D-4)."""
    if secrets:
        await _project_access(project_id, cur, "read_secrets")
    n, picture = await card_portrait(project_id, card_id, cur)
    c = card_of(n) if secrets else card_io.without_secrets(card_of(n))
    if picture:
        c.image = base64.b64encode(picture[0]).decode("ascii")
    png = card_io.export_card_png(c, version=version)
    from urllib.parse import quote

    name = (c.name or "card").replace(" ", "_") + ".png"
    ascii_name = "".join(ch if 32 < ord(ch) < 127 and ch not in '"\\;' else "_" for ch in name)
    return Response(content=png, media_type="image/png",
                    headers={"Content-Disposition":
                             f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"})


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj)}\n\n"


# Seconds of silence before the chat stream sends a keep-alive. Must stay well under
# pytincture's BFF_STREAM_IDLE_TIMEOUT_SECONDS (30 s default), which closes a quiet stream.
STREAM_KEEPALIVE_S = 10.0


async def _keepalive(turn):
    """``turn()`` with a keep-alive. After the last token, a chat turn still runs model calls
    (emotion, relationship activity) and sends nothing until ``done``, and a long prompt
    can sit silent before the first token. In a long chat that took over 30 s, pytincture's
    BFF_STREAM_IDLE_TIMEOUT_SECONDS closed the stream, which cancelled the turn before it
    was saved — the reply had streamed in full and then vanished on reload. A ``ping``
    every few seconds of silence keeps the stream open; every client ignores it."""
    q: asyncio.Queue = asyncio.Queue()
    end = object()

    async def pump():
        try:
            async for item in turn():
                await q.put(item)
        finally:
            await q.put(end)

    task = asyncio.create_task(pump())
    try:
        while True:
            try:
                item = await asyncio.wait_for(q.get(), STREAM_KEEPALIVE_S)
            except asyncio.TimeoutError:
                yield _sse({"ping": True})
                continue
            if item is end:
                break
            yield item
        await task                    # surface an exception from the turn
    finally:
        # Client gone (Stop, closed tab): cancel the turn — "Stop" means it is not saved.
        if not task.done():
            task.cancel()





# --------------------------------------------------------------------------
# Create with AI (#62): a guided interview that ends in a new card
# (services/creator.py). The one kind, `character`, registers in services/creator_kinds.py.
# --------------------------------------------------------------------------
_creator_locks: dict[str, asyncio.Lock] = {}


@dataclass(frozen=True)
class Where:
    """Where an interview step runs: a project, for an account whose access was already checked (by the
    page's `_project_access` or the API's token). Create with AI's kinds get it as their `cur`."""
    project_id: str
    account_id: str

    @property
    def box(self) -> "creator.Box":
        return creator.Box(_store, self.project_id, self.account_id)

    def lock(self, iid: str) -> asyncio.Lock:
        return _creator_locks.setdefault(f"{self.project_id}:{iid}", asyncio.Lock())


async def _where(project_id: str, cur: Ctx) -> Where:
    """The page's way in: interviews are for those who can change the project (D-10)."""
    a = await _project_access(project_id, cur, "write")
    return Where(a.project_id, cur.user.id)


def project_about(project_id: str, limit: int = 40) -> str:
    """The project as Create with AI's prompts see it (D-11): its most recent NPCs' names and taglines,
    and its lore entries' names, all without secrets. Blocking."""
    from pantheon_web.present import tagline
    npcs = sorted(_store().npcs(project_id), key=lambda n: n.updated_at, reverse=True)[:limit]
    people, lore = [], []
    for n in npcs:
        card = card_io.without_secrets(card_of(n))
        line = tagline(card)
        people.append(f"- {card.name}" + (f": {line}" if line else ""))
        for e in (card.character_book.entries if card.character_book else []):
            name = (e.name or "").strip()
            if name and name not in lore:
                lore.append(name)
    parts = []
    if people:
        parts.append("Other NPCs in it:\n" + "\n".join(people))
    if lore:
        parts.append("Its lore: " + "; ".join(lore[:60]))
    return "\n".join(parts)


def _interview(w: Where, iid: str):
    with _cast_errors():
        try:
            iv = creator.load(w.box, iid)
        except creator.CreatorError as exc:
            raise HTTPException(400, str(exc))
    if iv is None:
        raise HTTPException(404, "that interview isn't here any more")
    return iv


def _save(w: Where, iv, touch: bool = True):
    with _cast_errors():
        return creator.save(w.box, iv, touch)


def _interview_view(iv) -> dict:
    kind = creator.KINDS.get(iv.kind)
    return {**iv.model_dump(exclude={"result"}),
            "aspects": {k: {**st.model_dump(), "unchecked": creator.unchecked(iv, st)} for k, st in iv.aspects.items()},
            "kind_label": kind.label if kind else iv.kind,
            "aspect_list": [a.model_dump() for a in (kind.aspects if kind else [])],
            "review": creator.review(iv) if iv.status in ("generated", "imported") and kind else None,
            "imported": (iv.result or {}).get("imported")}


_creator_tasks: set = set()                    # strong refs: the loop keeps only weak ones


def _creator_stream(w: Where, iid: str, work):
    """Run `work(iv, progress)` on the interview as a background task, relayed as SSE:
    {"progress"} lines, then {"done", "interview"} or {"error"}.

    The task saves the interview itself, so a step outlives the stream: pytincture closes a
    stream after BFF_STREAM_MAX_SECONDS, and a long document's reading once ran past it and
    was lost (2026-11-12). While it runs, the stored interview says what it's doing
    (`working`), so a reloaded page shows it and checks back. A failed step puts the
    interview back exactly as it was."""
    lock = w.lock(iid)
    sent: list = []

    async def progress(text: str) -> None:
        sent.append(text)

    async def run():
        async with lock:
            iv = await asyncio.to_thread(_interview, w, iid)   # holding the lock: any `working` is stale
            iv.working = ""
            before = iv.model_copy(deep=True)       # a failed step puts this back as it was
            # The project as it is now, for this step's prompts (D-11).
            iv.context = {**(iv.context or {}), "about": await _cast(project_about, w.project_id)}
            marker = iv.model_copy(deep=True)
            marker.working = "Working"
            await asyncio.to_thread(_save, w, marker, False)

            async def mark(text: str) -> None:
                await progress(text)
                marker.working = text
                await asyncio.to_thread(_save, w, marker, False)
            try:
                out = await work(iv, mark)
            except BaseException:
                await asyncio.to_thread(_save, w, before, False)
                raise
            out.working = ""
            return await asyncio.to_thread(_save, w, out)

    async def _turn():
        task = asyncio.ensure_future(run())
        _creator_tasks.add(task)
        task.add_done_callback(_creator_tasks.discard)
        while not task.done():
            await asyncio.wait({task}, timeout=0.25)
            while sent:
                yield _sse({"progress": sent.pop(0)})
        try:
            iv = task.result()
        except (creator.CreatorError, HTTPException) as exc:
            yield _sse({"error": str(getattr(exc, "detail", exc))})
            return
        except Exception as exc:  # noqa: BLE001 — a model or importer failure: nothing saved
            yield _sse({"error": f"that didn't work: {exc}"})
            return
        yield _sse({"done": True, "interview": _interview_view(iv)})
    return StreamingResponse(_keepalive(_turn), media_type="text/event-stream")


@app.get("/api/creators/kinds")
async def creator_kinds(cur: Ctx = Depends(get_ctx)):
    """What Create with AI can make (#63–#65 add the kinds)."""
    return [{"name": k.name, "label": k.label, "aspects": len(k.aspects), "needs_world": k.needs_world,
             "required": sum(a.required for a in k.aspects)} for k in creator.KINDS.values()]


# The steps, for the page (below) and /api/v1 (pantheon_web/api_v1.py), after each checked access.
async def iv_list(w: Where) -> list:
    rows = await _cast(creator.list_all, w.box)
    return [{"id": iv.id, "kind": iv.kind, "title": iv.title, "status": iv.status, "updated_at": iv.updated_at,
             "answered": sum(1 for st in iv.aspects.values() if st.status != "open"),
             "aspects": len(iv.aspects)} for iv in rows]


async def iv_start(w: Where, req: InterviewStart) -> dict:
    """A new interview: its opening line. Add sources next, if any, then ask the first question."""
    try:
        iv = creator.set_basis(creator.start(req.kind, req.title), req)
    except creator.CreatorError as exc:
        raise HTTPException(400, str(exc))
    return _interview_view(await asyncio.to_thread(_save, w, iv))


async def iv_get(w: Where, iid: str) -> dict:
    iv = await asyncio.to_thread(_interview, w, iid)
    lock = _creator_locks.get(f"{w.project_id}:{iid}")
    if iv.working and not (lock and lock.locked()):
        iv.working = ""                          # left over from a restart: nothing is running
    return _interview_view(iv)


async def iv_delete(w: Where, iid: str) -> dict:
    try:
        async with w.lock(iid):                   # after a running step saves, or it would save it back
            return {"ok": await _cast(creator.delete, w.box, iid)}
    except creator.CreatorError as exc:
        raise HTTPException(400, str(exc))


MODES = ("fast", "detailed")


def _check_mode(mode: str) -> None:
    if mode not in MODES:
        raise creator.CreatorError("mode: fast or detailed")


def _back_to_asking(w: Where, iv, kind, text: str) -> None:
    """A fast job that couldn't finish: the interview goes back to `asking`, with what was read and decided,
    and says what's still needed, so the GM can answer or Generate again (review of FAST_OR_DETAILED_PLAN.md).
    No model call."""
    iv.status, iv.current, iv.result, iv.working = "asking", "", {}, ""
    nxt = [a.label.lower() for a in kind.aspects
           if a.required and (iv.aspects.get(a.key) or creator.AspectState()).status == "open"]
    still = f" Still needed: {', '.join(nxt)}." if nxt else ""
    iv.turns.append(creator.InterviewTurn(role="ai", text=text + still,
                                          options=[creator.ASK_REST, creator.GENERATE_NOW] if nxt else []))
    _save(w, iv)


async def _decide_rest(w: Where, iv, kind, say) -> object:
    """Fast mode (FAST_OR_DETAILED_PLAN.md D-1): after the same reading, the AI fills every field still open,
    optional ones too, marked `ai`; look fields stay open unless the text gave them (they are never invented,
    #9). If the model can't finish (a required field left open, or the model gone), the job fails and the
    interview waits, `asking`, with what was read and decided, for the GM to finish (D-8)."""
    iv.deeper = True
    await say("Deciding the rest")
    try:
        iv = await creator.generate(kobold, iv, w)
    except creator.CreatorError as exc:
        _back_to_asking(w, iv, kind, f"I read it, but couldn't decide the rest: {exc}.")
        raise
    for a in kind.aspects:                                  # a required field skipped is still to be answered
        st = iv.aspects.get(a.key)
        if a.required and st is not None and st.status == "skipped":
            iv.aspects[a.key] = creator.AspectState()
    left = [a.label.lower() for a in kind.aspects
            if a.required and (iv.aspects.get(a.key) or creator.AspectState()).status == "open"]
    if left:
        _back_to_asking(w, iv, kind, "I read it and decided what I could, but not everything.")
        raise creator.CreatorError(f"the model left {', '.join(left)} undecided; nothing was made, and the "
                                   "interview waits in Create with AI for you to finish")
    return iv


async def _forget_unread(w: Where, iid: str) -> None:
    """A read that failed (the model down) leaves no empty interview behind; the job's error says why. If the
    store can't delete it either, the job's own error is still the one shown."""
    try:
        await asyncio.to_thread(creator.delete, w.box, iid)
    except Exception:  # noqa: BLE001
        pass


def _read_message(kind, name: str, filled) -> str:
    names = ", ".join(kind.aspect(k).label.lower() for k in filled)
    return f"I read {name}." + (f" It settles {names}." if names else
                                " It doesn't settle anything on the list yet, but I'll keep it in mind.")


def iv_add_source(w: Where, iid: str, req: InterviewSourceUpload):
    """A source document: read, digested by aspect, and used to fill what it settles. SSE."""
    async def work(iv, progress):
        if iv.status != "asking" and iv.status != "offered":
            raise creator.CreatorError("this one is already generated")
        src = await asyncio.to_thread(creator.add_source, w.box, iv, req.name, req.data_b64)
        await creator.digest(kobold, w.box, iv, src, progress)
        await progress("Filling in what your sources settle")
        filled = await creator.fill_from_sources(kobold, iv)
        kind = creator.kind_of(iv)
        return await creator.after_source(kobold, iv, kind, _read_message(kind, src.name, filled))
    return _creator_stream(w, iid, work)


def iv_next(w: Where, iid: str):
    """Ask the next question (the first, after sources are added). SSE."""
    async def work(iv, progress):
        await progress("Thinking of a question")
        return await creator.advance(kobold, iv, creator.kind_of(iv))
    return _creator_stream(w, iid, work)


def iv_answer(w: Where, iid: str, req: InterviewAnswer):
    """An answer (or You decide, Skip, Go deeper, Generate), then the next question. SSE."""
    async def work(iv, progress):
        await progress("Noting that down" if req.action == "answer" else "One moment")
        iv = await creator.answer(kobold, iv, req.text, req.action)
        if req.action == "generate" or (req.text or "").strip() == creator.GENERATE_NOW:
            await progress("Filling the rest and generating")
            iv = await creator.generate(kobold, iv, w)
        return iv
    return _creator_stream(w, iid, work)


async def iv_edit(w: Where, iid: str, key: str, req: InterviewEdit) -> dict:
    """A hand edit from the draft panel: the value becomes yours (empty reopens it)."""
    async with w.lock(iid):
        iv = await asyncio.to_thread(_interview, w, iid)
        if iv.status in ("generated", "imported"):
            raise HTTPException(400, "this one is already generated")
        try:
            creator.edit(iv, key, req.value)
        except creator.CreatorError as exc:
            raise HTTPException(400, str(exc))
        return _interview_view(await asyncio.to_thread(_save, w, iv))


async def iv_basis(w: Where, iid: str, req: BasisIn) -> dict:
    """What the character is based on, changed: until it is generated (CHARACTER_BASIS_PLAN.md D-7)."""
    async with w.lock(iid):
        iv = await asyncio.to_thread(_interview, w, iid)
        if iv.status in ("generated", "imported"):
            raise HTTPException(409, "this one is already generated")
        try:
            creator.set_basis(iv, req)
        except creator.CreatorError as exc:
            raise HTTPException(400, str(exc))
        return _interview_view(await asyncio.to_thread(_save, w, iv))


def iv_generate(w: Where, iid: str):
    """Stop asking: the AI fills what's open (marked), the draft becomes import files, and a
    dry run gives the review its warnings. SSE."""
    async def work(iv, progress):
        await progress("Filling the rest and generating")
        return await creator.generate(kobold, iv, w)
    return _creator_stream(w, iid, work)


async def iv_import(w: Where, iid: str) -> dict:
    """The generated files through the real importer, into the interview's project; `imported.open`
    is where to edit the result."""
    async with w.lock(iid):
        iv = await asyncio.to_thread(_interview, w, iid)
        try:
            await creator.do_import(iv, w)
        except creator.CreatorError as exc:
            raise HTTPException(400, str(exc))
        return _interview_view(await asyncio.to_thread(_save, w, iv))


async def iv_files(w: Where, iid: str) -> dict:
    """The generated import files, to download."""
    iv = await asyncio.to_thread(_interview, w, iid)
    if not (iv.result or {}).get("files"):
        raise HTTPException(400, "generate it first")
    return {"kind": iv.kind, "title": iv.title, "files": iv.result["files"]}


async def npc_from_brief(w: Where, brief: str, progress=None, tags=(), mode: str = "fast",
                         based: Optional[BasisIn] = None) -> dict:
    """A brief, read as an interview's source: it fills what it says. Detailed, the interview then waits,
    `asking`, for the GM to answer the rest in Create with AI (READ_THEN_ASK_PLAN.md D-2), and nothing joins
    the project until the GM imports it. Fast, the AI fills the rest, marked as the AI's, and the NPC is
    imported (FAST_OR_DETAILED_PLAN.md D-1, D-3). `tags` are kept with the interview and go
    on the card it makes (D-8). CreatorError only if the model can't be reached."""
    _check_mode(mode)

    async def say(text: str) -> None:
        if progress is not None:
            await progress(text)

    iv = creator.start("character", "From a brief: " + " ".join(brief.split())[:80])
    if based is not None:
        creator.set_basis(iv, based)
    iv.context = {"about": await _cast(project_about, w.project_id)}
    kind = creator.kind_of(iv)
    if tags:                       # kept whole (the Tags field holds 6 of 30 characters), put on at generate
        iv.context["tags"] = list(tags)
    await asyncio.to_thread(_save, w, iv)
    async with w.lock(iv.id):
        try:
            data = base64.b64encode(brief.encode("utf-8")).decode("ascii")
            src = await asyncio.to_thread(creator.add_source, w.box, iv, "brief.txt", data)
            await say("Reading the brief")
            await creator.digest(kobold, w.box, iv, src)
            filled = await creator.fill_from_sources(kobold, iv)
            read = _read_message(kind, "the brief", filled)
            if tags:
                read += f" These tags go on the NPC: {', '.join(tags)}."
            if mode != "fast":
                iv = await creator.after_source(kobold, iv, kind, read)
        except BaseException:
            await _forget_unread(w, iv.id)
            raise
        if mode == "fast":
            iv = await _decide_rest(w, iv, kind, say)
            await say("Adding it to the project")
            await creator.do_import(iv, w)
        iv.working = ""
        await asyncio.to_thread(_save, w, iv)
    if mode == "fast":
        return {"interview_id": iv.id, "npc_id": iv.result["imported"]["card_id"]}
    return {"interview_id": iv.id}


# --------------------------------------------------------------------------
# Cast export and import (N3_PLAN.md S-6, D-9): the API and the page both come here
# --------------------------------------------------------------------------
IMPORT_PART_MAX = 8 * 1024 ** 2
IMPORT_KEEP_S = 24 * 3600
_IMPORT_ID = re.compile(r"^[0-9a-f]{32}$")


def _imports_dir() -> Path:
    d = DATA / "imports"
    d.mkdir(parents=True, exist_ok=True)
    return d


async def export_cast(project_id: str, ids: Optional[list], secrets: bool) -> Path:
    """The cast file for the project's NPCs (`ids`, or every one not archived), written to a temporary file
    the caller sends and then deletes. NotFound for an id that isn't in the project."""
    import tempfile

    from services import cast_io

    def collect():
        st = _store()
        if ids:
            npcs = [st.npc(project_id, i) for i in dict.fromkeys(ids)]
        else:
            npcs = st.npcs(project_id)
        if len(npcs) > cast_io.MAX_NPCS:
            raise ValueError(f"a cast file holds at most {cast_io.MAX_NPCS} NPCs; choose some")
        out = []
        for n in npcs:
            picture = st.portrait(project_id, n.id) if n.has_portrait else None
            out.append(cast_io.OutNpc(n.id, n.revision, card_of(n), picture[0] if picture else None))
        return out
    items = await _db_raw(collect)

    def write() -> Path:
        f = tempfile.NamedTemporaryFile(prefix="cast-", suffix=".zip", dir=_imports_dir(), delete=False)
        try:
            with f:
                cast_io.export(items, secrets, f)
        except BaseException:
            Path(f.name).unlink(missing_ok=True)
            raise
        return Path(f.name)
    return await asyncio.to_thread(write)


def _import_paths(import_id: str) -> tuple[Path, Path]:
    if not _IMPORT_ID.match(import_id or ""):
        raise NotFound("no such import")
    d = _imports_dir()
    return d / f"{import_id}.part", d / f"{import_id}.json"


def _import_record(project_id: str, account_id: str, import_id: str) -> tuple[Path, dict]:
    part, meta = _import_paths(import_id)
    try:
        rec = json.loads(meta.read_text())
    except (OSError, ValueError):
        raise NotFound("no such import") from None
    if rec.get("project_id") != project_id or rec.get("account_id") != account_id:
        raise NotFound("no such import")
    return part, rec


def import_begin(project_id: str, account_id: str) -> str:
    """A new upload, in parts of at most 8 MiB, in order. Uploads left a day are cleared here."""
    import time
    d = _imports_dir()
    for f in d.iterdir():
        try:
            if time.time() - f.stat().st_mtime > IMPORT_KEEP_S:
                f.unlink()
        except OSError:
            pass
    import_id = uuid.uuid4().hex
    part, meta = _import_paths(import_id)
    part.write_bytes(b"")
    meta.write_text(json.dumps({"project_id": project_id, "account_id": account_id}))
    return import_id


def import_part(project_id: str, account_id: str, import_id: str, offset: int, data: bytes) -> int:
    """Append a part at `offset`, which must be the size so far (Stale with that size if not). The new size."""
    from services import cast_io
    part, _ = _import_record(project_id, account_id, import_id)
    if len(data) > IMPORT_PART_MAX:
        raise ValueError("a part is at most 8 MiB")
    size = part.stat().st_size
    if offset != size:
        raise Stale(size)
    if size + len(data) > cast_io.MAX_TOTAL:
        raise ValueError("a cast file is at most 1 GiB")
    with part.open("ab") as f:
        f.write(data)
    return size + len(data)


async def import_finish(project_id: str, account_id: str, import_id: str) -> dict:
    """Read the uploaded cast file and add its NPCs as new ones (new ids; a name already in the project gets
    " (2)"). Nothing in the project is changed. Every card and picture is checked before any is added, one
    card at a time; if adding fails partway, the ones added are taken out again. The upload is gone after,
    unless the database was down (Unavailable), so the same upload can be finished again.
    CastFileError, or a 400 HTTPException for a picture, says what was refused."""
    from services import cast_io
    from services.cast_store import name_key
    part, _ = _import_record(project_id, account_id, import_id)
    keep = False
    try:
        def check() -> int:
            with cast_io.CastFile(part) as cf:
                for entry in cf.entries:
                    _picture(cf.card(entry).card)                   # refused here, before anything is written
                return len(cf.entries)
        await asyncio.to_thread(check)
        taken = {name_key(n.name) for n in await _db_raw(lambda: _store().npcs(project_id, archived=True))} | \
            {name_key(n.name) for n in await _db_raw(lambda: _store().npcs(project_id))}

        def add() -> dict:
            st, added, renamed = _store(), [], []
            try:
                with cast_io.CastFile(part) as cf:
                    for entry in cf.entries:
                        card = cf.card(entry).card
                        picture = _picture(card)
                        name = cast_io.free_name(card.name, taken)
                        taken.add(name_key(name))
                        if name != card.name:
                            renamed.append({"from": card.name, "to": name})
                        made = st.create(project_id, _doc(card.model_copy(update={"name": name, "image": None})),
                                         picture)
                        added.append({"id": made.id, "name": made.name})
            except BaseException:
                for a in added:                                     # all or nothing
                    try:
                        st.delete(project_id, a["id"])
                    except Exception:  # noqa: BLE001 - best effort; the first error is reported
                        log.warning("import %s: could not take back %s", import_id, a["id"])
                raise
            return {"added": added, "renamed": renamed}
        try:
            return await _db_raw(add)
        except Unavailable:
            keep = True
            raise
    finally:
        if not keep:
            for f in _import_paths(import_id):
                f.unlink(missing_ok=True)


# --------------------------------------------------------------------------
# A whole cast from one document (N3_PLAN.md S-5, D-8)
# --------------------------------------------------------------------------
CAST_SOURCE_KEEP_S = 3600.0
CAST_PICK_MAX = 30
_cast_sources: dict = {}      # source id -> (project, account, file name, text, people, monotonic time)


def _cast_source(project_id: str, account_id: str, source_id: str):
    import time
    for sid in [k for k, v in _cast_sources.items() if time.monotonic() - v[5] > CAST_SOURCE_KEEP_S]:
        del _cast_sources[sid]
    got = _cast_sources.get(source_id or "")
    if got is None or got[0] != project_id or got[1] != account_id:
        raise creator.CreatorError("that document is no longer here (kept an hour); send it again")
    return got


async def read_cast_document(name: str, data_b64: str) -> tuple[str, str]:
    """(file name, text) of a cast document; CreatorError for one that can't be read or has no text."""
    try:
        data = base64.b64decode(data_b64 or "", validate=False)
    except ValueError:
        raise creator.CreatorError("that file didn't arrive whole") from None
    name = Path(name or "document.txt").name[:120]
    text = await asyncio.to_thread(creator.read_source, name, data)
    if not text.strip():
        raise creator.CreatorError(f"{name} has no text to read")
    return name, text


async def cast_people(project_id: str, account_id: str, name: str, text: str, progress=None) -> dict:
    """List the people a read document describes (at most 30). The text is kept an hour, for this account,
    under the returned `source_id`. CreatorError for the model down."""
    import time

    from services import creator_kinds
    people = await creator_kinds.list_people(kobold, name, text, progress)
    sid = uuid.uuid4().hex
    _cast_sources[sid] = (project_id, account_id, name, text, people, time.monotonic())
    return {"source_id": sid, "name": name, "people": people}


async def start_cast_listing(project_id: str, account_id: str, name: str, data_b64: str):
    """The document read now (a bad file is refused at once), its people listed by a job (the user's
    decision, D-21): a long document is many model calls. The job's result is `cast_people`'s."""
    from services import jobs
    name, text = await read_cast_document(name, data_b64)

    async def run(job):
        async def progress(msg):
            job.progress = msg
        job.progress = "reading for people"
        return await cast_people(project_id, account_id, name, text, progress)
    return jobs.start(project_id, account_id, "cast-people", run, queue=True, capped=False,
                      title=f"Reading {name} for people", link="#/create-ai")


def cast_names(project_id: str, account_id: str, source_id: str, names) -> list[dict]:
    """The people to make: each name 1–60 characters, at most 30, each once, with its line if listed."""
    from services import creator_kinds
    _, _, _, _, listed, _ = _cast_source(project_id, account_id, source_id)
    out, seen = [], set()
    for raw in names or []:
        name = " ".join(str(raw or "").split())
        if not 1 <= len(name) <= creator_kinds.PERSON_NAME_CHARS:
            raise creator.CreatorError("each name is 1 to 60 characters")
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        line = next((p["line"] for p in listed if p["name"].lower() == name.lower()), "")
        out.append({"name": name, "line": line})
    if not out:
        raise creator.CreatorError("pick at least one person")
    if len(out) > CAST_PICK_MAX:
        raise creator.CreatorError(f"pick at most {CAST_PICK_MAX} at a time")
    return out


async def cast_person(w: Where, source_id: str, person: dict, progress=None, doc: Optional[tuple] = None,
                      mode: str = "fast") -> dict:
    """One person from a cast document, as an interview: the document is its source, the person its subject.
    It takes in only what the document says. Detailed, it then waits, `asking`, for the GM to answer the rest
    in Create with AI (READ_THEN_ASK_PLAN.md D-1). Fast, the AI fills the rest, marked as the AI's, and it ends
    `generated` for the GM to review (FAST_OR_DETAILED_PLAN.md D-3). Nothing joins the cast here. `doc` is (file name, text), taken when the job was
    queued, so a job that waits past the hour the document is kept still has it."""
    _check_mode(mode)

    async def say(text: str) -> None:
        if progress is not None:
            await progress(text)

    name, text = doc or _cast_source(w.project_id, w.account_id, source_id)[2:4]
    iv = creator.start("character", f"{person['name']}, from {name}"[:120])
    iv.context = {"about": await _cast(project_about, w.project_id), "subject": dict(person)}
    kind = creator.kind_of(iv)
    creator.set_value(iv, kind.named("name"), person["name"], "yours", f"picked from {name}")
    await asyncio.to_thread(_save, w, iv)
    async with w.lock(iv.id):
        try:
            src = await asyncio.to_thread(creator.add_source_text, w.box, iv, name, text)
            await say(f"Reading {name} for {person['name']}")
            await creator.digest(kobold, w.box, iv, src)
            filled = await creator.fill_from_sources(kobold, iv)
            if mode != "fast":
                # The rest is the GM's to answer (D-1, D-4): after_source says what's still needed, no model call.
                iv = await creator.after_source(kobold, iv, kind, _read_message(kind, name, filled))
        except BaseException:
            await _forget_unread(w, iv.id)
            raise
        if mode == "fast":
            iv = await _decide_rest(w, iv, kind, say)
        iv.working = ""
        await asyncio.to_thread(_save, w, iv)
    return {"interview_id": iv.id, "name": person["name"]}


def start_cast_jobs(w: Where, source_id: str, names, mode: str = "fast") -> list:
    """One job per person (D-8), queued together; they run one at a time like every job."""
    _check_mode(mode)
    from services import jobs
    people = cast_names(w.project_id, w.account_id, source_id, names)
    doc = tuple(_cast_source(w.project_id, w.account_id, source_id)[2:4])   # each job holds the text it needs
    out = []
    for person in people:
        async def run(job, person=person):
            async def progress(text):
                job.progress = text
            return await cast_person(w, source_id, person, progress, doc, mode)
        out.append(jobs.start(w.project_id, w.account_id, "cast-person", run, queue=True, capped=False,
                              title=f"Cast: {person.get('name') if isinstance(person, dict) else person}",
                              link="#/create-ai"))
    return out


# --------------------------------------------------------------------------
# The chat test console (N2_PLAN.md S-9, D-14): keeps nothing (services/console.py)
# --------------------------------------------------------------------------
async def console_events(project_id: str, npc_id: str, secrets: bool, persona, turns):
    """The reply's events, for a caller whose access was checked: the card as their role reads it.
    A bad persona or turns, or no such NPC, is an HTTPException before anything streams."""
    from services import console
    try:
        p, t = console.persona_of(persona), console.turns_of(turns)
    except console.ConsoleError as exc:
        raise HTTPException(400, str(exc))
    n = await _cast(lambda: _store().npc(project_id, npc_id))
    card = card_of(n) if secrets else card_io.without_secrets(card_of(n))
    return console.reply(kobold, card, p, t)


async def console_for(project_id: str, npc_id: str, persona, turns, cur: Ctx):
    """The page's way in: owner, editor and tester may test (D-4); a tester's prompt has no secrets."""
    a = await _project_access(project_id, cur, "test")
    return await console_events(project_id, npc_id, a.secrets, persona, turns)


# --------------------------------------------------------------------------
# Portrait templates (N3_PLAN.md S-1, D-3): the page and /api/v1 both come here
# --------------------------------------------------------------------------
def _template_view(t, built_in: bool = False) -> dict:
    """A template or preset as the page and the API show it. `built_in` (N3) is kept, and true, for presets."""
    # What a content hub knows it by (services/hub.py) is kept in the document but isn't part of the template.
    doc = {k: v for k, v in t.doc.items() if k != "hub"}
    return {"id": t.id, "revision": t.revision, "is_default": t.is_default, "built_in": built_in,
            "preset": built_in, "template": doc, **({"hub": t.doc["hub"]} if t.doc.get("hub") else {})}


def _built_in_template(is_default: bool):
    """The code's own copy of the FLUX.2 preset: used when the library has none (PRESETS_PLAN.md D-3)."""
    from services import portrait_templates as pt
    from services.cast_store import Template
    return Template(pt.BUILT_IN_ID, pt.built_in(), 1, is_default)


def _is_preset_id(template_id: str) -> bool:
    return (template_id or "").startswith(("builtin.", "preset."))


def _styles(project_id: str):
    """(presets, the project's own, the default's id): the project's own default, else the preset it chose,
    else the FLUX.2 preset, else the code's built-in (D-3)."""
    from services import portrait_templates as pt
    st = _store()
    presets, own = st.presets(), st.templates(project_id)
    ids = {t.id for t in presets}
    chosen = st.project_default_preset(project_id)
    default = (next((t.id for t in own if t.is_default), None) or (chosen if chosen in ids else None)
               or pt.BUILT_IN_ID)
    if pt.BUILT_IN_ID not in ids and default == pt.BUILT_IN_ID:
        presets = [_built_in_template(False), *presets]          # the library lost FLUX.2: the code's copy
    presets = [replace(t, is_default=(t.id == default)) for t in presets]
    return presets, own, default


async def _db_raw(fn):
    """A store call off the event loop, its errors left as the store's (NotFound, Stale with the current
    revision, Unavailable), for callers that answer them their own way."""
    return await asyncio.to_thread(fn)


async def portrait_templates(project_id: str) -> dict:
    """The presets (marked), then the project's own templates, and which one is the default."""
    presets, own, default = await _db_raw(lambda: _styles(project_id))
    return {"default": default,
            "templates": [_template_view(t, True) for t in presets] + [_template_view(t) for t in own]}


async def portrait_template(project_id: str, template_id: str) -> dict:
    """One of the project's own templates, or a preset. NotFound for neither."""
    presets, own, _ = await _db_raw(lambda: _styles(project_id))
    t = next((t for t in own if t.id == template_id), None)
    if t is not None:
        return _template_view(t)
    p = next((t for t in presets if t.id == template_id), None)
    if p is None:
        raise NotFound("no such template")
    return _template_view(p, True)


async def default_template(project_id: str) -> dict:
    """The document a portrait uses when none is named."""
    return (await template_for(project_id))["template"]


async def template_for(project_id: str, template_id: Optional[str] = None) -> dict:
    """The template a portrait uses, as `portrait_template` gives it: the one named, else the default."""
    if template_id:
        return await portrait_template(project_id, template_id)
    presets, own, default = await _db_raw(lambda: _styles(project_id))
    t = next((t for t in own if t.id == default), None)
    return _template_view(t) if t else _template_view(next(p for p in presets if p.id == default), True)


async def portrait_prompt(project_id: str, card, template_id: Optional[str] = None) -> dict:
    """The compiled prompt for `card` (N3 S-2, D-5), with the template id and revision it came from."""
    from services import portrait_prompt as pp
    t = await template_for(project_id, template_id)
    return {**pp.compile(card, t["template"]).as_dict(), "template_id": t["id"], "template_revision": t["revision"],
            "family": t["template"]["model"]["family"]}


# --------------------------------------------------------------------------
# Portrait jobs and candidates (N3_PLAN.md S-4, D-6, D-7)
# --------------------------------------------------------------------------
CANDIDATE_DAYS = 30
COUNT_MAX = 4
DRAFT_TEMPLATE_ID = "draft"     # a candidate drawn with an unsaved style (STYLE_MAKER_PLAN.md D-6)


def comfy_client():
    """The ComfyUI client portrait jobs use (tests swap this for one on tests/fake_comfy_server.py)."""
    from services.comfy import ComfyClient
    return ComfyClient()


def _candidate_view(c) -> dict:
    return {"id": c.id, "npc_id": c.npc_id, "prompt": c.prompt, "negative": c.negative, "seed": c.seed,
            "batch_index": c.batch_index, "checkpoint": c.checkpoint, "family": c.family,
            "template_id": c.template_id, "template_revision": c.template_revision, "created_by": c.created_by,
            "created_at": c.created_at, "approved_at": c.approved_at or None}


async def prune_candidates() -> int:
    """Unapproved candidates older than CANDIDATE_DAYS go (D-7). Cheap; run when jobs start."""
    from datetime import datetime, timedelta, timezone
    before = (datetime.now(timezone.utc) - timedelta(days=CANDIDATE_DAYS)).isoformat()
    return await _db_raw(lambda: _store().prune_candidates(before))


async def draw_portraits(job, project_id: str, npc_id: str, created_by: str, template_id: Optional[str] = None,
                         prompt: Optional[str] = None, count: int = 2, seed: Optional[int] = None,
                         draft: Optional[dict] = None) -> dict:
    """One portrait job: compile (or take the GM's edited prompt), draw `count` pictures in one ComfyUI run
    while holding the GPU turn, and keep them as candidates. The NPC itself is never changed here.
    `draft`: an unsaved style to draw with instead (Try it, STYLE_MAKER_PLAN.md S-3, D-6); its pictures are
    kept with template id "draft", revision 0."""
    import secrets as _secrets

    from services import gpu, portraits
    from services import portrait_prompt as pp
    from services.comfy import graphs

    from services.comfy import ComfyError, NotInstalled

    from services import portrait_templates as _pt
    n = await _db_raw(lambda: _store().npc(project_id, npc_id))
    t = ({"id": DRAFT_TEMPLATE_ID, "revision": 0, "template": _pt.check(draft)} if draft is not None
         else await template_for(project_id, template_id))
    seed = _secrets.randbelow(2 ** 32) if seed is None else int(seed)
    client = comfy_client()
    note = ""
    border = t["template"].get("border")      # kept on a fallback too (BORDERS_AND_TASKS_PLAN.md D-14)

    async def files(profile):
        known = {kind: await client.installed(kind) for kind in graphs.needs(profile)}
        return await client.check(graphs.needs(profile, known))     # FLUX.2's encoder and VAE as installed
    job.progress = "waiting for the GPU"
    async with gpu.turn():
        job.progress = "checking ComfyUI"
        try:
            installed = await files(t["template"]["model"])
        except NotInstalled as missing:
            # No room for this model: its fallback preset, one step (PRESETS_PLAN.md D-4).
            fb = t["template"].get("fallback")
            if not fb:
                raise
            try:
                f = await portrait_template(project_id, fb)
            except NotFound:
                raise ComfyError(f"{missing}, and its fallback preset is gone") from None
            try:
                installed = await files(f["template"]["model"])
            except NotInstalled as also:
                raise ComfyError(f"{missing}, and for its fallback {f['template']['name']}, {also}") from None
            note = f"drawn with {f['template']['name']}: {missing.name} isn't installed"
            t = f
            job.progress = note
        card = card_of(n)
        compiled = pp.compile(card, {**t["template"], **({"border": border} if border else {})})
        positive = (" ".join((prompt or "").split())[:pp.POSITIVE_MAX] if prompt and prompt.strip()
                    else compiled.positive)
        profile = t["template"]["model"]
        graph = graphs.build(profile, positive, compiled.negative, seed, count, installed)
        pid = await client.queue(graph)
        job.on_cancel = lambda: client.interrupt(pid)
        job.progress = "queued in ComfyUI"

        def progress(state):
            job.progress = {"queued": "queued in ComfyUI", "drawing": "drawing"}.get(state, state)
        try:
            pictures = await client.wait(pid, progress)
        except BaseException:
            # Failed, timed out or cancelled: ComfyUI stops too before the GPU turn is given back.
            try:
                await asyncio.shield(client.interrupt(pid))
            except BaseException:  # noqa: BLE001 - best effort; the original error is what matters
                pass
            raise
        finally:
            job.on_cancel = None
    try:
        await client.forget(pid)
    except Exception:  # noqa: BLE001 - ComfyUI's history is its own to keep
        pass
    items = []
    for i, raw in enumerate(pictures[:count]):
        if compiled.border and compiled.border.get("name"):
            from services import nameplate
            raw = await asyncio.to_thread(nameplate.letter, raw, card.name, compiled.border["lettering"])
        data, kind = portraits.portrait(raw)
        items.append({"image": data, "image_type": kind, "prompt": positive, "negative": compiled.negative,
                      "seed": seed, "batch_index": i, "checkpoint": profile["checkpoint"],
                      "family": profile["family"], "template_id": t["id"], "template_revision": t["revision"],
                      "created_by": created_by})
    made = await _db_raw(lambda: _store().add_candidates(project_id, npc_id, items))
    return {"npc_id": npc_id, "candidate_ids": [c.id for c in made], **({"note": note} if note else {})}


async def make_style(job, project_id: str, description: str, look_for: str = "", name: str = "",
                     sources: Optional[list] = None, passages: Optional[list] = None) -> dict:
    """A portrait style written with AI (STYLE_MAKER_PLAN.md S-2): passages read from `sources` ({"name",
    "data_b64"} or {"name", "text"}), unless a retry sends back the `passages` read before; then the style, on
    the project's default style's model settings. The result is unsaved: {"draft", "marks", "passages"}, or
    {"error", "passages"} when the model's style can't be used, so a retry doesn't read again."""
    import base64
    from services import creator, style_maker as sm

    description = " ".join((description or "").split())[:sm.DESCRIPTION_MAX]
    if not description:
        raise ValueError("describe the look you want first")
    base = (await template_for(project_id))["template"]
    words = sm.look_for_words(description, look_for)
    found: list = []
    if passages is not None:
        found = [sm.Passage(str(p.get("text") or "")[:sm.PASSAGE_CHARS], int(p.get("where") or 0))
                 for p in passages[:sm.PASSAGES_MAX] if isinstance(p, dict) and str(p.get("text") or "").strip()]
    else:
        for src in (sources or [])[:sm.SOURCES_MAX]:
            label = str(src.get("name") or "document")[:120]
            job.progress = f"reading {label}"
            if src.get("text") is not None:
                text = str(src["text"])[:sm.SOURCE_CHARS]
            else:
                try:
                    data = base64.b64decode(str(src.get("data_b64") or ""), validate=True)
                except ValueError:
                    raise ValueError(f"{label} didn't arrive whole; add it again") from None
                text = await asyncio.to_thread(creator.read_source, label, data, sm.SOURCE_CHARS)

            async def progress(msg, label=label):
                job.progress = f"{label}: {msg[:1].lower()}{msg[1:]}"
            found += await sm.passages(kobold, text, words, progress)
        found = found[:sm.PASSAGES_MAX]
    kept = [{"text": p.text, "where": p.where} for p in found]
    job.progress = "writing the style"
    try:
        d = await sm.write_style(kobold, description, found, base, name)
    except creator.CreatorError as exc:
        return {"error": str(exc), "passages": kept, "look_for": words}
    return {"draft": d.template, "marks": d.marks, "passages": kept, "look_for": words}


async def portrait_candidates(project_id: str, npc_id: str) -> list[dict]:
    return [_candidate_view(c) for c in await _db_raw(lambda: _store().candidates(project_id, npc_id))]


async def approve_candidate(project_id: str, candidate_id: str):
    """The candidate becomes its NPC's portrait (the only way one does, D-7). The NPC as stored after."""
    return await _db_raw(lambda: _store().approve_candidate(project_id, candidate_id))


async def _check_fallback(doc: dict, own_id: Optional[str]) -> None:
    """A template's `fallback` must be another preset in the library (PRESETS_PLAN.md D-4)."""
    from services import portrait_templates as pt
    fb = doc.get("fallback")
    if not fb:
        return
    if fb == own_id:
        raise pt.TemplateError("fallback", "can't be itself")
    try:
        await _db_raw(lambda: _store().preset(fb))
    except NotFound:
        raise pt.TemplateError("fallback", "no such preset") from None


async def save_portrait_template(project_id: str, template_id: Optional[str], doc, revision: Optional[int]) -> dict:
    """A new template (`template_id` None) or an edit of one at `revision`. TemplateError for a bad
    document, ValueError past the limit, Stale for an old revision; a preset is changed only in the library."""
    from services import portrait_templates as pt
    if _is_preset_id(template_id):
        raise ValueError("a preset is changed by an admin, in Settings; copy it to make your own")
    clean = pt.check(doc)
    await _check_fallback(clean, template_id)
    if template_id is None:
        if len(await _db_raw(lambda: _store().templates(project_id))) >= pt.MAX_PER_PROJECT:
            raise ValueError(f"a project keeps at most {pt.MAX_PER_PROJECT} portrait templates")
        template_id = uuid.uuid4().hex
    else:
        kept = (await _db_raw(lambda: _store().template(project_id, template_id))).doc.get("hub")
        if kept:                                # an edit keeps the id it is published under (content hub D-31)
            clean["hub"] = kept
    await _db_raw(lambda: _store().ensure_project(project_id))
    return _template_view(await _db_raw(lambda: _store().put_template(project_id, template_id, clean, revision)))


def _unclash(name: str, taken: set) -> str:
    """`name`, or "name (2)", "(3)"… when a style already has it."""
    from services import portrait_templates as pt
    if name.lower() not in taken:
        return name
    n = 2
    while True:
        cand = f"{name[:pt.NAME_MAX - len(f' ({n})')]} ({n})"
        if cand.lower() not in taken:
            return cand
        n += 1


async def import_portrait_templates(project_id: str, text, presets: bool = False) -> dict:
    """The styles in an exported file, each made a new style of the project (or, with `presets`, a new preset;
    who may is the caller's to check). Nothing is overwritten. All or none: a file with a bad style, or more
    than there's room for, imports nothing. A name already used gets " (2)"; a fallback preset this install
    lacks is dropped and said. {"imported": [{"id", "name"}], "notes": [...]}"""
    from services import portrait_templates as pt
    docs = pt.read_file(text)
    pre = await _db_raw(lambda: _store().presets())
    existing = pre if presets else await _db_raw(lambda: _store().templates(project_id))
    limit = pt.MAX_PRESETS if presets else pt.MAX_PER_PROJECT
    if len(existing) + len(docs) > limit:
        room = max(0, limit - len(existing))
        raise ValueError(f"that file has {len(docs)} style{'s' if len(docs) != 1 else ''} and there's room for "
                         f"{room} (at most {limit}); nothing was imported")
    preset_ids = {t.id for t in pre} | {pt.BUILT_IN_ID}
    taken = {t.doc.get("name", "").lower() for t in existing}
    notes, ready = [], []
    for d in docs:
        d = dict(d)
        if d.get("fallback") and d["fallback"] not in preset_ids:
            notes.append(f"{d['name']}: its fallback preset isn't on this npc_maker, so it has none")
            d.pop("fallback")
        d["name"] = _unclash(d["name"], taken)
        taken.add(d["name"].lower())
        ready.append(d)
    made = []
    for d in ready:
        v = await (save_portrait_preset(None, d, None) if presets else save_portrait_template(project_id, None, d, None))
        made.append({"id": v["id"], "name": v["template"]["name"]})
    return {"imported": made, "notes": notes}


# --- content hubs (jp-parent spec-content-hub.md S-6; services/hub.py) --------------------------
async def _drawn_with(project_id: str, doc: dict) -> str:
    """What portraits in this style will be drawn with, when its own model isn't installed; "" when it is, or when
    ComfyUI can't say."""
    from services.comfy import ComfyError, NotInstalled, graphs
    client = comfy_client()

    async def missing(profile) -> str:
        known = {kind: await client.installed(kind) for kind in graphs.needs(profile)}
        try:
            await client.check(graphs.needs(profile, known))
        except NotInstalled as exc:
            return exc.name
        return ""
    try:
        gone = await missing(doc["model"])
        if not gone:
            return ""
        if doc.get("fallback"):
            fb = (await portrait_template(project_id, doc["fallback"]))["template"]
            if not await missing(fb["model"]):
                return f"{gone} isn't installed, so it will be drawn with {fb['name']}"
        return f"{gone} isn't installed, and it has nothing to draw with instead until it is"
    except (ComfyError, NotFound):
        return ""


async def hub_add(project_id: str, styles: list, characters: list, dry_run: bool = False, tags: tuple = ()) -> dict:
    """Picked styles and characters from a content hub, made the project's own (services.hub.add)."""
    from services import hub
    out = await _db_raw(lambda: hub.add(_store(), hub.hub(), project_id, styles, characters, dry_run, tags, _unclash))
    for s in out["styles"]:
        if s["how"] == "added" and s["template_id"]:
            said = await _drawn_with(project_id, (await portrait_template(project_id, s["template_id"]))["template"])
            if said:
                out["notes"].append(f"{s['added_as']}: {said}")
    return out


async def delete_portrait_template(project_id: str, template_id: str) -> None:
    if _is_preset_id(template_id):
        raise ValueError("a preset is deleted by an admin, in Settings")
    await _db_raw(lambda: _store().delete_template(project_id, template_id))


async def set_default_portrait_template(project_id: str, template_id: str) -> dict:
    """The project's default: one of its own templates, or a preset (D-3). NotFound for neither."""
    from services import portrait_templates as pt

    def go():
        st = _store()
        st.ensure_project(project_id)
        if _is_preset_id(template_id):
            if template_id != pt.BUILT_IN_ID:
                st.preset(template_id)                         # NotFound if it isn't one
            st.set_default_template(project_id, None)
            # FLUX.2 is what no choice means (D-3), and works even after an admin deleted its preset.
            st.set_project_default_preset(project_id, None if template_id == pt.BUILT_IN_ID else template_id)
        else:
            st.set_default_template(project_id, template_id)
            st.set_project_default_preset(project_id, None)
    await _db_raw(go)
    return await portrait_templates(project_id)


# --- the preset library (PRESETS_PLAN.md D-1, D-7): admins change it -------------------------
async def portrait_presets() -> list[dict]:
    return [_template_view(t, True) for t in await _db_raw(lambda: _store().presets())]


async def save_portrait_preset(preset_id: Optional[str], doc, revision: Optional[int]) -> dict:
    """A new preset (`preset_id` None) or an edit at `revision`. TemplateError, ValueError past the limit,
    Stale, NotFound. Who may is the caller's to check (admins only)."""
    from services import portrait_templates as pt
    clean = pt.check(doc)
    await _check_fallback(clean, preset_id)
    if preset_id is None:
        if len(await _db_raw(lambda: _store().presets())) >= pt.MAX_PRESETS:
            raise ValueError(f"npc_maker keeps at most {pt.MAX_PRESETS} presets")
        preset_id = f"preset.{uuid.uuid4().hex}"
    return _template_view(await _db_raw(lambda: _store().put_preset(preset_id, clean, revision)), True)


async def delete_portrait_preset(preset_id: str) -> None:
    """Gone from the library; projects that had it as their default go back to the FLUX.2 preset (D-3)."""
    await _db_raw(lambda: _store().delete_preset(preset_id))


CREATORS = "/api/projects/{project_id}/creators"


@app.get(CREATORS)
async def list_interviews(project_id: str, cur: Ctx = Depends(get_ctx)):
    return await iv_list(await _where(project_id, cur))


@app.post(CREATORS)
async def start_interview(project_id: str, req: InterviewStart, cur: Ctx = Depends(get_ctx)):
    return await iv_start(await _where(project_id, cur), req)


@app.get(CREATORS + "/{iid}")
async def get_interview(project_id: str, iid: str, cur: Ctx = Depends(get_ctx)):
    return await iv_get(await _where(project_id, cur), iid)


@app.delete(CREATORS + "/{iid}")
async def delete_interview(project_id: str, iid: str, cur: Ctx = Depends(get_ctx)):
    return await iv_delete(await _where(project_id, cur), iid)


@app.post(CREATORS + "/{iid}/sources")
async def add_interview_source(project_id: str, iid: str, req: InterviewSourceUpload, cur: Ctx = Depends(get_ctx)):
    return iv_add_source(await _where(project_id, cur), iid, req)


@app.post(CREATORS + "/{iid}/next")
async def begin_interview(project_id: str, iid: str, cur: Ctx = Depends(get_ctx)):
    return iv_next(await _where(project_id, cur), iid)


@app.post(CREATORS + "/{iid}/answer")
async def answer_interview(project_id: str, iid: str, req: InterviewAnswer, cur: Ctx = Depends(get_ctx)):
    return iv_answer(await _where(project_id, cur), iid, req)


@app.put(CREATORS + "/{iid}/aspects/{key}")
async def edit_interview_aspect(project_id: str, iid: str, key: str, req: InterviewEdit, cur: Ctx = Depends(get_ctx)):
    return await iv_edit(await _where(project_id, cur), iid, key, req)


@app.put(CREATORS + "/{iid}/basis")
async def set_interview_basis(project_id: str, iid: str, req: BasisIn, cur: Ctx = Depends(get_ctx)):
    return await iv_basis(await _where(project_id, cur), iid, req)


@app.post(CREATORS + "/{iid}/generate")
async def generate_interview(project_id: str, iid: str, cur: Ctx = Depends(get_ctx)):
    return iv_generate(await _where(project_id, cur), iid)


@app.post(CREATORS + "/{iid}/import")
async def import_interview(project_id: str, iid: str, cur: Ctx = Depends(get_ctx)):
    return await iv_import(await _where(project_id, cur), iid)


@app.get(CREATORS + "/{iid}/files")
async def interview_files(project_id: str, iid: str, cur: Ctx = Depends(get_ctx)):
    return await iv_files(await _where(project_id, cur), iid)


# --------------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=7865)
