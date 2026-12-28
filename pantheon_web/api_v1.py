"""`/api/v1`: the cast for other tools — Mythwarden, narrative_engine, scripts (N2_PLAN.md S-5, D-5, D-6).

Every call carries a jp-auth access token for one project (``Authorization: Bearer …``), checked against
jp-auth's keys by bifrost. The caller's role in that project decides what it may do, by the same table
as the page (``services/access.py``, D-4): no role, a token for another project, or a project deleted here
(its tombstone, D-9) is a 404, as if it weren't there; a role that can't do it is a 403. Testers and
viewers never get a secret: every NPC they read goes through ``card_io.without_secrets``.

Each project route declares its rule once, in ``RULES``, and what a client's manifest must allow for it, in
``ACTS`` (S-6, D-7: a request naming its client in ``Jotunheim-Client`` is narrowed by that client's
manifest for the project, never widened); a test walks every route and fails on one that doesn't. Errors are problem+json (RFC 9457) with the contract's types, plus ``unavailable`` when the cast
database can't be reached. ``openapi/v1.json`` is this router's OpenAPI document; regenerate it with

    .venv/bin/python -m pantheon_web.api_v1 > openapi/v1.json

Additive changes only: a client written against v1 keeps working.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from bifrost.auth import fastapi as bf
from bifrost.auth.tokens import Claims

from models.schema import BasisIn

log = logging.getLogger("pantheon.api_v1")

router = APIRouter(prefix="/api/v1")
PROJECT = "/api/v1/projects/{project_id}"
_bearer = HTTPBearer(auto_error=False, bearerFormat="JWT", description="A jp-auth access token for the project")

# What each project route needs of the caller's role (services.access ACTIONS), and of a client's manifest
# (services.manifests ALLOW; None: the manifest doesn't apply). Keyed by (method, path) as routed.
RULES: Dict[tuple, str] = {}
ACTS: Dict[tuple, Optional[str]] = {}


def _rule(method: str, path: str, need: str, act: Optional[str]) -> tuple:
    RULES[(method, PROJECT + path)] = need
    ACTS[(method, PROJECT + path)] = act
    return method, PROJECT[len("/api/v1"):] + path


# ---- problems -------------------------------------------------------------------------------------
class Problem(Exception):
    """A problem+json answer: one of bifrost's types, or `unavailable` (503)."""

    def __init__(self, code: str, detail: str = "", **extra: Any):
        super().__init__(detail)
        self.code, self.detail, self.extra = code, detail, extra


def _answer(code: str, detail: str = "", **extra: Any) -> JSONResponse:
    if code == "unavailable":
        body = {"type": bf.PROBLEM + code, "title": "The cast can't be reached right now", "status": 503}
        if detail:
            body["detail"] = detail
        return JSONResponse(body, 503, {"Cache-Control": "no-store", "Retry-After": "5"},
                            media_type="application/problem+json")
    out = bf.problem(code, detail)
    if extra:
        import json
        body = {**json.loads(out.body), **extra}
        out = JSONResponse(body, out.status_code, {k: v for k, v in out.headers.items() if k.lower() != "content-length"},
                           media_type="application/problem+json")
    return out


def install(app: FastAPI) -> None:
    """The router, and its problem answers. Validation errors elsewhere in the app keep FastAPI's shape."""
    app.include_router(router)
    bf.install(app)

    @app.exception_handler(Problem)
    async def _problem(request: Request, exc: Problem) -> JSONResponse:
        return _answer(exc.code, exc.detail, **exc.extra)

    default = app.exception_handlers.get(RequestValidationError)

    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, exc: RequestValidationError):
        if request.url.path.startswith("/api/v1/"):
            first = (exc.errors() or [{}])[0]
            where = ".".join(str(p) for p in first.get("loc", ()) if p != "body")
            return _answer("invalid-request", f"{where}: {first.get('msg', 'not valid')}" if where else
                           str(first.get("msg", "not valid")))
        if default is not None:
            return await default(request, exc)
        from fastapi.exception_handlers import request_validation_exception_handler
        return await request_validation_exception_handler(request, exc)


@contextlib.contextmanager
def _store_errors():
    import sqlalchemy

    from services import cast_store, db_settings
    try:
        yield
    except cast_store.NotFound as exc:
        raise Problem("not-found", str(exc) or "no such NPC") from None
    except cast_store.Stale as exc:
        raise Problem("conflict", "this was changed since that revision", revision=exc.current) from None
    except cast_store.Archived as exc:
        raise Problem("conflict", str(exc), archived=True) from None
    except (cast_store.Unavailable, cast_store.StoreError, db_settings.SettingsError, sqlalchemy.exc.SQLAlchemyError) as exc:
        log.warning("cast database: %s", type(exc).__name__)
        raise Problem("unavailable", "the cast database can't be reached; nothing was changed") from None
    except ValueError as exc:
        raise Problem("invalid-request", str(exc)) from None


async def _capped_body(request: Request, cap: int, too_big: str) -> bytes:
    """The request's body, refused as soon as it passes `cap` bytes: by its Content-Length before reading, else
    while it streams in, so an oversized body is never held whole (review of PORTRAIT_API_PLAN.md)."""
    told = request.headers.get("content-length", "")
    if told.isdigit() and int(told) > cap:
        raise Problem("invalid-request", too_big)
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > cap:
            raise Problem("invalid-request", too_big)
        chunks.append(chunk)
    return b"".join(chunks)


def _inline_schema(model) -> dict:
    """A model's JSON schema with its `$defs` written in place, for a raw-body route's `openapi_extra` (a
    `#/$defs/…` reference would be read against the whole document and resolve to nothing)."""
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})

    def walk(node):
        if isinstance(node, dict):
            ref = node.get("$ref", "")
            if ref.startswith("#/$defs/"):
                return walk(defs[ref.rsplit("/", 1)[-1]])
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node
    return walk(schema)


async def _db(fn):
    import main
    with _store_errors():
        return await asyncio.to_thread(lambda: fn(main._store()))


# ---- who is calling ---------------------------------------------------------------------------------
@dataclass(frozen=True)
class Who:
    claims: Claims
    project_id: str
    role: str
    client: Optional[str] = None
    tags: tuple = ()                   # the client's manifest's, for what it creates

    @property
    def secrets(self) -> bool:
        from services import access
        return access.can(self.role, "read_secrets")


async def who(request: Request, project_id: str,
              given: Optional[HTTPAuthorizationCredentials] = Security(_bearer)) -> Who:
    """The caller and their role in `project_id`, checked against the route's rule, then narrowed by
    their client's manifest."""
    from pantheon_web import auth
    from services import access, manifests
    route = request.scope.get("route")
    key = (request.method, getattr(route, "path", ""))
    need = RULES.get(key)
    if need is None:                                   # every project route declares one; never allow by default
        raise RuntimeError(f"no rule for {request.method} {getattr(route, 'path', '?')}")
    claims = await bf.caller(auth.client().jwks)(request, given)
    rec = await _db(lambda st: st.project(project_id))
    if rec is not None and rec.deleted_at:
        raise Problem("not-found", "no such project")
    if not access.visible(claims.role):
        raise Problem("not-found", "no such project")
    if not access.can(claims.role, need):
        raise Problem("forbidden", f"a {claims.role} can't do that in this project")
    try:
        client = manifests.client_name(request.headers.get(manifests.HEADER))
    except manifests.ManifestError as exc:
        raise Problem("invalid-request", str(exc)) from None
    act, tags = ACTS.get(key), ()
    if client and act:
        doc = await _db(lambda st: st.manifest(project_id, client))
        if doc is not None:
            if act not in doc["allow"]:
                raise Problem("forbidden", f"this project's manifest for {client} doesn't allow {act}")
            tags = tuple(doc.get("tags") or ())
    if need in ("write", "manage"):
        await _db(lambda st: st.ensure_project(project_id))
    return Who(claims, project_id, claims.role, client, tags)


# ---- shapes -----------------------------------------------------------------------------------------
class NpcOut(BaseModel):
    """An NPC: its card, whole (D-5). `card` is the stored card (V2 field names plus npc_maker's own,
    `extensions` as kept), without its secrets for a role that doesn't read them."""
    id: str
    project_id: str
    revision: int
    name: str
    tags: List[str]
    has_portrait: bool
    archived: Optional[str] = Field(None, description="When it was archived, or null")
    created_at: str
    updated_at: str
    card: Dict[str, Any]


class NpcNew(BaseModel):
    card: Dict[str, Any] = Field(..., description="The card; `name` at least")


