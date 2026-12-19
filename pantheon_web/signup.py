"""Making an account with an invite code (N2_PLAN.md S-3): ``/pmedia/signup``.

A plain form in the sign-in page's look. It asks jp-auth to make the account (``POST /accounts`` with
the code), then sends the person to sign in. Nothing is kept here: the code, the name and the
password go straight to jp-auth, and none of them is ever written back into the page or a log.
"""
from __future__ import annotations

import html
import logging

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from pantheon_web.login_page import _HEAD

log = logging.getLogger("pantheon.signup")
router = APIRouter(prefix="/pmedia")
MIN_PASSWORD, MAX_PASSWORD = 10, 256


def _page(error: str = "", name: str = "", status: int = 200) -> HTMLResponse:
    msg = f'<p class="su-msg" role="alert">{html.escape(error)}</p>' if error else ""
    body = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
{_HEAD.decode()}
<body><div class="login-container">
<div class="su-mark">N</div><h2>npc_maker</h2><p class="su-tag">make your account</p>{msg}
<form method="post" action="/pmedia/signup" autocomplete="off">
<input class="input-field" type="text" name="code" placeholder="Invite code" required autofocus>
<input class="input-field" type="text" name="name" placeholder="Your name" autocomplete="username"
       value="{html.escape(name, quote=True)}" required maxlength="64">
<input class="input-field" type="password" name="password" placeholder="Password ({MIN_PASSWORD}+ characters)"
       autocomplete="new-password" required minlength="{MIN_PASSWORD}" maxlength="{MAX_PASSWORD}">
<input class="input-field" type="password" name="again" placeholder="Password again" autocomplete="new-password" required>
<input class="submit-button" type="submit" value="Make my account">
</form><p class="su-alt"><a href="/pantheon/login">I have an account</a></p></div></body></html>"""
    return HTMLResponse(body, status, headers={"Cache-Control": "no-store"})


@router.get("/signup", include_in_schema=False)
async def signup_form() -> HTMLResponse:
    return _page()


@router.post("/signup", include_in_schema=False)
async def signup(request: Request):
    from pantheon_web import auth
    from services.jp_auth import AuthRefused, AuthUnavailable

    form = await request.form()
    code, name = str(form.get("code") or "").strip(), str(form.get("name") or "").strip()
    password, again = str(form.get("password") or ""), str(form.get("again") or "")
    if not code or not name:
        return _page("An invite code and a name are both needed.", name, 400)
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        return _page(f"A password is {MIN_PASSWORD}–{MAX_PASSWORD} characters.", name, 400)
    if password != again:
        return _page("The two passwords aren't the same.", name, 400)
    try:
        await auth.client().create_account(code, name, password)
    except AuthUnavailable:
        return _page("Sign-in can't be reached right now. Try again in a moment.", name, 503)
    except AuthRefused as exc:
        if exc.code == "conflict":
            return _page("That name is taken. Choose another.", "", 409)
        if exc.code == "too-many-attempts":
            return _page("Too many attempts. Wait a minute and try again.", name, 429)
        if exc.code == "invalid-request" and "invite" not in (exc.detail or "").lower() and "code" not in (exc.detail or "").lower():
            return _page(exc.detail[:1].upper() + exc.detail[1:] if exc.detail else "That isn't valid.", name, 400)
        return _page("That invite code can't be used: it may be wrong, used or expired.", name, 400)
    log.info("account made with an invite")
    return RedirectResponse("/pantheon/login?e=made", 303)
