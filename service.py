#!/usr/bin/env python3
"""npc_maker — the server.

    python service.py                 # http://127.0.0.1:7865/

``main`` is npc_maker itself: data, the KoboldCPP client and the handlers every feature runs
through. Sign-in is jp-auth's (``pantheon_web/auth.py``, N2_PLAN.md S-3): pytincture's cookie holds
only a session id, and npc_maker keeps the jp-auth session for it. The page is a pytincture
app built here (``appcode/``): its BFF classes call ``main``'s handlers directly with the
signed-in user's context, and ``pantheon_web/`` adds the plain routes a JSON BFF cannot
serve (images and uploads).

**Any device on the LAN, plain HTTP.** npc_maker is a local product for whoever installs it,
so it answers on every interface at ``http://<host>:7865/``. pytincture's
``allow_development_auth_origin`` mode does exactly that (origin taken from the request,
non-``Secure`` cookies, no host list) but refuses any client that isn't loopback, so
``LanAsLoopback`` tells it every client is. ``localhost`` is redirected to ``127.0.0.1``.

``main.app`` (the old FastAPI app with its ``/api`` routes) is no longer served; it remains
the home of the handlers and is what the unit tests exercise.

Environment:

| var | default | what |
|---|---|---|
| ``PANTHEON_PORT`` | 7865 | listen port, and the port in the browser's address — publish it on the same number |
| ``PANTHEON_BIND`` | 0.0.0.0 | listen address |
| ``PANTHEON_DATA_DIR`` | ./data | a throwaway library for dev/test |
| ``HUB_SOURCES`` | none | the content hubs, as JSON (services/hub.py); the first folder can be published to |
| ``JP_AUTH_URL`` | http://jp-auth:8080 | where jp-auth answers |
"""
from __future__ import annotations