class NpcSave(BaseModel):
    card: Dict[str, Any]
    revision: int = Field(..., description="The revision this edit was made from; a later one is a 409")


def _view(n, secrets: bool) -> dict:
    import main
    from services import card_io
    card = main.card_of(n) if secrets else card_io.without_secrets(main.card_of(n))
    return {"id": n.id, "project_id": n.project_id, "revision": n.revision, "name": n.name,
            "tags": list(n.tags or []), "has_portrait": n.has_portrait, "archived": n.archived_at or None,
            "created_at": n.created_at, "updated_at": n.updated_at,
            "card": card.model_dump(exclude={"image"})}


def _card(doc: dict):
    """A card from a client: checked by the model; a picture in it goes in as the portrait."""
    from pydantic import ValidationError

    from models.schema import CharacterCard
    try:
        return CharacterCard(**doc)
    except ValidationError as exc:
        first = exc.errors()[0]
        raise Problem("invalid-request", f"card.{'.'.join(str(p) for p in first['loc'])}: {first['msg']}") from None
    except TypeError as exc:
        raise Problem("invalid-request", f"card: {exc}") from None


def _picture(card) -> Optional[tuple]:
    import main
    from fastapi import HTTPException
    try:
        return main._picture(card)
    except HTTPException as exc:
        raise Problem("invalid-request", str(exc.detail)) from None


def _tagged(card, me: Who):
    """The client's manifest tags added to what it creates (D-7)."""
    for t in me.tags:
        if t not in card.tags:
            card.tags.append(t)
    return card


async def _create(me: Who, card) -> dict:
    import main
    card = _tagged(card, me)
    picture = _picture(card)
    n = await _db(lambda st: st.create(me.project_id, main._doc(card), picture))
    return _view(n, True)


# ---- routes -----------------------------------------------------------------------------------------
@router.get("/health", tags=["health"])
async def health() -> dict:
    """Up. Says nothing about the database or jp-auth; no token needed."""
    return {"ok": True, "api": "v1"}


_, p = _rule("GET", "/npcs", "read", "read")


@router.get(p, response_model=List[NpcOut], tags=["npcs"])
async def list_npcs(search: str = "", tags: List[str] = Query(default=[]), archived: bool = False,
                    me: Who = Depends(who)):
    """The project's NPCs, by name. `tags`: all of them; `archived=true`: the archived ones instead."""
    rows = await _db(lambda st: st.npcs(me.project_id, search=search, tags=tags, archived=archived))
    return [_view(n, me.secrets) for n in rows]


_, p = _rule("POST", "/npcs", "write", "create")


@router.post(p, response_model=NpcOut, status_code=201, tags=["npcs"])
async def create_npc(body: NpcNew, me: Who = Depends(who)):
    return await _create(me, _card(body.card))


_, p = _rule("POST", "/npcs/import", "write", "import")


@router.post(p, response_model=NpcOut, status_code=201, tags=["npcs"],
             openapi_extra={"requestBody": {"required": True, "content": {
                 "image/png": {"schema": {"type": "string", "format": "binary"}},
                 "application/json": {"schema": {"type": "object"}}}}})
async def import_npc(request: Request, me: Who = Depends(who)):
    """A V2/V3 character card as the body: a PNG (`image/png`) or its JSON (`application/json`)."""
    from services import card_io
    raw = await request.body()
    kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
    name = {"image/png": "card.png", "application/json": "card.json"}.get(kind)
    if name is None:
        raise Problem("invalid-request", "send the card as image/png or application/json")
    try:
        card = card_io.import_card_bytes(raw, name)
    except card_io.NeedsConversion:
        raise Problem("invalid-request", "not a V2/V3 character card") from None
    except Exception as exc:  # noqa: BLE001 - any parse failure is the caller's file
        raise Problem("invalid-request", f"the card can't be read: {exc}") from None
    return await _create(me, card)


_, p = _rule("POST", "/npcs/from-profile", "write", "create")


@router.post(p, response_model=NpcOut, status_code=201, tags=["npcs"])
async def npc_from_profile(profile: Dict[str, Any], me: Who = Depends(who)):
    """A narrative_engine profile: a V2 card `data` object (or the whole card), as a new NPC."""
    from services import card_io
    data = profile.get("data", profile) if isinstance(profile, dict) else None
    if not isinstance(data, dict) or not data.get("name"):
        raise Problem("invalid-request", "a profile is a card data object with a name")
    try:
        card = card_io.card_from_spec(profile)
    except Exception as exc:  # noqa: BLE001
        raise Problem("invalid-request", f"the profile can't be read: {exc}") from None
    return await _create(me, card)


_, p = _rule("GET", "/npcs/{npc_id}", "read", "read")


@router.get(p, response_model=NpcOut, tags=["npcs"])
async def get_npc(npc_id: str, me: Who = Depends(who)):
    return _view(await _db(lambda st: st.npc(me.project_id, npc_id)), me.secrets)


_, p = _rule("PUT", "/npcs/{npc_id}", "write", "write")


@router.put(p, response_model=NpcOut, tags=["npcs"])
async def save_npc(npc_id: str, body: NpcSave, me: Who = Depends(who)):
    """The whole card, over the stored one, if `revision` is still the stored one; else a 409 `conflict`
    whose `revision` is the current one. The portrait is left as it is. An archived NPC is a 409."""
    import main
    card = _card(body.card)
    card.image = None
    n = await _db(lambda st: st.update(me.project_id, npc_id, main._doc(card), body.revision))
    return _view(n, True)


for _what, _act in (("archive", "write"), ("restore", "write"), ("duplicate", "create")):
    _rule("POST", "/npcs/{npc_id}/" + _what, "write", _act)


@router.post("/projects/{project_id}/npcs/{npc_id}/archive", response_model=NpcOut, tags=["npcs"])
async def archive_npc(npc_id: str, me: Who = Depends(who)):
    """Out of the lists and read-only, until restored. The API has no hard delete (D-8)."""
    return _view(await _db(lambda st: st.archive(me.project_id, npc_id)), True)


@router.post("/projects/{project_id}/npcs/{npc_id}/restore", response_model=NpcOut, tags=["npcs"])
async def restore_npc(npc_id: str, me: Who = Depends(who)):
    return _view(await _db(lambda st: st.restore(me.project_id, npc_id)), True)


@router.post("/projects/{project_id}/npcs/{npc_id}/duplicate", response_model=NpcOut, status_code=201,
             tags=["npcs"])
async def duplicate_npc(npc_id: str, me: Who = Depends(who)):
    import main
    n = await _db(lambda st: st.duplicate(me.project_id, npc_id))
    if not me.tags or all(t in n.tags for t in me.tags):
        return _view(n, True)
    card = _tagged(main.card_of(n), me)
    return _view(await _db(lambda st: st.update(me.project_id, n.id, main._doc(card), n.revision)), True)


_rule("GET", "/npcs/{npc_id}/portrait", "read", "read")
_rule("PUT", "/npcs/{npc_id}/portrait", "write", "write")
_rule("DELETE", "/npcs/{npc_id}/portrait", "write", "write")
_IMAGE = {"content": {t: {"schema": {"type": "string", "format": "binary"}}
                      for t in ("image/png", "image/jpeg", "image/webp")}}


@router.get("/projects/{project_id}/npcs/{npc_id}/portrait", tags=["portraits"], response_class=Response,
            responses={200: _IMAGE})
async def get_portrait(npc_id: str, me: Who = Depends(who)):
    got = await _db(lambda st: (st.npc(me.project_id, npc_id), st.portrait(me.project_id, npc_id))[1])
    if not got:
        raise Problem("not-found", "this NPC has no portrait")
    return Response(got[0], media_type=got[1], headers={"Cache-Control": "private, max-age=60"})


@router.put("/projects/{project_id}/npcs/{npc_id}/portrait", response_model=NpcOut, tags=["portraits"],
            openapi_extra={"requestBody": {"required": True, **_IMAGE}})
async def put_portrait(npc_id: str, request: Request, me: Who = Depends(who)):
    """A PNG, JPEG or WebP as the body, up to 8 MiB; checked, cleaned of metadata, and kept."""
    from services import portraits
    try:
        data, kind = portraits.portrait(await request.body())
    except portraits.PortraitError as exc:
        raise Problem("invalid-request", str(exc)) from None
    return _view(await _db(lambda st: st.set_portrait(me.project_id, npc_id, data, kind)), True)


