"""BFF: your password, and — for admins — the accounts, through jp-auth (N2_PLAN.md S-3, D-16).

(The theme is saved through ``Shell.set_theme``.) Accounts are jp-auth's: an admin invites someone
(the code is shown once), lists accounts, disables or enables one, resets a password, and allows
creating projects. jp-auth checks every call itself; the admin check here only avoids asking.
``ctx_for`` re-reads the account from jp-auth at most every 30 s, so ``cur.user.role`` is the role
now, not at sign-in.

Holds nothing between calls.
"""
from __future__ import annotations

from pytincture.dataclass import backend_for_frontend

MIN_PASSWORD, MAX_PASSWORD = 10, 256         # jp-auth's rule


def _refused(exc) -> dict:
    from services.jp_auth import AuthUnavailable

    if isinstance(exc, AuthUnavailable):
        return {"ok": False, "error": "Sign-in can't be reached right now.", "unavailable": True}
    detail = getattr(exc, "detail", "") or str(exc)
    return {"ok": False, "error": detail[:1].upper() + detail[1:] if detail else "jp-auth refused that."}


@backend_for_frontend
class Account:
    def __init__(self, _user: dict = None) -> None:
        self._user = _user or {}

    async def _cur(self):
        from pantheon_web.auth import ctx_for

        return await ctx_for(self._user)

    async def settings(self) -> dict:
        """Who is signed in, for the Settings screen."""
        cur = await self._cur()
        if cur is None:
            return {"ok": False, "error": "not signed in", "signed_out": True}
        return {"ok": True, "me": {"username": cur.user.username, "role": cur.user.role},
                "password": {"min": MIN_PASSWORD, "max": MAX_PASSWORD}}

    async def change_password(self, current: str, new: str) -> dict:
        from pantheon_web import auth
        from services.jp_auth import AuthRefused, AuthUnavailable

        cur = await self._cur()
        if cur is None:
            return {"ok": False, "error": "not signed in", "signed_out": True}
        if not MIN_PASSWORD <= len(new or "") <= MAX_PASSWORD:
            return {"ok": False, "error": f"A password is {MIN_PASSWORD}–{MAX_PASSWORD} characters."}
        try:
            token = await auth.access_token(cur.session)        # may refresh, which replaces the refresh token
            keep = await auth.refresh_token(cur.session)       # so this is read after: this browser stays signed in
            await auth.client().change_password(token, current or "", new, keep)
        except auth.SignedOut:
            return {"ok": False, "error": "not signed in", "signed_out": True}
        except AuthRefused as exc:
            if exc.code == "forbidden":
                return {"ok": False, "error": "The current password is wrong."}
            return _refused(exc)
        except AuthUnavailable as exc:
            return _refused(exc)
        return {"ok": True}

    # --- admin ---------------------------------------------------------------------
    async def _admin_call(self, fn: str, *args, **kw):
        """(result, None) or (None, the answer to send)."""
        from pantheon_web import auth
        from services.jp_auth import AuthRefused, AuthUnavailable

        cur = await self._cur()
        if cur is None:
            return None, {"ok": False, "error": "not signed in", "signed_out": True}
        if cur.user.role != "admin":
            return None, {"ok": False, "error": "Only an admin manages accounts."}
        try:
            return await getattr(auth.client(), fn)(await auth.access_token(cur.session), *args, **kw), None
        except auth.SignedOut:
            return None, {"ok": False, "error": "not signed in", "signed_out": True}
        except (AuthRefused, AuthUnavailable) as exc:
            return None, _refused(exc)

    async def users(self) -> dict:
        cur = await self._cur()
        got, err = await self._admin_call("accounts")
        if err:
            return err
        return {"ok": True, "me": cur.user.id, "users": [
            {"id": a.id, "name": a.name, "is_admin": a.is_admin, "can_create_projects": a.can_create_projects,
             "disabled": a.disabled} for a in got]}

    async def invite(self) -> dict:
        """A single-use code for a new account, valid 7 days. Shown once: jp-auth keeps only its hash."""
        got, err = await self._admin_call("create_invite")
        if err:
            return err
        return {"ok": True, "code": got.code, "expires_at": got.expires_at.isoformat()}

    async def set_disabled(self, account_id: str, disabled: bool) -> dict:
        _, err = await self._admin_call("update_account", account_id or "", disabled=bool(disabled))
        return err or {"ok": True}

    async def set_can_create_projects(self, account_id: str, allowed: bool) -> dict:
        _, err = await self._admin_call("update_account", account_id or "", can_create_projects=bool(allowed))
        await self._recheck_if_me(account_id)
        return err or {"ok": True}

    async def _recheck_if_me(self, account_id: str) -> None:
        """An admin who changed their own account sees it at once, not after the 30 s session check."""
        from pantheon_web import auth

        cur = await self._cur()
        if cur is not None and cur.user.id == account_id:
            auth._checked.pop(cur.session, None)

    async def reset_password(self, account_id: str, password: str) -> dict:
        if not MIN_PASSWORD <= len(password or "") <= MAX_PASSWORD:
            return {"ok": False, "error": f"A password is {MIN_PASSWORD}–{MAX_PASSWORD} characters."}
        _, err = await self._admin_call("update_account", account_id or "", new_password=password)
        return err or {"ok": True}
