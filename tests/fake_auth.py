"""A jp-auth for tests (N2_PLAN.md S-2): bifrost's own app and routes, with an in-memory account store in
place of Postgres. The HTTP contract is therefore jp-auth's own; only the storage is fake. Its keys are a
real Ed25519 key made in a temp folder, so tokens are real tokens.

    fake = FakeAuth()
    admin = fake.store.create_admin("Root", "admin password 1")
    client = fake.client()                     # services.jp_auth.AuthClient talking to it in-process
    fake.serve()                               # or on a loopback port, for the browser smoke test

Not a model of jp-auth's every rule: names are unique case-insensitively, passwords 10+ characters,
a replaced refresh token still works for 30 s (two tabs at once) and after that ends its whole family,
as jp-auth's does (`fake.clock` moves time), a disabled account can do nothing, and project roles behave as the
contract says. Rate limits, audit and API keys are left out.
"""
from __future__ import annotations

import secrets
import socket
import tempfile
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import httpx
from bifrost.auth.keys import KeyStore
from bifrost.auth.server import build
from bifrost.auth.store import (Account, BadCredentials, Disabled, Forbidden, Invite, InvalidInput, InviteInvalid,
                                LastOwner, Member, NameTaken, NotFound, Project, SessionInvalid, Session)
from bifrost.auth.store.base import GRACE_S
from bifrost.auth.store.projects import ROLES

from services.jp_auth import AuthClient


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _key(name: str) -> str:
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64:
        raise InvalidInput("a name is 1–64 characters")
    return name.strip().casefold()


def _password(p: str) -> str:
    if not isinstance(p, str) or not 10 <= len(p) <= 256:
        raise InvalidInput("a password is 10–256 characters")
    return p


