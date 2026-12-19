"""npc_maker's jp-auth client (N2_PLAN.md S-2), on the fake jp-auth and, with NPC_PG_LIVE=1, on bifrost's
real app (`create_app`) over a schema of the scratch Postgres. The same scenario runs on both, so the fake
can't drift from jp-auth unnoticed.

    .venv/bin/python -m pytest -q tests/test_jp_auth.py
    NPC_PG_LIVE=1 .venv/bin/python -m pytest -q tests/test_jp_auth.py
"""
from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest

from services import access
from services.jp_auth import AuthClient, AuthRefused, AuthUnavailable
from tests import pgtest
from tests.fake_auth import FakeAuth

ADMIN_PW = "admin password 1"
PW = "a good password"


class Live:
    """bifrost's own jp-auth app on a scratch schema; its admin made through its own store."""

    def __init__(self, tmp_path):
        import sqlalchemy as sa
        from bifrost.auth.server import create_app
        from bifrost.auth.store import AccountStore, migrate, open_engine
        schema = "a_" + uuid.uuid4().hex[:12]
        root = sa.create_engine(pgtest.url().replace("postgresql://", "postgresql+psycopg://"))
        with root.begin() as c:
            c.execute(sa.text(f"create schema {schema}"))
        root.dispose()
        cfg = tmp_path / "jp_auth.env"
        cfg.write_text(f"DATABASE_URL={pgtest.url()}\nPGSCHEMA={schema}\n")
        self.engine = open_engine(pgtest.url(), schema)
        migrate(self.engine)
        self.store = AccountStore(self.engine)
        self.app = create_app(cfg, tmp_path / "data")
        self.url = "http://jp-auth.test"

    def client(self) -> AuthClient:
        return AuthClient(self.url, httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url=self.url))

    def close(self):
        self.engine.dispose()


@pytest.fixture(params=["fake", pytest.param("live", marks=pgtest.live)])
def jp(request, tmp_path):
    svc = FakeAuth() if request.param == "fake" else Live(tmp_path)
    yield svc
    if request.param == "live":
        svc.close()


def run(coro):
    return asyncio.run(coro)


def test_sign_in_projects_and_roles(jp):
    admin = jp.store.create_admin("Root Admin", ADMIN_PW)

    async def go():
        c = jp.client()
        try:
            t = await c.sign_in("root admin", ADMIN_PW)
            assert t.account.id == admin.id and t.account.is_admin and t.refresh_token and t.expires_in == 900
            assert (await c.me(t.access_token)).name == "Root Admin"

            inv = await c.create_invite(t.access_token)
            gm = await c.create_account(inv.code, "Gale", PW)
            with pytest.raises(AuthRefused) as e:
                await c.create_account(inv.code, "Again", PW)            # an invite is used once
            assert e.value.code == "invalid-request"
            await c.update_account(t.access_token, gm.id, can_create_projects=True)
            inv2 = await c.create_invite(t.access_token)
            pal = await c.create_account(inv2.code, "Pal", PW)

            g = await c.sign_in("Gale", PW)
            p = await c.create_project(g.access_token, "The Town")
            assert p.role == "owner" and [x.name for x in await c.projects(g.access_token)] == ["The Town"]

            # a project token carries the role; the refresh token is used up
            r = await c.refresh(g.refresh_token, p.id)
            claims = await c.verify(r.access_token)
            assert (claims.sub, claims.project_id, claims.role) == (gm.id, p.id, "owner")
            twin = await c.refresh(g.refresh_token)                       # a second tab within 30 s: still fine
            assert twin.refresh_token != r.refresh_token

            # someone with no role gets a token without one
            pt = await c.sign_in("Pal", PW)
            pr = await c.refresh(pt.refresh_token, p.id)
            assert (await c.verify(pr.access_token)).role is None
            with pytest.raises(AuthRefused) as e:
                await c.rename_project(pt.access_token, p.id, "Mine")
            assert e.value.code == "not-found"

            assert (await c.rename_project(r.access_token, p.id, "The City")).name == "The City"
            await c.delete_project(r.access_token, p.id)
            assert await c.projects(r.access_token) == []

            # a wrong password, a disabled account
            with pytest.raises(AuthRefused) as e:
                await c.sign_in("Gale", "not the password")
            assert e.value.code == "unauthenticated"
            await c.update_account(t.access_token, pal.id, disabled=True)
            with pytest.raises(AuthRefused) as e:
                await c.refresh(pr.refresh_token)
            assert e.value.code == "unauthenticated"
            assert [a.name for a in await c.accounts(t.access_token)] == ["Gale", "Pal", "Root Admin"]

            await c.sign_out(r.refresh_token)
            with pytest.raises(AuthRefused):
                await c.refresh(r.refresh_token)
            with pytest.raises(AuthRefused) as e:
                await c.verify(r.access_token[:-4] + "AAAA")
            assert e.value.code == "unauthenticated"
        finally:
            await c.close()

    run(go())


def test_a_refresh_token_replaced_long_ago_ends_its_session():
    """jp-auth's rule (bifrost plan-account-store D-6), on the fake, whose clock can be moved."""
    fake = FakeAuth()
    fake.store.create_admin("Root Admin", ADMIN_PW)
    now = [1000.0]
    fake.store.clock = lambda: now[0]

    async def go():
        c = fake.client()
        try:
            t = await c.sign_in("Root Admin", ADMIN_PW)
            newer = await c.refresh(t.refresh_token)
            now[0] += 31
            with pytest.raises(AuthRefused) as e:
                await c.refresh(t.refresh_token)
            assert e.value.code == "unauthenticated" and e.value.status == 401
            with pytest.raises(AuthRefused):                              # and the whole family is gone
                await c.refresh(newer.refresh_token)
        finally:
            await c.close()

    run(go())


def test_jp_auth_down_is_never_allowed():
    from bifrost.auth.tokens import Claims, sign
    elsewhere = FakeAuth()
    good = sign(Claims.new("someone", "user", project_id="p", role="owner"), *elsewhere.keys.current())

    async def go():
        c = AuthClient("http://127.0.0.1:9")                              # nothing listens there
        try:
            with pytest.raises(AuthUnavailable):
                await c.sign_in("anyone", PW)
            with pytest.raises(AuthUnavailable):                          # a token, but no keys to check it
                await c.verify(good)
            with pytest.raises(AuthRefused):                              # not a token at all
                await c.verify("x.y.z")
        finally:
            await c.close()

        fake = FakeAuth()                                                 # up, but its database isn't
        fake.backend.down = True
        c = fake.client()
        try:
            with pytest.raises(AuthUnavailable):
                await c.sign_in("anyone", PW)
        finally:
            await c.close()

    run(go())


def test_the_rule_table():
    table = {(r, a): access.can(r, a) for r in (*access.ROLES, None) for a in access.ACTIONS}
    assert {a for (r, a), ok in table.items() if r == "owner" and ok} == set(access.ACTIONS)
    assert {a for (r, a), ok in table.items() if r == "editor" and ok} == {"read", "read_secrets", "write", "test"}
    assert {a for (r, a), ok in table.items() if r == "tester" and ok} == {"read", "test"}
    assert {a for (r, a), ok in table.items() if r == "viewer" and ok} == {"read"}
    assert not any(ok for (r, a), ok in table.items() if r is None)
    assert not access.visible(None) and access.visible("viewer")
    with pytest.raises(ValueError):
        access.can("owner", "fly")