@router.delete("/projects/{project_id}/npcs/{npc_id}/portrait", response_model=NpcOut, tags=["portraits"])
async def delete_portrait(npc_id: str, me: Who = Depends(who)):
    return _view(await _db(lambda st: st.set_portrait(me.project_id, npc_id, None)), True)


_, p = _rule("GET", "/npcs/{npc_id}/card", "read", "export")


@router.get(p, tags=["npcs"], response_class=Response,
            responses={200: {"content": {"image/png": {"schema": {"type": "string", "format": "binary"}}}}})
async def export_npc(npc_id: str, version: int = Query(2, ge=2, le=3), secrets: int = Query(0, ge=0, le=1),
                     me: Who = Depends(who)):
    """A V2 or V3 PNG character card. `secrets=1` keeps the secrets and hidden lore in, for a role that
    reads them (owner, editor); anyone else asking for it gets a 403."""
    import base64

    import main
    from services import card_io
    if secrets and not me.secrets:
        raise Problem("forbidden", f"a {me.role} doesn't get the secrets")
    n, picture = await _db(lambda st: (st.npc(me.project_id, npc_id), st.portrait(me.project_id, npc_id)))
    c = main.card_of(n) if secrets else card_io.without_secrets(main.card_of(n))
    if picture:
        c.image = base64.b64encode(picture[0]).decode("ascii")
    return Response(card_io.export_card_png(c, version=version), media_type="image/png",
                    headers={"Cache-Control": "no-store"})


# ---- Create with AI's interviews (S-7, D-10) ---------------------------------------------------------
# The page's steps (main.iv_*), for a caller whose role writes: anyone who can change the project sees its
# interviews. A client's manifest must allow `create`. The steps that wait on the model answer as
# `text/event-stream`: {"progress"} lines, then {"done", "interview"} or {"error"}; the step runs on and
# saves itself if the stream is cut, and `GET` shows what it is doing (`working`).
_STATUS_CODE = {400: "invalid-request", 403: "forbidden", 404: "not-found", 409: "conflict", 503: "unavailable"}
_SSE = {200: {"content": {"text/event-stream": {"schema": {"type": "string"}}},
              "description": "Progress lines, then the interview, as server-sent events"}}


@contextlib.asynccontextmanager
async def _steps():
    from fastapi import HTTPException
    try:
        yield
    except HTTPException as exc:
        raise Problem(_STATUS_CODE.get(exc.status_code, "invalid-request"), str(exc.detail)) from None


def _where(me: Who):
    import main
    return main.Where(me.project_id, me.claims.sub)


class InterviewNew(BasisIn):
    kind: str = Field("character", description="What to make; `character` is an NPC")
    title: str = ""


class InterviewSource(BaseModel):
    name: str = Field(..., description="The file's name; its ending says how to read it (.txt .md .json .html .docx .pdf)")
    data_b64: str = Field(..., description="The file's bytes, base64")


class InterviewAnswerIn(BaseModel):
    text: str = ""
    action: str = Field("answer", description="answer, decide (you decide), skip, deeper or generate")


class AspectEdit(BaseModel):
    value: Any = Field(None, description="The value, in the aspect's shape; null reopens it")


for _m, _path in (("GET", "/interviews"), ("POST", "/interviews"), ("GET", "/interviews/{interview_id}"),
                  ("DELETE", "/interviews/{interview_id}"), ("POST", "/interviews/{interview_id}/sources"),
                  ("POST", "/interviews/{interview_id}/next"), ("POST", "/interviews/{interview_id}/answer"),
                  ("PUT", "/interviews/{interview_id}/aspects/{key}"), ("POST", "/interviews/{interview_id}/generate"),
                  ("PUT", "/interviews/{interview_id}/basis"), ("POST", "/interviews/{interview_id}/import")):
    _rule(_m, _path, "write", "create")
IV = "/projects/{project_id}/interviews"


@router.get(IV, tags=["interviews"])
async def list_interviews(me: Who = Depends(who)) -> list:
    """The project's interviews, most recent first."""
    import main
    async with _steps():
        return await main.iv_list(_where(me))


@router.post(IV, status_code=201, tags=["interviews"])
async def start_interview(body: InterviewNew, me: Who = Depends(who)) -> dict:
    """A new interview and its opening line. Add sources next, if any, then ask for the first question."""
    import main
    from models.schema import InterviewStart
    async with _steps():
        return await main.iv_start(_where(me), InterviewStart(**body.model_dump()))


@router.get(IV + "/{interview_id}", tags=["interviews"])
async def get_interview(interview_id: str, me: Who = Depends(who)) -> dict:
    import main
    async with _steps():
        return await main.iv_get(_where(me), interview_id)


@router.delete(IV + "/{interview_id}", status_code=204, tags=["interviews"], response_class=Response)
async def delete_interview(interview_id: str, me: Who = Depends(who)):
    import main
    async with _steps():
        gone = await main.iv_delete(_where(me), interview_id)
    if not gone["ok"]:
        raise Problem("not-found", "no such interview")
    return Response(status_code=204)


@router.put(IV + "/{interview_id}/basis", tags=["interviews"])
async def set_interview_basis(interview_id: str, body: BasisIn, me: Who = Depends(who)) -> dict:
    """What the character is based on. It can change until the character is generated (then a 409); what is
    already settled stays."""
    import main
    async with _steps():
        return await main.iv_basis(_where(me), interview_id, body)


@router.post(IV + "/{interview_id}/sources", tags=["interviews"], responses=_SSE)
async def add_interview_source(interview_id: str, body: InterviewSource, me: Who = Depends(who)):
    """A document: read, noted by aspect, and used to fill what it settles."""
    import main
    from models.schema import InterviewSourceUpload
    async with _steps():
        await main.iv_get(_where(me), interview_id)        # a missing one is a 404, not an event
        return main.iv_add_source(_where(me), interview_id, InterviewSourceUpload(name=body.name, data_b64=body.data_b64))


@router.post(IV + "/{interview_id}/next", tags=["interviews"], responses=_SSE)
async def next_question(interview_id: str, me: Who = Depends(who)):
    """The next question (the first, after any sources)."""
    import main
    async with _steps():
        await main.iv_get(_where(me), interview_id)        # a missing one is a 404, not an event
        return main.iv_next(_where(me), interview_id)


@router.post(IV + "/{interview_id}/answer", tags=["interviews"], responses=_SSE)
async def answer_interview(interview_id: str, body: InterviewAnswerIn, me: Who = Depends(who)):
    import main
    from models.schema import InterviewAnswer
    async with _steps():
        await main.iv_get(_where(me), interview_id)        # a missing one is a 404, not an event
        return main.iv_answer(_where(me), interview_id, InterviewAnswer(text=body.text, action=body.action))


@router.put(IV + "/{interview_id}/aspects/{key}", tags=["interviews"])
async def edit_aspect(interview_id: str, key: str, body: AspectEdit, me: Who = Depends(who)) -> dict:
    """A value set by hand: it becomes the caller's."""
    import main
    from models.schema import InterviewEdit
    async with _steps():
        return await main.iv_edit(_where(me), interview_id, key, InterviewEdit(value=body.value))


@router.post(IV + "/{interview_id}/generate", tags=["interviews"], responses=_SSE)
async def generate_interview(interview_id: str, me: Who = Depends(who)):
    """Stop asking: what is still open is filled by the AI (marked), and the draft becomes a card to review."""
    import main
    async with _steps():
        await main.iv_get(_where(me), interview_id)        # a missing one is a 404, not an event
        return main.iv_generate(_where(me), interview_id)


@router.post(IV + "/{interview_id}/import", tags=["interviews"])
async def import_interview(interview_id: str, me: Who = Depends(who)) -> dict:
    """The generated card as a new NPC in this project; `imported.card_id` is its id. A client's manifest
    tags go on it."""
    import main
    async with _steps():
        out = await main.iv_import(_where(me), interview_id)
    npc_id = (out.get("imported") or {}).get("card_id")
    if npc_id and me.tags:
        n = await _db(lambda st: st.npc(me.project_id, npc_id))
        card = _tagged(main.card_of(n), me)
        await _db(lambda st: st.update(me.project_id, npc_id, main._doc(card), n.revision))
    return out


# ---- an NPC from a one-line brief, as a job (S-8, D-12) ---------------------------------------------
class Brief(BasisIn):
    brief: str = Field(..., min_length=1, max_length=2000, description="Who they are, in a line or a few")
    tags: List[str] = Field(default_factory=list, max_length=32,
                            description="Tags for the NPC: kept with its interview, shown in its first message, "
                                        "and put on the card when it is generated")
    mode: Literal["fast", "detailed"] = Field(
        "fast", description="fast: the AI fills what the brief doesn't say, marked as the AI's, and the NPC joins "
                            "the project (the job's `npc`). detailed: the interview (`interview_id`) waits in "
                            "Create with AI for the GM to answer the rest, and nothing joins until it is imported")