import logging
import os
import secrets
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
APPCODE = HERE / "appcode"
# main.py, services/, models/ and pantheon_web/ import from the repo root; BFF modules are
# loaded by pytincture from appcode/ and import `bff.*` / `ui.*` names from there.
for p in (str(HERE), str(APPCODE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from fastapi import Request  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pytincture import PytinctureConfig, create_app  # noqa: E402

import main  # noqa: E402  — npc_maker itself
from pantheon_web.login_page import NOTICES, LoginPageMiddleware, check_at_startup  # noqa: E402
from pantheon_web.sign_in_failover import SignInFailover  # noqa: E402
from pantheon_web.media import router as media_router  # noqa: E402
from pantheon_web.signup import router as signup_router
from pantheon_web import api_v1  # noqa: E402

logging.basicConfig(level=logging.INFO)

APPLICATION = "pantheon"
PORT = int(os.environ.get("PANTHEON_PORT", "7865"))
BIND = os.environ.get("PANTHEON_BIND", "0.0.0.0")
ORIGIN = f"http://127.0.0.1:{PORT}"   # what the startup line prints; any host name works


def _session_secret() -> str:
    """pytincture's cookie key, made on first start. The cookie holds only a session id (D-3)."""
    f = main.DATA / "session.key"
    if not f.exists():
        f.write_text(secrets.token_hex(32))
        f.chmod(0o600)
    return f.read_text().strip()


class LanAsLoopback:
    """Present every client to pytincture as 127.0.0.1 (the LAN spike).

    ``allow_development_auth_origin`` is the pytincture mode that signs users in over plain
    HTTP on whatever address the browser used, but a middleware of its own answers 403 to
    any non-loopback client. npc_maker is never exposed beyond the home network, so the
    check is answered here. Outermost, ahead of that middleware.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and scope.get("client"):
            scope = dict(scope, client=("127.0.0.1", scope["client"][1]))
        await self.app(scope, receive, send)


class LocalhostRedirect:
    """``localhost`` -> ``127.0.0.1``, same port and path.

    Sessions are per host name, so one name for this computer keeps one sign-in (it was
    required when pytincture's host check admitted only the literal IP).
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            host = dict(scope.get("headers") or []).get(b"host", b"").decode("latin-1")
            name, _, port = host.partition(":")
            if name.lower() == "localhost":
                path = scope.get("raw_path") or scope.get("path", "/").encode()
                qs = scope.get("query_string") or b""
                target = f"http://127.0.0.1:{port or PORT}{path.decode('latin-1')}" + (
                    f"?{qs.decode('latin-1')}" if qs else "")
                await send({"type": "http.response.start", "status": 307,
                            "headers": [(b"location", target.encode("latin-1")),
                                        (b"content-length", b"0")]})
                await send({"type": "http.response.body", "body": b""})
                return
        await self.app(scope, receive, send)


def _require_database() -> None:
    """D-7: the cast lives in PostgreSQL, so no settings file means no start, with the command
    that writes one. A database that is set up but down is not checked here: the page says
    so until it is back (REQUIREMENTS.md R-26)."""
    from services import db_settings

    if main.STORE is not None:          # tests and dev tools that brought their own store
        return
    try:
        db_settings.read()
    except db_settings.SettingsError as exc:
        raise SystemExit(f"npc_maker can't start: {exc}. Or point NPC_MAKER_SETTINGS at the file.")


def _sign_out_at_jp_auth(application) -> None:
    """pytincture's sign-out, then the jp-auth session behind it. Ahead of pytincture's own route,
    which only clears the cookie."""
    from fastapi.routing import APIRoute
    from pytincture.backend import app as backend

    from pantheon_web import auth

    async def logout(request: Request):
        claims = dict(request.session.get("user") or {})
        response = await backend.logout(request, APPLICATION)     # checks the sign-in and its CSRF token
        await auth.sign_out(claims)
        return response

    application.router.routes.insert(0, APIRoute(f"/{APPLICATION}/auth/logout", logout, methods=["POST"],
                                                 include_in_schema=False))


def build_web_app():
    _require_database()
    from services import hub
    hub.hub()                                   # a mistake in HUB_SOURCES stops the start, not a page later
    application = create_app(PytinctureConfig(
        modules_path=str(APPCODE),
        default_application=APPLICATION,
        enable_user_login=True,
        # Password login over plain HTTP on any address (see LanAsLoopback).
        allow_development_auth_origin=True,
        session_https_only=False,
        session_secret=_session_secret(),
        # Its own: browsers share cookies across ports, and with Whimsy's "pantheon" (:7861) signing in to
        # one signed the other out (2026-12-04: "Could not open the studio" after switching between them).
        cookie_namespace="npc-maker",
        # A stream's whole life (default 5 min). Reading a long source document for Create with
        # AI took 4–5 min on a 24B model and was cut off (2026-11-12); the steps also survive a
        # cut now (main._creator_stream), this just avoids it.
        bff_stream_max_seconds=1800.0,
        environment={
            # jp-auth's accounts (pantheon_web/auth.py); the cookie keeps only the session id.
            "AUTH_USER_AUTHENTICATOR": "pantheon_web.auth.authenticate",
            "AUTH_SESSION_CLAIM_KEYS": "session",
        },
    ))
    check_at_startup()
    application.add_middleware(LoginPageMiddleware)
    application.add_middleware(SignInFailover, notices=NOTICES)   # a failed sign-in stays on the form
    application.include_router(media_router)
    application.include_router(signup_router)
    api_v1.install(application)                 # /api/v1 for other tools, jp-auth tokens (N2 S-5)
    _sign_out_at_jp_auth(application)

    @application.get("/api/health", include_in_schema=False)
    def health():
        # Public and cheap: the stack launcher and compose healthchecks probe it. It says
        # the server is up, not that KoboldCPP is (that shows on the page).
        return {"ok": True}

    # The page's own assets (its stylesheet).
    application.mount("/pstatic", StaticFiles(directory=str(APPCODE / "static")), name="pstatic")

    @application.middleware("http")
    async def revalidate_assets(request, call_next):
        # StaticFiles sends an ETag but no Cache-Control, so a browser may reuse a stale
        # stylesheet after a rebuild without asking. no-cache = always revalidate (a 304
        # when unchanged), so a new image's CSS shows on the next load.
        response = await call_next(request)
        if request.url.path.startswith("/pstatic/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    # main's KoboldCPP client was closed by main.app's shutdown hook when it was
    # the served app; it no longer is.
    from contextlib import asynccontextmanager

    base_lifespan = application.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app_):
        async with base_lifespan(app_) as state:
            yield state
        await main._shutdown()
        from pantheon_web import auth
        await auth.close()

    application.router.lifespan_context = lifespan

    application.add_middleware(LocalhostRedirect)
    application.add_middleware(LanAsLoopback)            # last added = outermost
    return application


app = build_web_app()


if __name__ == "__main__":
    import uvicorn

    print(f"npc_maker: {ORIGIN}/", flush=True)
    uvicorn.run(app, host=BIND, port=PORT, log_level="info")
