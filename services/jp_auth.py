"""npc_maker as a client of jp-auth (N2_PLAN.md S-2, D-15): the calls it makes and the tokens it checks.

jp-auth is the JotunheimPress sign-in service (bifrost `docs/plan-auth-server.md`; the contract is
jp-parent `docs/spec-shared-auth.md`). Every call goes to `{base}/api/v1/auth`. Two kinds of failure:
`AuthRefused` is jp-auth's answer (a wrong password, not allowed, no such project), with its problem type
as `code`; `AuthUnavailable` means it couldn't be asked or couldn't answer, so nothing may be allowed.
Secrets (passwords, refresh tokens, invite codes) only ever travel in bodies and are never logged.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, List, Optional

import httpx
from bifrost.auth.jwks import JwksCache
from bifrost.auth.tokens import AuthError, Claims

log = logging.getLogger(__name__)
PREFIX = "/api/v1/auth"
TIMEOUT = 5.0


def base_url() -> str:
    return (os.environ.get("JP_AUTH_URL") or "http://jp-auth:8080").rstrip("/")


class AuthUnavailable(Exception):
    """jp-auth couldn't be reached, or couldn't answer (its database is down)."""


class AuthRefused(Exception):
    def __init__(self, code: str, detail: str = "", status: int = 400, retry_after: Optional[int] = None):
        super().__init__(detail or code)
        self.code, self.detail, self.status, self.retry_after = code, detail, status, retry_after


@dataclass(frozen=True)
class Account:
    id: str
    name: str
    is_admin: bool
    can_create_projects: bool
    disabled: bool
    created_at: datetime

    @classmethod
    def of(cls, d: dict) -> "Account":
        return cls(d["id"], d["name"], bool(d["is_admin"]), bool(d["can_create_projects"]), bool(d["disabled"]),
                   datetime.fromisoformat(d["created_at"]))


@dataclass(frozen=True)
class Tokens:
    refresh_token: str = field(repr=False)
    access_token: str = field(repr=False)
    expires_in: int
    account: Optional[Account] = None          # only from sign-in
    password_reset_notice: bool = False


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    created_at: datetime
    role: Optional[str] = None

    @classmethod
    def of(cls, d: dict, role: Optional[str] = None) -> "Project":
        return cls(d["id"], d["name"], datetime.fromisoformat(d["created_at"]), d.get("role", role))


@dataclass(frozen=True)
class Invite:
    id: str
    code: str = field(repr=False)
    expires_at: datetime


class AuthClient:
    def __init__(self, base: Optional[str] = None, http: Optional[httpx.AsyncClient] = None):
        self.base = (base or base_url()).rstrip("/")
        self.http = http or httpx.AsyncClient(timeout=TIMEOUT)
        self.jwks = JwksCache(self.base + PREFIX + "/jwks", self.http)

    async def close(self) -> None:
        await self.http.aclose()

    # ---- the one door ----
    async def _call(self, method: str, path: str, body: Optional[dict] = None,
                    token: Optional[str] = None) -> Any:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        try:
            r = await self.http.request(method, self.base + PREFIX + path, json=body, headers=headers)
        except httpx.HTTPError as exc:
            log.warning("jp-auth can't be reached at %s: %s", self.base, type(exc).__name__)
            raise AuthUnavailable("sign-in can't be reached") from None
        if r.status_code < 300:
            return r.json() if r.content else None
        try:
            problem = r.json()
            code = str(problem.get("type", "")).rsplit(":", 1)[-1] or "refused"
            detail = str(problem.get("detail") or problem.get("title") or "")
        except ValueError:
            code, detail = "", ""
        if code == "auth-unavailable" or r.status_code >= 500 or not code:
            log.warning("jp-auth answered %d (%s)", r.status_code, code or "not problem+json")
            raise AuthUnavailable(detail or "sign-in can't be checked right now")
        retry = r.headers.get("Retry-After")
        raise AuthRefused(code, detail, r.status_code, int(retry) if retry and retry.isdigit() else None)

    async def verify(self, token: str) -> Claims:
        """The token's claims, checked against jp-auth's keys. AuthRefused if it isn't good."""
        try:
            return await self.jwks.verify(token)
        except AuthError as exc:
            if exc.code == "auth-unavailable":
                raise AuthUnavailable(str(exc)) from None
            raise AuthRefused(exc.code, str(exc), 401) from None

    # ---- sessions ----
    async def sign_in(self, name: str, password: str) -> Tokens:
        d = await self._call("POST", "/sign-in", {"name": name, "password": password})
        return Tokens(d["refresh_token"], d["access_token"], int(d["expires_in"]), Account.of(d["account"]),
                      bool(d["password_reset_notice"]))

    async def refresh(self, refresh_token: str, project_id: Optional[str] = None) -> Tokens:
        """New tokens; the refresh token given is used up. With a project, the access token carries the role."""
        body = {"refresh_token": refresh_token, **({"project_id": project_id} if project_id else {})}
        d = await self._call("POST", "/token", body)
        return Tokens(d["refresh_token"], d["access_token"], int(d["expires_in"]))

    async def sign_out(self, refresh_token: str, all: bool = False) -> None:
        await self._call("POST", "/sign-out", {"refresh_token": refresh_token, "all": all})

    async def me(self, access: str) -> Account:
        return Account.of((await self._call("GET", "/me", token=access))["account"])

    async def change_password(self, access: str, old: str, new: str, keep: Optional[str] = None) -> None:
        body = {"old": old, "new": new, **({"refresh_token": keep} if keep else {})}
        await self._call("POST", "/me/password", body, access)

    # ---- accounts ----
    async def create_invite(self, access: str) -> Invite:
        d = await self._call("POST", "/invites", token=access)
        return Invite(d["id"], d["code"], datetime.fromisoformat(d["expires_at"]))

    async def create_account(self, code: str, name: str, password: str) -> Account:
        d = await self._call("POST", "/accounts", {"code": code, "name": name, "password": password})
        return Account.of(d["account"])

    async def accounts(self, access: str) -> List[Account]:
        return [Account.of(a) for a in (await self._call("GET", "/accounts", token=access))["accounts"]]

    async def update_account(self, access: str, account_id: str, *, disabled: Optional[bool] = None,
                             can_create_projects: Optional[bool] = None,
                             new_password: Optional[str] = None) -> Account:
        body = {k: v for k, v in (("disabled", disabled), ("can_create_projects", can_create_projects),
                                  ("new_password", new_password)) if v is not None}
        return Account.of((await self._call("PATCH", f"/accounts/{account_id}", body, access))["account"])

    # ---- projects ----
    async def projects(self, access: str) -> List[Project]:
        return [Project.of(p) for p in (await self._call("GET", "/projects", token=access))["projects"]]

    async def create_project(self, access: str, name: str) -> Project:
        return Project.of((await self._call("POST", "/projects", {"name": name}, access))["project"], "owner")

    async def rename_project(self, access: str, project_id: str, name: str) -> Project:
        d = await self._call("PATCH", f"/projects/{project_id}", {"name": name}, access)
        return Project.of(d["project"], "owner")

    async def delete_project(self, access: str, project_id: str) -> None:
        await self._call("DELETE", f"/projects/{project_id}", token=access)