class JobOut(BaseModel):
    id: str
    kind: str = Field("", description="npc-from-brief, portrait, cast-people or cast-person")
    state: str = Field(..., description="queued, running, done, failed, cancelled, or lost (npc_maker restarted; "
                                        "ask again)")
    progress: str = Field("", description="What it is doing now, in a few words")
    created_at: str = ""
    finished_at: str = ""
    error: str = ""
    interview_id: Optional[str] = Field(None, description="The interview it ran, in the project's Create with AI")
    npc: Optional[NpcOut] = Field(None, description="When done, for a job that makes an NPC. A brief job doesn't: "
                                                     "its `interview_id` waits for the GM's answers")
    candidate_ids: List[str] = Field(default_factory=list, description="A portrait job's candidates, when done")
    cast: Optional["CastPeopleOut"] = Field(None, description="A cast-people job's listing, when done")
    note: str = Field("", description="Something the GM should know about how it was done, e.g. drawn with "
                                      "the SDXL preset because FLUX.2 isn't installed")
    ahead: int = Field(0, description="Unfinished jobs, anyone's, that run before this queued one")
    title: str = Field("", description="What the job is, as the page's Tasks panel shows it")
    result: Optional[Dict[str, Any]] = Field(None, description="A style job's result once done: {draft, marks, "
                                                               "passages}, or {error, passages}")


_, p = _rule("POST", "/npcs/from-brief", "write", "create")


@router.post(p, status_code=202, response_model=JobOut, tags=["npcs"])
async def npc_from_brief(body: Brief, me: Who = Depends(who)):
    """Start an NPC from a brief. The brief fills what it says, and nothing is made up while reading it. Then,
    by `mode`: **fast** (the default) lets the AI fill the rest, marked as the AI's in its interview, and adds
    the NPC to the project (the job's `npc`); **detailed** leaves the interview (`interview_id`, `npc` null)
    waiting in Create with AI for the GM's answers, and nothing joins until it is imported
    (`POST …/interviews/{id}/import`). The brief's tags and the client's manifest tags go on the NPC. Poll
    `GET …/jobs/{id}`. One unfinished job per caller (a second is a 409); jobs run one at a time."""
    import main
    from services import jobs
    tags = [t.strip() for t in body.tags if isinstance(t, str) and t.strip()][:32]
    if any(len(t) > 64 for t in tags):
        raise Problem("invalid-request", "tags: each up to 64 characters")
    if body.basis != "original" and not body.work.strip():
        raise Problem("invalid-request", "say which work they come from")
    w = main.Where(me.project_id, me.claims.sub)

    async def run(job):
        async def progress(text):
            job.progress = text
        # The client's manifest tags too, kept with the interview: it may be imported from the page, which
        # doesn't know the client (review of READ_THEN_ASK_PLAN.md).
        return await main.npc_from_brief(w, body.brief.strip(), progress, list(dict.fromkeys([*tags, *me.tags])),
                                         body.mode, body)
    try:
        job = jobs.start(me.project_id, me.claims.sub, "npc-from-brief", run)
    except jobs.Busy as exc:
        raise Problem("conflict", str(exc), job=exc.job_id) from None
    return await _job_view(job, me)


# Polling and cancelling a job are for whoever started it; the manifest was asked when it started
# (N3_PLAN.md D-15).
_, p = _rule("GET", "/jobs/{job_id}", "write", None)


def _my_job(job_id: str, me: Who):
    from services import jobs
    job = jobs.get(job_id)
    if job is None or (job.state != "lost" and (job.project_id != me.project_id or job.owner != me.claims.sub)):
        raise Problem("not-found", "no such job")
    return job


@router.get(p, response_model=JobOut, tags=["npcs"])
async def get_job(job_id: str, me: Who = Depends(who)):
    """A job's state, for the caller who started it, and what it made when it is done: candidates, a
    listing, or an interview (`interview_id`) waiting for the GM. A job from before a restart is `lost`."""
    return await _job_view(_my_job(job_id, me), me)


_, p = _rule("POST", "/jobs/{job_id}/cancel", "write", None)


@router.post(p, response_model=JobOut, tags=["npcs"])
async def cancel_job(job_id: str, me: Who = Depends(who)):
    """Stop a job that hasn't finished: off the queue if it waits; a drawing is interrupted in ComfyUI. It
    ends `cancelled` (poll it). A finished job is answered as it is."""
    from services import jobs
    return await _job_view(await jobs.cancel(_my_job(job_id, me)), me)


async def _job_view(job, me: Who) -> dict:
    from services import jobs
    out = {"id": job.id, "kind": job.kind, "state": job.state, "progress": job.progress,
           "created_at": job.created_at, "finished_at": job.finished_at, "error": job.error,
           "interview_id": (job.result or {}).get("interview_id"), "npc": None,
           "candidate_ids": list((job.result or {}).get("candidate_ids") or []),
           "cast": job.result if job.state == "done" and job.kind == "cast-people" else None,
           "note": str((job.result or {}).get("note") or ""), "ahead": jobs.ahead(job), "title": job.title or "",
           "result": job.result if job.state == "done" and job.kind == "style" else None}
    if job.state == "done" and (job.result or {}).get("npc_id"):
        try:
            out["npc"] = _view(await _db(lambda st: st.npc(me.project_id, job.result["npc_id"])), me.secrets)
        except Problem:
            out["npc"] = None                 # archived or gone since; the job still finished
    return out


# ---- cast export and import (N3 S-6, D-9) -----------------------------------------------------------
class ImportStarted(BaseModel):
    import_id: str
    part_max: int = Field(..., description="The most bytes one part may have")


class ImportPart(BaseModel):
    received: int = Field(..., description="Bytes so far: the next part's `offset`")


class Renamed(BaseModel):
    from_: str = Field(..., alias="from")
    to: str


class Added(BaseModel):
    id: str
    name: str


class ImportDone(BaseModel):
    added: List[Added]
    renamed: List[Renamed] = Field(..., description="Names already in the project, given \" (2)\" and on")


@contextlib.contextmanager
def _cast_file_errors():
    from services import cast_io
    with _store_errors():
        try:
            with _steps_sync():
                yield
        except cast_io.CastFileError as exc:
            raise Problem("invalid-request", str(exc)) from None


@contextlib.contextmanager
def _steps_sync():
    from fastapi import HTTPException
    try:
        yield
    except HTTPException as exc:
        raise Problem(_STATUS_CODE.get(exc.status_code, "invalid-request"), str(exc.detail)) from None


_, p = _rule("GET", "/export", "read", "export")


@router.get(p, tags=["npcs"], response_class=Response,
            responses={200: {"content": {"application/zip": {}}, "description": "An npc_maker_cast v1 zip"}})
async def export_cast(ids: Optional[str] = Query(None, description="Comma-separated NPC ids; every one not "
                                                                  "archived if left out"),
                      secrets: bool = Query(False, description="Keep secrets and hidden lore (owner and editor)"),
                      me: Who = Depends(who)):
    """The NPCs as a cast file: `manifest.json` and one V3 PNG card each, on its portrait. Without secrets
    unless asked, and only a role that reads secrets may ask."""
    import main
    from starlette.background import BackgroundTask
    from starlette.responses import FileResponse
    if secrets and not me.secrets:
        raise Problem("forbidden", "your role can't export secrets")
    wanted = [i.strip() for i in (ids or "").split(",") if i.strip()] or None
    with _store_errors():
        path = await main.export_cast(me.project_id, wanted, secrets)
    return FileResponse(path, media_type="application/zip", filename="cast.zip",
                        background=BackgroundTask(lambda: path.unlink(missing_ok=True)))


_, p = _rule("POST", "/imports", "write", "import")


@router.post(p, status_code=201, response_model=ImportStarted, tags=["npcs"])
async def start_import(me: Who = Depends(who)):
    """Start uploading a cast file: send it in parts with `PUT …/imports/{id}?offset=`, then `…/finish`.
    An upload left a day is cleared."""
    import main
    return {"import_id": await asyncio.to_thread(main.import_begin, me.project_id, me.claims.sub),
            "part_max": main.IMPORT_PART_MAX}


_, p = _rule("PUT", "/imports/{import_id}", "write", "import")


