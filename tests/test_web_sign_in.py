"""Signing in through jp-auth (N2_PLAN.md S-3), through the real web app (service.py) as a browser does,
with the fake jp-auth behind it (tests/fake_auth.py).

    .venv/bin/python -m pytest -q tests/test_web_sign_in.py
"""
from __future__ import annotations

import asyncio
import base64
import html
import json
import re
import time

import pytest
from fastapi.testclient import TestClient

import main
from pantheon_web import auth
from tests.fake_auth import PASSWORD, signed_in

ADMIN_PW = "admin password 1"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def web():
    import service                     # once; per test so the in-memory store (conftest) is set first
    return service.app


@pytest.fixture
def browser(web):
    with TestClient(web, base_url="http://127.0.0.1:7865", follow_redirects=False) as c:
        yield c


def _sign_in(c, name, password):
    page = c.get("/pantheon/login")
    token = re.search(r'name="login_csrf_token" value="([^"]+)"', page.text).group(1)
    return c.post("/pantheon/auth/user", data={"email": name, "password": password, "login_csrf_token": token},
                  headers={"accept": "text/html"})          # as a browser's form post


def _cookie_payloads(c) -> str:
    """Every cookie the browser holds, decoded as far as it can be (Starlette's are base64 JSON + a signature)."""
    out = []
    for name, value in c.cookies.items():
        out.append(f"{name}={value}")
        head = value.split(".")[0]
        try:
            out.append(base64.b64decode(head + "=" * (-len(head) % 4)).decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            pass
    return "\n".join(out)


def _person(jp, name):
    boss = next((a for a in jp.store.accts.values() if a.is_admin), None) or jp.store.create_admin("Root Admin", ADMIN_PW)
    _, code = jp.store.create_invite(boss.id)
    return jp.store.create_account(code, name, PASSWORD)


def test_signing_in_keeps_every_token_out_of_the_browser(browser, jp_auth):
    _person(jp_auth, "Gale")
    r = _sign_in(browser, "gale", PASSWORD)
    assert r.status_code == 303 and r.headers["location"].endswith("/pantheon/")
    held = _cookie_payloads(browser)
    assert '"session"' in held
    for secret in [t for t in jp_auth.store.sessions] + [tok for tok, _ in auth._tokens.values()]:
        assert secret not in held
    assert '"eyJ' not in held and "refresh_token" not in held           # no JWT, no token field, in any cookie
    row = next(iter(main._store()._sessions.values()))
    assert row.account_name == "Gale" and row.refresh_token in jp_auth.store.sessions
    assert re.fullmatch(r"[0-9a-f]{64}", row.id_hash)                   # only the id's hash is kept


@pytest.mark.parametrize("case, expect", [("wrong", "bad"), ("disabled", "off"), ("down", "down")])
def test_a_failed_sign_in_comes_back_to_the_form_saying_why(browser, jp_auth, case, expect):
    from pantheon_web.sign_in_failover import MESSAGES
    p = _person(jp_auth, "Gale")
    if case == "disabled":
        jp_auth.store.update_account(next(a.id for a in jp_auth.store.accts.values() if a.is_admin), p.id,
                                     disabled=True)
    if case == "down":
        jp_auth.backend.down = True
    r = _sign_in(browser, "Gale", "not the password" if case == "wrong" else PASSWORD)
    assert r.status_code == 303 and r.headers["location"] == f"/pantheon/login?e={expect}"
    page = browser.get(r.headers["location"])
    assert MESSAGES[expect] in page.text and "Have an invite code?" in page.text
    assert main._store()._sessions == {}


def test_a_stale_sign_in_form_comes_back_saying_it_expired(browser, jp_auth):
    from pantheon_web.sign_in_failover import MESSAGES
    _person(jp_auth, "Gale")
    r = browser.post("/pantheon/auth/user", data={"email": "Gale", "password": PASSWORD,
                                                  "login_csrf_token": "left open overnight"},
                     headers={"accept": "text/html"})
    assert r.status_code == 303 and r.headers["location"] == "/pantheon/login?e=expired"
    page = browser.get(r.headers["location"])
    assert MESSAGES["expired"] in html.unescape(page.text) and 'name="login_csrf_token"' in page.text
    assert _sign_in(browser, "Gale", PASSWORD).status_code == 303          # and the fresh form works


def test_signing_up_with_an_invite(browser, jp_auth):
    admin = jp_auth.store.create_admin("Root Admin", ADMIN_PW)
    _, code = jp_auth.store.create_invite(admin.id)
    form = browser.get("/pmedia/signup")
    assert form.status_code == 200 and 'name="code"' in form.text
    bad = browser.post("/pmedia/signup", data={"code": code, "name": "Pal", "password": PASSWORD, "again": "different!!"})
    assert bad.status_code == 400 and "The two passwords" in bad.text and PASSWORD not in bad.text and code not in bad.text
    short = browser.post("/pmedia/signup", data={"code": code, "name": "Pal", "password": "short", "again": "short"})
    assert short.status_code == 400 and "10–256" in short.text
    ok = browser.post("/pmedia/signup", data={"code": code, "name": "Pal", "password": PASSWORD, "again": PASSWORD})
    assert ok.status_code == 303 and ok.headers["location"] == "/pantheon/login?e=made"
    assert "Your account is ready" in browser.get(ok.headers["location"]).text
    again = browser.post("/pmedia/signup", data={"code": code, "name": "Other", "password": PASSWORD, "again": PASSWORD})
    assert again.status_code == 400 and "can't be used" in html.unescape(again.text)
    assert _sign_in(browser, "Pal", PASSWORD).status_code == 303
    jp_auth.backend.down = True
    down = browser.post("/pmedia/signup", data={"code": "x", "name": "Z", "password": PASSWORD, "again": PASSWORD})
    assert down.status_code == 503 and "can't be reached" in html.unescape(down.text)


def test_signing_out_ends_the_session_at_jp_auth_too(browser, jp_auth):
    p = _person(jp_auth, "Gale")
    _sign_in(browser, "Gale", PASSWORD)
    assert [s for s in jp_auth.store.sessions.values() if s[0] == p.id]
    csrf = next(v for k, v in browser.cookies.items() if k.endswith("csrf"))
    r = browser.post("/pantheon/auth/logout", headers={"X-CSRF-Token": csrf})
    assert r.status_code == 302 and r.headers["location"] == "/pantheon/login"
    assert main._store()._sessions == {}
    assert not [s for s in jp_auth.store.sessions.values() if s[0] == p.id]


def test_a_disabled_account_is_signed_out_on_its_next_call(jp_auth, monkeypatch):
    cur = signed_in(jp_auth, "Gale")
    admin = next(a for a in jp_auth.store.accts.values() if a.is_admin)
    assert run(auth.ctx_for(cur.claims)).user.username == "Gale"
    jp_auth.store.update_account(admin.id, cur.user.id, disabled=True)
    monkeypatch.setattr(auth, "CHECK_S", 0.0)
    assert run(auth.ctx_for(cur.claims)) is None
    assert main._store()._sessions == {}


def test_jp_auth_down_keeps_a_signed_in_page_until_its_token_runs_out(jp_auth, monkeypatch):
    cur = signed_in(jp_auth, "Gale")
    monkeypatch.setattr(auth, "CHECK_S", 0.0)
    jp_auth.backend.down = True
    assert run(auth.ctx_for(cur.claims)).user.username == "Gale"
    key = (cur.session, None)
    auth._tokens[key] = (auth._tokens[key][0], time.monotonic() + 30)      # within the margin: due
    assert run(auth.ctx_for(cur.claims)) is None                           # can't refresh, can't check
    assert main._store()._sessions != {}                                   # but not thrown away
    jp_auth.backend.down = False
    assert run(auth.ctx_for(cur.claims)).user.username == "Gale"


def test_two_tabs_refreshing_at_once_ask_jp_auth_once(jp_auth):
    cur = signed_in(jp_auth, "Gale")
    jp_auth.store.calls.clear()

    async def both():
        return await asyncio.gather(auth.access_token(cur.session, "p1"), auth.access_token(cur.session, "p1"))

    a, b = run(both())
    assert a == b and jp_auth.store.calls.count("token") == 1


def test_an_admin_manages_accounts_through_jp_auth(jp_auth):
    from appcode.bff.account import Account

    root = signed_in(jp_auth, "Boss", admin=True)
    pal = signed_in(jp_auth, "Pal")
    me = run(Account(_user=root.claims).settings())
    assert me["me"] == {"username": "Boss", "role": "admin"}
    assert run(Account(_user=pal.claims).users())["error"] == "Only an admin manages accounts."

    inv = run(Account(_user=root.claims).invite())
    assert inv["ok"] and len(inv["code"]) > 10
    listed = run(Account(_user=root.claims).users())
    assert [u["name"] for u in listed["users"]] == ["Boss", "Pal"]
    assert run(Account(_user=root.claims).set_can_create_projects(pal.user.id, True))["ok"]
    assert jp_auth.store.accts[pal.user.id].can_create_projects
    assert "10–256" in run(Account(_user=root.claims).reset_password(pal.user.id, "short"))["error"]
    assert run(Account(_user=root.claims).reset_password(pal.user.id, "a new password"))["ok"]
    assert run(Account(_user=root.claims).set_disabled(pal.user.id, True))["ok"]
    assert jp_auth.store.accts[pal.user.id].disabled

    jp_auth.backend.down = True
    assert run(Account(_user=root.claims).users())["unavailable"]


def test_changing_your_password_keeps_this_browser_and_ends_the_others(jp_auth):
    from appcode.bff.account import Account

    here = signed_in(jp_auth, "Gale")
    there = run(auth.authenticate("Gale", PASSWORD))
    assert run(Account(_user=here.claims).change_password("wrong one!!", "a new password"))["error"] == \
        "The current password is wrong."
    assert run(Account(_user=here.claims).change_password(PASSWORD, "a new password"))["ok"]
    auth._checked.clear()
    for k in [k for k in auth._tokens]:
        del auth._tokens[k]                                     # make both ask jp-auth again
    assert run(auth.ctx_for(here.claims)) is not None
    assert run(auth.ctx_for(there)) is None


def test_the_session_cookie_names_nothing_but_the_session(jp_auth):
    claims = run(auth.authenticate(_person(jp_auth, "Gale").name, PASSWORD))
    assert list(claims) == ["session"] and json.dumps(claims).count(".") == 0


def test_changing_your_password_with_a_token_due_keeps_the_new_refresh_token(jp_auth):
    """The access token is fetched first: refreshing it replaces the refresh token, which is the one to keep."""
    from appcode.bff.account import Account

    here = signed_in(jp_auth, "Gale")
    key = (here.session, None)
    run(auth.ctx_for(here.claims))
    auth._tokens[key] = (auth._tokens[key][0], time.monotonic() + 30)      # within the margin: due
    assert run(Account(_user=here.claims).change_password(PASSWORD, "a new password"))["ok"]
    auth._checked.clear()
    auth._tokens.clear()
    assert run(auth.ctx_for(here.claims)) is not None


def test_a_project_token_is_kept_only_as_long_as_a_role_may_be_stale(jp_auth):
    cur = signed_in(jp_auth, "Gale")
    run(auth.access_token(cur.session, "p1"))
    assert auth._tokens[(cur.session, "p1")][1] <= time.monotonic() + auth.CHECK_S + auth.MARGIN_S + 1
    assert auth._tokens[(cur.session, None)][1] > time.monotonic() + auth.CHECK_S + auth.MARGIN_S + 60


def test_a_refresh_token_write_that_fails_once_is_tried_again(jp_auth, monkeypatch):
    cur = signed_in(jp_auth, "Gale")
    real, calls = auth._store, []

    async def blink(fn, *a):
        calls.append(fn)
        if fn == "session_set_refresh" and calls.count(fn) == 1:
            raise RuntimeError("database blinked")
        return await real(fn, *a)
    monkeypatch.setattr(auth, "_store", blink)
    run(auth.access_token(cur.session, "p1"))
    assert calls.count("session_set_refresh") == 2
    auth._tokens.clear()
    assert run(auth.access_token(cur.session, "p1"))                 # the stored refresh token still works