class FakeStore:
    def __init__(self):
        self.lock = threading.RLock()
        self.accts: Dict[str, Account] = {}
        self.pw: Dict[str, str] = {}
        self.notice: Dict[str, bool] = {}
        self.sessions: Dict[str, list] = {}                  # refresh token -> [account id, family, replaced at]
        self.clock = time.monotonic
        self.invites: Dict[str, tuple[Invite, Optional[str]]] = {}   # code -> (invite, used by)
        self.projects: Dict[str, Project] = {}
        self.roles: Dict[tuple[str, str], str] = {}          # (project, account) -> role
        self.calls: List[str] = []

    # ---- accounts ----
    def _new_account(self, name: str, password: str, admin: bool = False) -> Account:
        key = _key(name)
        if any(a.name.casefold() == key for a in self.accts.values()):
            raise NameTaken("that name is taken")
        a = Account(id=secrets.token_hex(8), name=name.strip(), is_admin=admin, can_create_projects=False,
                    created_at=_now(), disabled=False)          # as jp-auth: an admin allows it, even for themself
        self.accts[a.id], self.pw[a.id] = a, _password(password)
        return a

    def _actor(self, by: str) -> Account:
        a = self.accts.get(by)
        if a is None or a.disabled:
            raise Forbidden("not signed in as an enabled account")
        return a

    def _admin(self, by: str) -> Account:
        a = self._actor(by)
        if not a.is_admin:
            raise Forbidden("only an admin does that")
        return a

    def create_admin(self, name: str, password: str) -> Account:
        with self.lock:
            return self._new_account(name, password, admin=True)

    def create_invite(self, by: str) -> tuple[Invite, str]:
        with self.lock:
            self._admin(by)
            code = secrets.token_urlsafe(16)
            inv = Invite(id=secrets.token_hex(6), created_at=_now(), expires_at=_now() + timedelta(days=7))
            self.invites[code] = (inv, None)
            return inv, code

    def revoke_invite(self, by: str, invite_id: str) -> None:
        with self.lock:
            self._admin(by)
            for code, (inv, _) in list(self.invites.items()):
                if inv.id == invite_id:
                    del self.invites[code]
                    return
            raise NotFound("no such invite")

    def create_account(self, code: str, name: str, password: str) -> Account:
        with self.lock:
            got = self.invites.get(code)
            if got is None or got[1] is not None or got[0].expires_at < _now():
                raise InviteInvalid("that invite code can't be used")
            a = self._new_account(name, password)
            self.invites[code] = (got[0], a.id)
            return a

    def _start(self, account_id: str, family: Optional[str] = None) -> str:
        token = secrets.token_urlsafe(24)
        self.sessions[token] = [account_id, family or secrets.token_hex(6), None]
        return token

    def sign_in(self, name: str, password: str) -> Session:
        with self.lock:
            self.calls.append("sign-in")
            a = next((a for a in self.accts.values() if a.name.casefold() == str(name).strip().casefold()), None)
            if a is None or self.pw[a.id] != password:
                raise BadCredentials("wrong name or password")
            if a.disabled:
                raise Disabled("this account is disabled")
            notice = self.notice.pop(a.id, False)
            return Session(account=a, refresh_token=self._start(a.id), family="", password_reset_notice=notice)

    def account(self, account_id: str) -> Optional[Account]:
        return self.accts.get(account_id)

    def accounts(self, by: str) -> List[Account]:
        with self.lock:
            self._admin(by)
            return sorted(self.accts.values(), key=lambda a: a.name.casefold())

    def update_account(self, by: str, account_id: str, *, disabled: Optional[bool] = None,
                       can_create_projects: Optional[bool] = None, new_password: Optional[str] = None,
                       name: Optional[str] = None) -> Account:
        with self.lock:
            self._admin(by)
            a = self.accts.get(account_id)
            if a is None:
                raise NotFound("no such account")
            if name is not None:
                a = replace(a, name=name)
            if disabled is not None:
                if account_id == by and disabled:
                    raise Forbidden("an admin can't disable themself")
                a = replace(a, disabled=disabled)
                if disabled:
                    self._end_all(account_id)
            if can_create_projects is not None:
                a = replace(a, can_create_projects=can_create_projects)
            if new_password is not None:
                self.pw[account_id] = _password(new_password)
                self.notice[account_id] = True
                self._end_all(account_id)
            self.accts[account_id] = a
            return a

    def change_password(self, account_id: str, old: str, new: str, keep: Optional[str] = None) -> None:
        with self.lock:
            self._actor(account_id)
            if self.pw[account_id] != old:
                raise BadCredentials("wrong password")
            if keep is not None and self.sessions.get(keep, [""])[0] != account_id:
                raise SessionInvalid("not a session of this account")
            self.pw[account_id] = _password(new)
            self._end_all(account_id, keep=keep)

    def _end_all(self, account_id: str, keep: Optional[str] = None) -> None:
        for t, (aid, _, _) in list(self.sessions.items()):
            if aid == account_id and t != keep:
                del self.sessions[t]

    # ---- sessions ----
    def refresh(self, token: str) -> Session:
        with self.lock:
            self.calls.append("token")
            got = self.sessions.get(token)
            if got is None or self.accts[got[0]].disabled:
                raise SessionInvalid("sign in again")
            if got[2] is not None and self.clock() - got[2] > GRACE_S:     # replaced long ago: stolen
                for t in [t for t, s in self.sessions.items() if s[1] == got[1]]:
                    del self.sessions[t]
                raise SessionInvalid("sign in again")
            if got[2] is None:
                got[2] = self.clock()
            return Session(account=self.accts[got[0]], refresh_token=self._start(got[0], got[1]), family=got[1])

    def sign_out(self, token: str, all: bool = False) -> bool:
        with self.lock:
            got = self.sessions.get(token)
            if got is None or (got[2] is not None and self.clock() - got[2] > GRACE_S):
                return False
            for t in [t for t, s in self.sessions.items() if (s[0] == got[0] if all else s[1] == got[1])]:
                del self.sessions[t]
            return True

    # ---- projects ----
    def create_project(self, by: str, name: str) -> Project:
        with self.lock:
            if not self._actor(by).can_create_projects:
                raise Forbidden("this account can't create projects")
            p = Project(id=secrets.token_hex(8), name=name.strip(), created_at=_now())
            if not p.name:
                raise InvalidInput("a name is 1–100 characters")
            self.projects[p.id], self.roles[(p.id, by)] = p, "owner"
            return p

    def project_role(self, account_id: str, project_id: str) -> Optional[str]:
        a = self.accts.get(account_id)
        return None if a is None or a.disabled else self.roles.get((project_id, account_id))

    def projects_of(self, account_id: str) -> List[tuple[Project, str]]:
        return sorted(((self.projects[p], r) for (p, a), r in self.roles.items() if a == account_id),
                      key=lambda x: x[0].name)

    def _owner(self, by: str, project_id: str, what: str) -> None:
        self._actor(by)
        role = self.roles.get((project_id, by)) if project_id in self.projects else None
        if role is None:
            raise NotFound("no such project")
        if role != "owner":
            raise Forbidden(f"only an owner {what}")

    def rename_project(self, by: str, project_id: str, name: str) -> Project:
        with self.lock:
            self._owner(by, project_id, "renames a project")
            if not str(name).strip():
                raise InvalidInput("a name is 1–100 characters")
            self.projects[project_id] = replace(self.projects[project_id], name=name.strip())
            return self.projects[project_id]

    def delete_project(self, by: str, project_id: str) -> None:
        with self.lock:
            self._owner(by, project_id, "deletes a project")
            del self.projects[project_id]
            for k in [k for k in self.roles if k[0] == project_id]:
                del self.roles[k]

    def set_member(self, by: str, project_id: str, account_id: str, role: str) -> None:
        with self.lock:
            if role not in ROLES:
                raise InvalidInput(f"a role is one of {', '.join(ROLES)}")
            self._owner(by, project_id, "manages members")
            if account_id not in self.accts:
                raise NotFound("no such account")
            owners = [a for (p, a), r in self.roles.items() if p == project_id and r == "owner" and a != account_id]
            if role != "owner" and not owners:
                raise LastOwner("a project keeps at least one owner")
            self.roles[(project_id, account_id)] = role

    def remove_member(self, by: str, project_id: str, account_id: str) -> None:
        with self.lock:
            self._owner(by, project_id, "manages members")
            if self.roles.pop((project_id, account_id), None) is None:
                raise NotFound("not a member")

    def members_of(self, project_id: str) -> List[Member]:
        return [Member(a, self.accts[a].name, r) for (p, a), r in self.roles.items() if p == project_id]

    def members(self, by: str, project_id: str) -> List[Member]:
        with self.lock:
            self._owner(by, project_id, "manages members")
            return self.members_of(project_id)