@router.put(p, response_model=ImportPart, tags=["npcs"],
            openapi_extra={"requestBody": {"required": True, "content": {"application/octet-stream": {
                "schema": {"type": "string", "format": "binary"}}}}})
async def put_import_part(import_id: str, request: Request,
                          offset: int = Query(..., ge=0, description="Bytes sent so far; a part out of order "
                                                                     "is a 409 with the size received"),
                          me: Who = Depends(who)):
    """One part of the file, at most 8 MiB, in order."""
    import main
    from services import cast_store
    data = await request.body()
    with _store_errors():
        try:
            size = await asyncio.to_thread(main.import_part, me.project_id, me.claims.sub, import_id, offset, data)
        except cast_store.Stale as exc:
            raise Problem("conflict", f"a part out of order: {exc.current} bytes received so far",
                          received=exc.current) from None
    return {"received": size}


_, p = _rule("POST", "/imports/{import_id}/finish", "write", "import")


@router.post(p, response_model=ImportDone, tags=["npcs"])
async def finish_import(import_id: str, me: Who = Depends(who)):
    """Read the uploaded cast and add its NPCs as new ones; nothing in the project is changed. A file that
    isn't a cast, or any card or picture it refuses, adds nothing. The upload is gone after, either way."""
    import main
    with _cast_file_errors():
        out = await main.import_finish(me.project_id, me.claims.sub, import_id)
    if me.tags:                                    # a manifest's tags go on what it imports, as on what it creates
        for a in out["added"]:
            n = await _db(lambda st, a=a: st.npc(me.project_id, a["id"]))
            card = _tagged(main.card_of(n), me)
            await _db(lambda st, n=n, card=card: st.update(me.project_id, n.id, main._doc(card), n.revision))
    return out


# ---- a whole cast from one document (N3 S-5, D-8) --------------------------------------------------
class CastPerson(BaseModel):
    name: str
    line: str = Field("", description="Who they are, in a line, as the document has it")
    sure: bool = Field(True, description="False when the model is guessing that this is a person")


class CastPeopleOut(BaseModel):
    source_id: str = Field(..., description="The document, kept an hour for you; send it to …/cast-from-document")
    name: str
    people: List[CastPerson] = Field(..., description="At most 30; empty if the document names no one")


JobOut.model_rebuild()


class CastPick(BaseModel):
    source_id: str
    names: List[str] = Field(..., min_length=1, max_length=30, description="Who to make, 1–60 characters each")
    mode: Literal["fast", "detailed"] = Field(
        "fast", description="fast: the AI fills what the document doesn't say, marked as the AI's; detailed: "
                            "each interview waits for the GM's answers")


class CastJobs(BaseModel):
    jobs: List[JobOut] = Field(..., description="One per person; each ends with a generated interview to "
                                                "review and import in Create with AI")


@contextlib.contextmanager
def _creator_errors():
    from services import creator
    try:
        yield
    except creator.CreatorError as exc:
        text = str(exc)
        raise Problem("unavailable" if "can't be reached" in text else "invalid-request", text) from None


_, p = _rule("POST", "/cast-from-document/people", "write", "create")


@router.post(p, status_code=202, response_model=JobOut, tags=["npcs"])
async def cast_people(body: InterviewSource, me: Who = Depends(who)):
    """Read a document (.txt .md .json .html .docx .pdf) and list the people it describes, the same person
    once, as a job: a file that can't be read is refused here; poll `GET …/jobs/{id}`, whose `cast` holds the
    people and the `source_id` when done. Nothing is made yet: pick who to make with
    `POST …/cast-from-document`."""
    import main
    with _creator_errors():
        job = await main.start_cast_listing(me.project_id, me.claims.sub, body.name, body.data_b64)
    return await _job_view(job, me)


_, p = _rule("POST", "/cast-from-document", "write", "create")


@router.post(p, status_code=202, response_model=CastJobs, tags=["npcs"])
async def cast_from_document(body: CastPick, me: Who = Depends(who)):
    """Start one job per picked person: each reads the document for that person. By `mode`, **fast** (the
    default) lets the AI fill the rest, marked as the AI's, and ends with a generated interview; **detailed**
    ends with an interview waiting for the GM's answers. Either way the GM reviews and imports it (nothing
    joins the cast until then). The jobs run one at a
    time; poll each at `GET …/jobs/{id}`."""
    import main
    with _creator_errors():
        made = main.start_cast_jobs(main.Where(me.project_id, me.claims.sub), body.source_id, body.names, body.mode)
    return {"jobs": [await _job_view(j, me) for j in made]}


# ---- the chat test console (S-9, D-14) ---------------------------------------------------------------
class Persona(BaseModel):
    name: str = Field(..., description="Who is talking to the NPC")
    line: str = Field("", description="One line about them")


class Turn(BaseModel):
    role: str = Field(..., description="user (the persona) or npc")
    text: str


class TestChat(BaseModel):
    persona: Persona
    turns: List[Turn] = Field(..., description="The conversation so far; the last is the persona's, to answer")


_, p = _rule("POST", "/npcs/{npc_id}/test-chat", "test", "test")


@router.post(p, tags=["npcs"], responses={200: {
        "content": {"text/event-stream": {"schema": {"type": "string"}}},
        "description": '{"dropped": n} (old turns left out to fit), {"text"} pieces, then {"done"} or {"error"}'}})
