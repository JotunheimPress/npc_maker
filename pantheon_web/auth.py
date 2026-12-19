"""Sign-in through jp-auth, and the signed-in person's context (N2_PLAN.md S-3, D-1, D-3).

Server-only. The page (``appcode/``) never imports this; BFF classes do, inside their methods.

**The browser never holds a token** (spec D-9). ``authenticate`` signs in at jp-auth, keeps the
refresh token in npc_maker's ``web_sessions`` table under a new random session id, and gives
pytincture only ``{"session": <id>}`` for its cookie. The table keeps the id's SHA-256, so a copy of
the database can't be used as a cookie.

**Every page call** goes through ``ctx_for``: the session row, and at most every ``CHECK_S`` seconds a
call to jp-auth's ``/me``, so an account disabled there is signed out here on its next call, and
an admin who stops being one loses admin pages. Access tokens are kept in memory per session and
project until ``MARGIN_S`` before they expire; one refresh at a time per session (an asyncio lock:
npc_maker is one process, and jp-auth's 30 s grace covers a second one).

jp-auth down: a signed-in page keeps working while its cached access token does (up to 15 minutes);
after that it is signed out, and the sign-in form says jp-auth can't be reached. Nothing is allowed
that couldn't be checked.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
import time
from typing import Any, Dict, Mapping, Optional, Tuple

from fastapi import HTTPException

from services.cast_store import WebSession
from services.jp_auth import AuthClient, AuthRefused, AuthUnavailable

log = logging.getLogger("pantheon.auth")

CHECK_S = 30.0        # how stale "this account is still enabled", or a project role, may be
MARGIN_S = 60.0       # an access token this close to expiring is replaced

CLIENT: Optional[AuthClient] = None          # tests put a FakeAuth client here
_tokens: Dict[Tuple[str, Optional[str]], Tuple[str, float]] = {}    # (session hash, project) -> (token, expires)
_checked: Dict[str, Tuple[float, Any]] = {}                          # session hash -> (when, Person)
_locks: Dict[str, asyncio.Lock] = {}


class SignedOut(Exception):
    """The session is over: jp-auth no longer accepts it."""


def client() -> AuthClient:
    global CLIENT
    if CLIENT is None:
        CLIENT = AuthClient()
    return CLIENT


def _hash(session_id: str) -> str:
    return hashlib.sha256(session_id.encode()).hexdigest()


def _forget(h: str) -> None:
    for k in [k for k in _tokens if k[0] == h]:
        del _tokens[k]
    _checked.pop(h, None)
    _locks.pop(h, None)


async def _store(fn, *a):
    import main
    return await main._cast(lambda: getattr(main._store(), fn)(*a))


def _person(a):
    """A jp-auth account (services.jp_auth.Account) as main.Person."""
    import main
    return main.Person(a.id, a.name, "admin" if a.is_admin else "user", a.can_create_projects)


# ---- sign-in ------------------------------------------------------------------------------------
async def authenticate(email: str, password: str, request: Any = None) -> Optional[dict]:
    """pytincture's AUTH_USER_AUTHENTICATOR. None is "wrong name or password"; the HTTP errors are
    turned into a message on the sign-in form by pantheon_web/login_page.py."""
    try:
        t = await client().sign_in(email or "", password or "")
    except AuthRefused as exc:
        if exc.code == "account-disabled":
            raise HTTPException(403, "This account is disabled") from None
        if exc.code == "too-many-attempts":
            raise HTTPException(429, "Too many attempts: wait a little") from None
        return None
    except AuthUnavailable:
        raise HTTPException(503, "Sign-in can't be reached") from None
    session_id = secrets.token_urlsafe(32)
    h = _hash(session_id)
    a = t.account
    await _store("session_create", WebSession(h, a.id, a.name, a.is_admin, t.refresh_token))
    now = time.monotonic()
    _tokens[(h, None)] = (t.access_token, now + t.expires_in)
    _checked[h] = (now, _person(a))
    log.info("signed in: account %s", a.id)
    return {"session": session_id}


# ---- each call ----------------------------------------------------------------------------------
async def ctx_for(claims: Optional[Mapping[str, Any]]):
    """The signed-in person's ``main.Ctx``, or None when the session is over (or there is none)."""
    import main

    sid = str((claims or {}).get("session") or "")
    if not sid:
        return None
    h = _hash(sid)
    row = await _store("session", h)
    if row is None:
        _forget(h)
        return None
    when, person = _checked.get(h, (0.0, None))
    if person is None or time.monotonic() - when > CHECK_S:
        try:
            person = _person(await client().me(await access_token(h)))
            _checked[h] = (time.monotonic(), person)
        except (SignedOut, AuthRefused):
            await end(h)
            return None
        except AuthUnavailable:
            if person is None or not _valid(h, None):
                return None
            # jp-auth is down but this session's token is still good: keep going until it isn't
    return main._ctx_for(person, h)


def _valid(h: str, project_id: Optional[str]) -> bool:
    got = _tokens.get((h, project_id))
    return bool(got) and got[1] - MARGIN_S > time.monotonic()


async def access_token(h: str, project_id: Optional[str] = None) -> str:
    """An access token for this session (for the project, with its role), refreshed when due.
    SignedOut if jp-auth no longer accepts the session; AuthUnavailable if it can't be asked."""
    if _valid(h, project_id):
        return _tokens[(h, project_id)][0]
    lock = _locks.setdefault(h, asyncio.Lock())
    async with lock:
        if _valid(h, project_id):                  # another call refreshed it meanwhile
            return _tokens[(h, project_id)][0]
        row = await _store("session", h)
        if row is None:
            raise SignedOut()
        try:
            t = await client().refresh(row.refresh_token, project_id)
        except AuthRefused:
            raise SignedOut() from None
        await _keep_refresh(h, t.refresh_token)
        # A project token carries the role: kept only CHECK_S, so a removed member or a lowered role shows
        # within that, not at the token's expiry (the session's own token has no role).
        life = t.expires_in if project_id is None else min(t.expires_in, CHECK_S + MARGIN_S)
        _tokens[(h, project_id)] = (t.access_token, time.monotonic() + life)
        return t.access_token


async def _keep_refresh(h: str, refresh: str) -> None:
    """The old refresh token is spent at jp-auth by now: losing the new one would end the session at the
    next refresh, so a failed write is tried again before giving up."""
    for attempt in range(3):
        try:
            await _store("session_set_refresh", h, refresh)
            return
        except Exception:  # noqa: BLE001 - the database blinked
            if attempt == 2:
                raise
            await asyncio.sleep(0.2 * (attempt + 1))


async def refresh_token(h: str) -> Optional[str]:
    row = await _store("session", h)
    return row.refresh_token if row else None


# ---- sign-out -----------------------------------------------------------------------------------
async def end(h: str) -> None:
    """Forget this session here, and end it at jp-auth if it can be reached."""
    row = await _store("session", h)
    _forget(h)
    if row is None:
        return
    await _store("session_delete", h)
    try:
        await client().sign_out(row.refresh_token)
    except (AuthRefused, AuthUnavailable) as exc:
        log.info("jp-auth sign-out not done (%s); the session runs out by itself", type(exc).__name__)


async def sign_out(claims: Optional[Mapping[str, Any]]) -> None:
    sid = str((claims or {}).get("session") or "")
    if sid:
        await end(_hash(sid))


async def close() -> None:
    global CLIENT
    if CLIENT is not None:
        await CLIENT.close()
        CLIENT = None