class _Backend:
    def __init__(self, store: FakeStore):
        self._store, self.down = store, False

    def store(self):
        if self.down:
            from bifrost.auth.server.backend import DOWN, Unavailable
            raise Unavailable(DOWN)
        return self._store

    def health(self) -> str:
        return "down" if self.down else "up"

    def close(self) -> None:
        pass


class FakeAuth:
    def __init__(self):
        self.store = FakeStore()
        self.backend = _Backend(self.store)
        self._dir = tempfile.TemporaryDirectory(prefix="fake-jp-auth-")
        self.keys = KeyStore(f"{self._dir.name}/jwt")
        self.app = build(self.backend, self.keys)
        self.url = "http://jp-auth.test"
        self._server = None

    def client(self) -> AuthClient:
        http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url=self.url)
        return AuthClient(self.url, http)

    def serve(self) -> str:
        """On a loopback port, in a thread; returns the base URL."""
        import uvicorn
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self._server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=port, log_level="warning"))
        threading.Thread(target=self._server.run, daemon=True).start()
        for _ in range(100):
            if self._server.started:
                break
            time.sleep(0.05)
        self.url = f"http://127.0.0.1:{port}"
        return self.url

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True


PASSWORD = "a good password"


def signed_in(fake: "FakeAuth", name: str, admin: bool = False, can_create: bool = True):
    """A person signed in through the page's own path (pantheon_web.auth.authenticate), as a main.Ctx.
    `ctx.claims` is what pytincture keeps in its cookie, for BFF classes: cls(_user=ctx.claims).
    By default they may create projects, as a GM does."""
    import asyncio

    from pantheon_web import auth
    if admin:
        fake.store.create_admin(name, PASSWORD)
    else:
        boss = next((a for a in fake.store.accts.values() if a.is_admin), None) or \
            fake.store.create_admin("Root Admin", "admin password 1")
        _, code = fake.store.create_invite(boss.id)
        made = fake.store.create_account(code, name, PASSWORD)
        if can_create:
            fake.store.update_account(boss.id, made.id, can_create_projects=True)
    claims = asyncio.run(auth.authenticate(name, PASSWORD))
    ctx = asyncio.run(auth.ctx_for(claims))
    ctx.claims = claims
    return ctx