async def test_chat(npc_id: str, body: TestChat, me: Who = Depends(who)):
    """The NPC's next line, to see how they play. Keeps nothing: send the whole conversation each time.
    Owner, editor and tester; a tester's NPC has no secrets in its prompt."""
    import json

    import main
    from fastapi.responses import StreamingResponse
    async with _steps():
        events = await main.console_events(me.project_id, npc_id, me.secrets, body.persona.model_dump(),
                                           [t.model_dump() for t in body.turns])

    async def sse():
        async for ev in events:
            yield f"data: {json.dumps(ev)}\n\n"
    return StreamingResponse(sse(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


# ---- portrait templates (N3 S-1, D-3) ---------------------------------------------------------------
class TemplateOut(BaseModel):
    id: str
    revision: int
    is_default: bool
    built_in: bool = Field(..., description="A preset (kept from N3, where the one preset was the built-in)")
    preset: bool = Field(False, description="From the app-wide preset library: a project may make it its "
                                           "default or copy it; only an admin changes it")
    template: Dict[str, Any] = Field(..., description="`openapi/portrait_template.v1.schema.json`")
    hub: Optional[Dict[str, Any]] = Field(None, description="The content hub item it was added from, and the one it is "
                                                            "`published` as")


class Templates(BaseModel):
    default: str = Field(..., description="The id portraits use when none is named")
    templates: List[TemplateOut]


class TemplateEdit(BaseModel):
    revision: int = Field(..., description="The revision this edit was made from; a later one is a 409")
    template: Dict[str, Any]


class DefaultTemplate(BaseModel):
    id: str


_TEMPLATE_BODY = {"requestBody": {"required": True, "content": {"application/json": {"schema": {
    "$ref": "portrait_template.v1.schema.json"}}}}}


@contextlib.contextmanager
def _template_errors():
    from services import portrait_templates as pt
    with _store_errors():
        try:
            yield
        except pt.TemplateError as exc:
            raise Problem("invalid-request", str(exc), field=exc.field) from None


@contextlib.contextmanager
def _hub_errors():
    from bifrost.hub import HubError
    with _template_errors():
        try:
            yield
        except HubError as exc:
            code = {"not-found": "not-found", "already-there": "conflict", "unavailable": "unavailable"}.get(
                exc.code, "invalid-request")
            raise Problem(code, exc.detail, reason=exc.code) from None


# ---- the portrait preset library (PRESETS_PLAN.md S-4, D-1, D-7): app-wide, admins change it --------------
PRESET_ROUTES: Dict[tuple, str] = {}           # (method, path) -> "read" or "admin", for the walk test


async def signed_in(request: Request, given: Optional[HTTPAuthorizationCredentials] = Security(_bearer)):
    """Any valid jp-auth access token, for any project or none."""
    from pantheon_web import auth
    return await bf.caller(auth.client().jwks)(request, given)


async def an_admin(request: Request, given: Optional[HTTPAuthorizationCredentials] = Security(_bearer)):
    """A valid token whose account is a jp-auth admin. Tokens don't say so; jp-auth does (`me`)."""
    from pantheon_web import auth
    from services import jp_auth
    claims = await signed_in(request, given)
    if given is None:
        raise Problem("unauthenticated", "sign in first")
    try:
        account = await auth.client().me(given.credentials)
    except jp_auth.AuthRefused:
        raise Problem("unauthenticated", "the sign-in service refused this token; sign in again") from None
    except Exception:  # noqa: BLE001 - jp-auth down: not shown as an admin
        raise Problem("unavailable", "the sign-in service can't say who you are right now") from None
    if not account.is_admin:
        raise Problem("forbidden", "only an admin publishes to this hub" if request.url.path.startswith("/api/v1/hub/")
                      else "only an admin changes portrait presets")
    return claims


def _preset_route(method: str, path: str, need: str) -> str:
    PRESET_ROUTES[(method, "/api/v1/portrait-presets" + path)] = need
    return "/portrait-presets" + path


@router.get(_preset_route("GET", "", "read"), tags=["portraits"], response_model=List[TemplateOut])
async def list_portrait_presets(_claims=Depends(signed_in)) -> list:
    """The preset library, the shipped ones first (FLUX.2, then its SDXL version). Any signed-in caller."""
    import main
    with _template_errors():
        return await main.portrait_presets()


@router.post(_preset_route("POST", "", "admin"), tags=["portraits"], status_code=201, response_model=TemplateOut,
             openapi_extra=_TEMPLATE_BODY)
async def create_portrait_preset(request: Request, _claims=Depends(an_admin)) -> dict:
    """A new preset every project sees (at most 20). Admins only."""
    import main
    doc = await _json_body(request)
    with _template_errors():
        return await main.save_portrait_preset(None, doc, None)


@router.get(_preset_route("GET", "/{preset_id}", "read"), tags=["portraits"], response_model=TemplateOut)
async def get_portrait_preset(preset_id: str, _claims=Depends(signed_in)) -> dict:
    import main
    with _template_errors():
        return main._template_view(await main._db_raw(lambda: main._store().preset(preset_id)), True)


@router.put(_preset_route("PUT", "/{preset_id}", "admin"), tags=["portraits"], response_model=TemplateOut)
async def put_portrait_preset(preset_id: str, body: TemplateEdit, _claims=Depends(an_admin)) -> dict:
    """Replace a preset at `revision` (else a 409 with the current one). Every project using it draws with the
    new one from then on; portraits already made keep what they used. Admins only."""
    import main
    with _template_errors():
        return await main.save_portrait_preset(preset_id, body.template, body.revision)


@router.delete(_preset_route("DELETE", "/{preset_id}", "admin"), tags=["portraits"], status_code=204)
async def delete_portrait_preset(preset_id: str, _claims=Depends(an_admin)) -> Response:
    """Delete a preset. Projects that had it as their default draw with the FLUX.2 preset again. Admins only."""
    import main
    with _template_errors():
        await main.delete_portrait_preset(preset_id)
    return Response(status_code=204)


class PortraitProfiles(BaseModel):
    profiles: Dict[str, Any] = Field(..., description="Each model family's shipped settings, by family")
    samplers: List[str]
    schedulers: List[str]
    built_in_id: str


@router.get("/portrait-profiles", tags=["portraits"], response_model=PortraitProfiles)
async def portrait_profiles(_claims=Depends(signed_in)) -> dict:
    """What a style editor offers (PORTRAIT_API_PLAN.md S-1): each model family's shipped settings, which
    choosing the family fills in, the samplers and schedulers, and the built-in style's id. Any signed-in caller."""
    from services import portrait_templates as pt
    return {"profiles": pt.PROFILES, "samplers": list(pt.SAMPLERS), "schedulers": list(pt.SCHEDULERS),
            "built_in_id": pt.BUILT_IN_ID}


_, p = _rule("GET", "/portrait-templates", "read", "read")


@router.get(p, tags=["portraits"], response_model=Templates)
async def list_portrait_templates(me: Who = Depends(who)) -> dict:
    """The project's portrait templates, the built-in first, and which is the default."""
    import main
    with _template_errors():
        return await main.portrait_templates(me.project_id)


_, p = _rule("POST", "/portrait-templates", "write", "write")


@router.post(p, tags=["portraits"], status_code=201, response_model=TemplateOut, openapi_extra=_TEMPLATE_BODY)
async def create_portrait_template(request: Request, me: Who = Depends(who)) -> dict:
    """A new template (at most 20 a project). Copy a preset's `template` to start from it."""
    import main
    doc = await _json_body(request)
    with _template_errors():
        return await main.save_portrait_template(me.project_id, None, doc, None)


_, p = _rule("GET", "/portrait-templates/{template_id}", "read", "read")


@router.get(p, tags=["portraits"], response_model=TemplateOut)
async def get_portrait_template(template_id: str, me: Who = Depends(who)) -> dict:
    import main
    with _template_errors():
        return await main.portrait_template(me.project_id, template_id)


_, p = _rule("PUT", "/portrait-templates/{template_id}", "write", "write")


@router.put(p, tags=["portraits"], response_model=TemplateOut)
async def put_portrait_template(template_id: str, body: TemplateEdit, me: Who = Depends(who)) -> dict:
    """Replace a template, if `revision` is still the stored one (else a 409 with the current one). Portraits
    already made keep the revision they used."""
    import main
    with _template_errors():
        return await main.save_portrait_template(me.project_id, template_id, body.template, body.revision)


_, p = _rule("DELETE", "/portrait-templates/{template_id}", "write", "write")


@router.delete(p, tags=["portraits"], status_code=204)
async def delete_portrait_template(template_id: str, me: Who = Depends(who)) -> Response:
    """Delete a template. If it was the default, the project's chosen preset is the default again, else the
    FLUX.2 preset."""
    import main
    with _template_errors():
        await main.delete_portrait_template(me.project_id, template_id)
    return Response(status_code=204)


_, p = _rule("PUT", "/portrait-templates-default", "write", "write")


@router.put(p, tags=["portraits"], response_model=Templates)
async def set_default_portrait_template(body: DefaultTemplate, me: Who = Depends(who)) -> dict:
    """Which template the project's portraits use when none is named (the built-in's id to go back to it)."""
    import main
    with _template_errors():
        return await main.set_default_portrait_template(me.project_id, body.id)


class Imported(BaseModel):
    id: str
    name: str


class StylesImported(BaseModel):
    imported: List[Imported]
    notes: List[str] = Field(default_factory=list, description="What was changed on the way in, e.g. a fallback "
                                                                "preset this install lacks")


IMPORT_STYLES_MAX = 1024 * 1024               # the page's cap on a style file (appcode/ui/portraits.py)
_, p = _rule("POST", "/portrait-templates/import", "write", "write")


@router.post(p, tags=["portraits"], response_model=StylesImported,
             openapi_extra={"requestBody": {"required": True, "content": {"application/json": {
                 "schema": {"type": "object", "description": "A file the page's Export saved: one style, or "
                            "{schema: npc_maker.portrait_styles, version: 1, styles: [...]}"}}}}})
async def import_portrait_templates(request: Request, me: Who = Depends(who)) -> dict:
    """Styles from an exported file, each made a new style of the project; nothing is overwritten. All or none:
    a file with a bad style, or more than there's room for, imports nothing. At most 1 MiB."""
    import main
    from services import portrait_templates as pt
    data = await _capped_body(request, IMPORT_STYLES_MAX,
                              "that file is over 1 MB: it isn't an exported portrait style")
    with _template_errors():
        try:
            return await main.import_portrait_templates(me.project_id, data.decode("utf-8", "replace"))
        except pt.TemplateError:
            raise                                   # _template_errors names its field
        except ValueError as exc:
            raise Problem("invalid-request", str(exc)) from None


# ---- content hubs (jp-parent spec-content-hub.md S-6) --------------------------------------------------
HUB_ROUTES: Dict[tuple, str] = {("GET", "/api/v1/hub/items"): "read", ("POST", "/api/v1/hub/items"): "admin"}
_ITEM_FILE = {"application/zip": {"schema": {"type": "string", "format": "binary"}}}


class HubItems(BaseModel):
    items: List[Dict[str, Any]] = Field(..., description="Each item's manifest, with its `source`")
    problems: List[Dict[str, str]] = Field(..., description="`source`, `detail`: hubs or files that can't be read now")


class HubPick(BaseModel):
    id: str
    version: Optional[int] = Field(None, description="The newest, if left out")
    source: Optional[str] = Field(None, description="The first hub that has it, if left out")
    name_taken: Literal["keep", "beside", "replace"] = Field(
        "keep", description="When it is here already, by hub id or (a character) by name: keep what is here, add it "
                            "beside, or replace it (a character, whose id stays)")


class HubAdd(BaseModel):
    styles: List[HubPick] = []
    characters: List[HubPick] = []
    dry_run: bool = Field(False, description="Say what would be added, and save nothing")


class HubAdded(BaseModel):
    dry_run: bool
    styles: List[Dict[str, Any]] = Field(..., description="The item, `how` (added, kept), `here`, `template_id`, `added_as`")
    characters: List[Dict[str, Any]] = Field(..., description="The item, `how` (added, kept, replaced), `here`, `npc_id`, "
                                                              "`added_as`")
    notes: List[str] = Field(..., description="What to tell the person, e.g. what a style will be drawn with")


class HubAbout(BaseModel):
    """What its author says about an item."""
    by: str = Field(..., description="A name they chose, never taken from an account")
    basis: Literal["original", "fan work", "licensed"]
    rating: Literal["everyone", "teen", "mature"]
    licence: str = Field("", description="In words, if they name one")
    about: str = ""
    notes: str = Field("", description="What changed in this version")


@router.get("/hub/items", tags=["hub"], response_model=HubItems)
async def list_hub_items(kind: str = Query("style,character", description="Comma-separated kinds"),
                         _claims=Depends(signed_in)) -> dict:
    """What the content hubs this server reads hold, the newest version of each item. Any signed-in caller."""
    from services import hub
    kinds = [k for k in (x.strip() for x in kind.split(",")) if k]
    with _hub_errors():
        return await asyncio.to_thread(lambda: hub.listing(hub.hub(), kinds))


@router.post("/hub/items", tags=["hub"], status_code=201,
             openapi_extra={"requestBody": {"required": True, "content": _ITEM_FILE}})
async def publish_hub_item(request: Request, _claims=Depends(an_admin)) -> dict:
    """Put an item's file in this machine's hub: a style's from here, or a setting's, era's or character's from
    narrative_engine. A version that is there already is a 409, never replaced. Admins only."""
    from bifrost.hub.item import MAX_ITEM

    from services import hub
    data = await _capped_body(request, MAX_ITEM, "that file is too large for a hub item")
    with _hub_errors():
        return await asyncio.to_thread(lambda: hub.publish(hub.hub(), data))


_, p = _rule("POST", "/hub/add", "write", "import")


@router.post(p, tags=["hub"], response_model=HubAdded)
async def add_from_hub(body: HubAdd, me: Who = Depends(who)) -> dict:
    """Portrait styles and characters from a hub, made the project's own: all of what was picked, or nothing. A style
    never becomes the default. Settings and eras are narrative_engine's to add."""
    import main
    with _hub_errors():
        return await main.hub_add(me.project_id, [x.model_dump() for x in body.styles],
                                  [x.model_dump() for x in body.characters], body.dry_run, me.tags)


_, p = _rule("POST", "/portrait-templates/{template_id}/hub-item", "write", "write")


@router.post(p, tags=["hub"], response_class=Response, responses={200: {
    "content": _ITEM_FILE, "description": "a `jp_hub_item` file; with `preview`, JSON"}})
async def portrait_template_hub_item(template_id: str, body: HubAbout, preview: bool = False,
                                     me: Who = Depends(who)):
    """One of the project's own styles as a content hub item: its next version. It goes nowhere from here. `preview`:
    every text that would go out, and nothing is saved."""
    import main
    from services import hub
    if main._is_preset_id(template_id):
        raise Problem("invalid-request", "a preset comes with npc_maker: copy it to make your own first")
    with _hub_errors():
        if preview:
            return JSONResponse(await main._db_raw(
                lambda: hub.preview(main._store(), me.project_id, template_id, body.model_dump())))
        data, m = await main._db_raw(
            lambda: hub.make_style(main._store(), me.project_id, template_id, body.model_dump()))
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{m.id}-{m.version}.zip"'})


class PromptAsk(BaseModel):
    template_id: Optional[str] = Field(None, description="A template's id; the project's default if left out")
    card: Optional[Dict[str, str]] = Field(None, description="An unsaved edit's name, pronouns, creator_notes, "
                                                             "appearance and personality, over the saved NPC's")
    look: Optional[Dict[str, str]] = Field(None, description="An unsaved edit's look fields (age, hair, eyes, "
                                                             "build, face, clothing, setting)")


class PromptOut(BaseModel):
    positive: str
    negative: str = Field(..., description="Empty for Z-Image and FLUX.2, which don't read one")
    width: int
    height: int
    template_id: str
    template_revision: int
    family: str


_, p = _rule("POST", "/npcs/{npc_id}/portrait-prompt", "write", "write")


@router.post(p, tags=["portraits"], response_model=PromptOut)
async def portrait_prompt(npc_id: str, body: Optional[PromptAsk] = None, me: Who = Depends(who)) -> dict:
    """The prompt a portrait of this NPC would be drawn from: name, pronouns, tagline, the look fields,
    appearance and the first sentence of personality, in the template's style. Never the description, lore
    or secrets. The same NPC and template always give the same text."""
    import main
    from services.card_text import clean_look, with_settings
    with _template_errors():
        n = await _db(lambda st: st.npc(me.project_id, npc_id))
        card = main.card_of(n)
        if body and (body.card is not None or body.look is not None):    # an unsaved edit (S-3), as the page's
            fields = {k: str((body.card or {}).get(k, getattr(card, k, "")) or "")
                      for k in ("name", "pronouns", "creator_notes", "appearance", "personality")}
            ext = with_settings(card.extensions, look=clean_look(body.look)) if body.look is not None \
                else card.extensions
            card = card.model_copy(update={**fields, "extensions": ext})
        return await main.portrait_prompt(me.project_id, card, (body.template_id if body else None))


class PortraitAsk(BaseModel):
    template_id: Optional[str] = Field(None, description="A template's id; the project's default if left out")
    prompt: Optional[str] = Field(None, max_length=4000,
                                  description="The GM's edit of the compiled prompt; kept on the candidates, "
                                              "never on the card")
    count: int = Field(2, ge=1, le=4, description="How many pictures to draw, 1–4")
    seed: Optional[int] = Field(None, ge=0, lt=2 ** 32, description="Random if left out")
    request_id: Optional[str] = Field(None, max_length=100,
                                      description="Your id for this request: sending it again within the hour "
                                                  "answers the same job instead of a second one")


class CandidateOut(BaseModel):
    id: str
    npc_id: str
    prompt: str
    negative: str
    seed: int
    batch_index: int
    checkpoint: str
    family: str
    template_id: str
    template_revision: int
    created_by: str
    created_at: str
    approved_at: Optional[str] = None


_, p = _rule("POST", "/npcs/{npc_id}/portrait-jobs", "write", "write")


@router.post(p, status_code=202, response_model=JobOut, tags=["portraits"])
async def start_portrait_job(npc_id: str, body: Optional[PortraitAsk] = None, me: Who = Depends(who)):
    """Draw 1–4 portrait candidates for this NPC with ComfyUI. Poll `GET …/jobs/{id}`; when done, its
    `candidate_ids` are waiting for `…/approve`. The NPC's portrait changes only when one is approved. Queued
    behind whatever runs, as the page's (`ahead`); jobs, and the GPU, are taken one at a time. Too many
    unfinished (20) is a 409."""
    import main
    from services import jobs
    body = body or PortraitAsk()
    n = await _db(lambda st: st.npc(me.project_id, npc_id))                  # 404 now, not in the job
    with _template_errors():
        await main.template_for(me.project_id, body.template_id)
    with _store_errors():
        await main.prune_candidates()

    async def run(job):
        return await main.draw_portraits(job, me.project_id, npc_id, me.claims.sub, body.template_id, body.prompt,
                                         body.count, body.seed)
    # Queued behind whatever runs, as the page's (PORTRAIT_API_PLAN.md D-2)
    return await _job_view(_queued(lambda: jobs.start(
        me.project_id, me.claims.sub, "portrait", run, request_id=body.request_id or "", limit_s=jobs.LIMIT_S,
        queue=True, title=f"Portraits of {main.card_of(n).name} ({body.count})", link=f"#/create/{npc_id}")), me)


def _queued(start):
    """A job started on the page's queue, or a 409 when the caller has too many unfinished."""
    from services import jobs
    try:
        return start()
    except jobs.QueueFull as exc:
        raise Problem("conflict", str(exc)[:1].upper() + str(exc)[1:]) from None


STYLE_ASK_MAX = 12 * 1024 * 1024              # a style job's request, documents and all (D-3)


class StyleSource(BaseModel):
    name: str = Field("", max_length=200)
    data_b64: Optional[str] = Field(None, description="A document's bytes: Word, PDF, text, Markdown, HTML or JSON")
    text: Optional[str] = Field(None, description="Pasted text, in place of a document")


class StyleAsk(BaseModel):
    description: str = Field(..., max_length=1000, description="The look you want, in your words")
    look_for: str = Field("", max_length=200, description="Words the documents use for it, e.g. Trumps")
    name: str = Field("", max_length=60)
    sources: List[StyleSource] = Field(default_factory=list, description="Up to 3 documents to read")
    passages: Optional[List[Dict[str, Any]]] = Field(None, description="A retry: the `passages` the first job "
                                                                       "read, so they aren't read again")
    request_id: Optional[str] = Field(None, max_length=100)


_, p = _rule("POST", "/style-jobs", "write", "write")


@router.post(p, status_code=202, response_model=JobOut, tags=["portraits"],
             openapi_extra={"requestBody": {"required": True, "content": {"application/json": {
                 "schema": _inline_schema(StyleAsk)}}}})
async def start_style_job(request: Request, me: Who = Depends(who)):
    """Write a portrait style with AI from a description and up to 3 documents (STYLE_MAKER_PLAN.md S-2). Poll
    `GET …/jobs/{id}`; when done, its `result` is `{draft, marks, passages}`: an unsaved style to review and save,
    or `{error, passages}`. At most 12 MiB with the documents. Queued as the page's."""
    import json
    import main
    from services import jobs, style_maker as sm
    from pydantic import ValidationError
    data = await _capped_body(request, STYLE_ASK_MAX,
                              "the documents are over 12 MB together; send fewer or smaller ones")
    try:
        body = StyleAsk.model_validate(json.loads(data or b"{}"))
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        raise Problem("invalid-request", f"{where}: {first['msg']}" if where else first["msg"],
                      **({"field": where} if where else {})) from None
    except (ValueError, TypeError):
        raise Problem("invalid-request", "(document): not JSON") from None
    if not " ".join(body.description.split()):
        raise Problem("invalid-request", "Describe the look you want first.")
    if len(body.sources) > sm.SOURCES_MAX:
        raise Problem("invalid-request", f"Up to {sm.SOURCES_MAX} documents at a time.")
    sources = [{k: v for k, v in s.model_dump().items() if v is not None} for s in body.sources]

    async def run(job):
        return await main.make_style(job, me.project_id, body.description, body.look_for, body.name, sources,
                                     body.passages)
    title = "Style: " + (" ".join(body.name.split()) or " ".join(body.description.split())[:60])

    def start():
        job = jobs.start(me.project_id, me.claims.sub, "style", run, request_id=body.request_id or "",
                         limit_s=jobs.LIMIT_S, queue=True, title=title)
        job.link = job.link or f"#/portrait-style/job:{job.id}"
        return job
    return await _job_view(_queued(start), me)


class SampleAsk(BaseModel):
    template: Dict[str, Any] = Field(..., description="An unsaved style (`portrait_template.v1.schema.json`)")
    request_id: Optional[str] = Field(None, max_length=100)


_, p = _rule("POST", "/npcs/{npc_id}/portrait-sample", "write", "write")


@router.post(p, status_code=202, response_model=JobOut, tags=["portraits"])
async def start_portrait_sample(npc_id: str, body: SampleAsk, me: Who = Depends(who)):
    """Try it (STYLE_MAKER_PLAN.md S-3): one picture of this NPC drawn with an unsaved style, kept as its candidate
    marked as drawn with a draft (`template_id` "draft"). Nothing is saved. Poll `GET …/jobs/{id}`."""
    import main
    from services import jobs, portrait_templates
    with _template_errors():
        draft = portrait_templates.check(body.template)
    n = await _db(lambda st: st.npc(me.project_id, npc_id))
    with _store_errors():
        await main.prune_candidates()

    async def run(job):
        return await main.draw_portraits(job, me.project_id, npc_id, me.claims.sub, count=1, draft=draft)
    return await _job_view(_queued(lambda: jobs.start(
        me.project_id, me.claims.sub, "portrait", run, request_id=body.request_id or "", limit_s=jobs.LIMIT_S,
        queue=True, title=f"Try it: {draft.get('name') or 'a style'} on {main.card_of(n).name}",
        link=f"#/create/{npc_id}")), me)


_, p = _rule("GET", "/npcs/{npc_id}/portrait-candidates", "write", "write")


@router.get(p, response_model=List[CandidateOut], tags=["portraits"])
async def list_portrait_candidates(npc_id: str, me: Who = Depends(who)):
    """This NPC's candidates, newest first, with what made each. Unapproved ones go after 30 days."""
    import main
    with _store_errors():
        return await main.portrait_candidates(me.project_id, npc_id)


_, p = _rule("GET", "/portrait-candidates/{candidate_id}", "write", "write")


@router.get(p, tags=["portraits"], response_class=Response,
            responses={200: {"content": {"image/png": {}, "image/jpeg": {}, "image/webp": {}}}})
async def get_portrait_candidate(candidate_id: str, me: Who = Depends(who)) -> Response:
    """The candidate's picture."""
    data, kind = await _db(lambda st: st.candidate_image(me.project_id, candidate_id))
    return Response(content=data, media_type=kind, headers={"Cache-Control": "private, max-age=86400"})


_, p = _rule("POST", "/portrait-candidates/{candidate_id}/approve", "write", "write")


@router.post(p, response_model=NpcOut, tags=["portraits"])
async def approve_portrait_candidate(candidate_id: str, me: Who = Depends(who)):
    """Make this candidate its NPC's portrait, replacing the one it had. The NPC as it is after."""
    import main
    with _store_errors():
        return _view(await main.approve_candidate(me.project_id, candidate_id), me.secrets)


_, p = _rule("DELETE", "/portrait-candidates/{candidate_id}", "write", "write")


@router.delete(p, status_code=204, tags=["portraits"])
async def delete_portrait_candidate(candidate_id: str, me: Who = Depends(who)) -> Response:
    """Throw a candidate away. An approved one stays the NPC's portrait."""
    await _db(lambda st: st.delete_candidate(me.project_id, candidate_id))
    return Response(status_code=204)


async def _json_body(request: Request):
    import json
    try:
        return json.loads(await request.body() or b"null")
    except json.JSONDecodeError:
        raise Problem("invalid-request", "(document): not JSON") from None


# ---- manifests (S-6, D-7) ---------------------------------------------------------------------------
_, p = _rule("GET", "/manifests/{client}", "read", None)


@router.get(p, tags=["manifests"])
async def get_manifest(client: str, me: Who = Depends(who)) -> dict:
    """What `client` may do in this project. None kept: 404, and the role alone decides for it."""
    name = _client(client)
    doc = await _db(lambda st: st.manifest(me.project_id, name))
    if doc is None:
        raise Problem("not-found", f"no manifest for {name}")
    return doc


_, p = _rule("PUT", "/manifests/{client}", "manage", None)


@router.put(p, tags=["manifests"],
            openapi_extra={"requestBody": {"required": True, "content": {"application/json": {"schema": {
                "$ref": "manifest.v1.schema.json"}}}}})
async def put_manifest(client: str, request: Request, me: Who = Depends(who)) -> dict:
    """Set `client`'s manifest for this project (owner only): `openapi/manifest.v1.schema.json`."""
    import json

    from services import manifests
    name = _client(client)
    try:
        doc = manifests.check(json.loads(await request.body() or b"null"))
    except json.JSONDecodeError:
        raise Problem("invalid-request", "(document): not JSON") from None
    except manifests.ManifestError as exc:
        raise Problem("invalid-request", str(exc), field=exc.field) from None
    await _db(lambda st: st.set_manifest(me.project_id, name, doc))
    return doc


def _client(value: str) -> str:
    from services import manifests
    try:
        name = manifests.client_name(value)
    except manifests.ManifestError:
        name = None
    if name is None or name != value:
        raise Problem("invalid-request", "client: lowercase letters, digits, '.', '_' or '-', up to 64")
    return name


def openapi_document() -> dict:
    """This router's OpenAPI document, as committed in openapi/v1.json."""
    app = FastAPI(title="npc_maker", version="1", description=(__doc__ or "").split("\n\n")[0],
                  openapi_url="/api/v1/openapi.json")
    app.include_router(router)
    return app.openapi()


if __name__ == "__main__":
    import json
    import sys
    sys.stdout.write(json.dumps(openapi_document(), indent=2, sort_keys=True) + "\n")
