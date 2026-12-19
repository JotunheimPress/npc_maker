"""Settings: your account and password, and — for admins — Accounts (through jp-auth, N2_PLAN.md
D-16). Also the in-app Guide.

(The theme is the swatches in the rail.)
"""
from __future__ import annotations

import js

from wapyt import message

from bff.account import Account
from ui.common import Listeners, attr, by_id, closest, esc, failed, spawn, toast


class SettingsView:
    def __init__(self, app, arg: str = "") -> None:
        self.app = app
        self.root = None
        self.data: dict = {}
        self.users: dict = {}
        self.listeners = Listeners()

    def mount(self, root) -> None:
        self.root = root
        root.innerHTML = '<div class="pt-chat-loading"><span class="pt-spin"></span></div>'
        self.listeners.on(root, "click", self._on_click)
        spawn(self.load(), "settings")

    def unmount(self) -> None:
        self.listeners.clear()
        self.root = None

    async def load(self) -> None:
        r = await Account().settings()
        if self.root is None or failed(r, "load your settings"):
            return
        self.data = r
        self.render()
        if r["me"]["role"] == "admin":
            await self.load_users()

    def _min(self) -> int:
        return int((self.data.get("password") or {}).get("min") or 10)

    def render(self) -> None:
        me = self.data["me"]
        self.root.innerHTML = (
            '<div class="pt-page pt-settings"><div class="pt-studio-head"><div><div class="pt-kicker">npc_maker</div>'
            '<h1 class="pt-h1">Settings</h1></div>'
            '<div class="pt-studio-headbtns"><a class="pt-btn" href="#/help"><i class="mdi mdi-book-open-variant"></i>Guide</a></div></div>'
            '<section class="pt-sec" id="set-account"><h2>Account</h2>'
            f'<p>Signed in as <b>{esc(me["username"])}</b>{" · admin" if me["role"] == "admin" else ""}. '
            'Your account is the JotunheimPress sign-in, shared with the other tools.</p>'
            '<div class="pt-row3">'
            '<label class="pt-setting"><span><b>Current password</b></span><input type="password" id="pw-cur" autocomplete="current-password"></label>'
            f'<label class="pt-setting"><span><b>New password</b> <small>at least {self._min()} characters</small></span>'
            '<input type="password" id="pw-new" autocomplete="new-password"></label>'
            '<label class="pt-setting"><span>&nbsp;</span><button class="pt-btn" data-act="password">Change password</button></label>'
            '</div></section>'
            + ('<section class="pt-sec" id="set-users"><h2>Accounts <small>who can sign in</small></h2>'
               '<p class="pt-dim">Someone new gets an invite code from you and makes their own account with it on '
               'the sign-in page. Who works on which project is set per project.</p>'
               '<div id="set-invite"></div>'
               '<button class="pt-btn" data-act="invite"><i class="mdi mdi-email-plus-outline"></i>Invite someone</button>'
               '<div id="set-users-list"><span class="pt-spin small"></span></div></section>'
               '<section class="pt-sec" id="set-presets"><h2>Portrait presets <small>for every project</small></h2>'
               '<p class="pt-dim">The portrait styles every project can choose from or copy. FLUX.2 and SDXL '
               'come with the app; FLUX.2 draws with SDXL when its model isn\'t installed.</p>'
               '<a class="pt-btn" href="#/portrait-presets"><i class="mdi mdi-palette-outline"></i>'
               'Portrait presets</a></section>'
               if me["role"] == "admin" else "")
            + '</div>')

    async def load_users(self) -> None:
        r = await Account().users()
        box = by_id("set-users-list")
        if not box or failed(r, "list accounts"):
            return
        self.users = r
        rows = []
        for u in r.get("users") or []:
            me = u["id"] == r.get("me")
            uid, name = esc(u["id"]), esc(u["name"])
            tags = ('<span class="pt-tag">admin</span>' if u["is_admin"] else "") + \
                   ('<span class="pt-tag danger">disabled</span>' if u["disabled"] else "")
            rows.append(
                f'<div class="pt-urow" data-uid="{uid}"><i class="mdi mdi-account-circle-outline"></i><b>{name}</b>{tags}'
                f'{"<span class=pt-dim>you</span>" if me else ""}<span class="pt-flex"></span>'
                + (f'<label class="pt-check"><input type="checkbox" data-create="{uid}"'
                   f'{" checked" if u["can_create_projects"] else ""}> can create projects</label>')
                + f'<button class="pt-btn small" data-reset="{uid}" data-name="{name}">Reset password</button>'
                + ("" if me else
                   f'<button class="pt-btn small{"" if u["disabled"] else " danger"}" data-able="{uid}" '
                   f'data-name="{name}" data-to="{"on" if u["disabled"] else "off"}">'
                   f'{"Enable" if u["disabled"] else "Disable"}</button>')
                + '</div>')
        box.innerHTML = "".join(rows)

    def _on_click(self, ev) -> None:
        act = closest(ev, "[data-act]")
        if act:
            which = attr(act, "data-act")
            if which == "password":
                spawn(self._password(), "password")
            elif which == "invite":
                spawn(self._invite(), "invite")
            elif which == "copy-code":
                js.navigator.clipboard.writeText(attr(act, "data-code"))
                toast("Code copied.", "success")
            return
        create = closest(ev, "[data-create]")
        if create:
            spawn(self._can_create(attr(create, "data-create"), bool(create.checked)), "can create projects")
            return
        reset = closest(ev, "[data-reset]")
        if reset:
            spawn(self._reset(attr(reset, "data-reset"), attr(reset, "data-name")), "reset password")
            return
        able = closest(ev, "[data-able]")
        if able:
            spawn(self._able(attr(able, "data-able"), attr(able, "data-name"), attr(able, "data-to") == "on"),
                  "enable or disable")

    async def _password(self) -> None:
        cur, new = str(by_id("pw-cur").value), str(by_id("pw-new").value)
        if len(new) < self._min():
            toast(f"The new password needs at least {self._min()} characters.", "warning")
            return
        r = await Account().change_password(cur, new)
        if failed(r, "change the password"):
            return
        by_id("pw-cur").value = ""
        by_id("pw-new").value = ""
        toast("Password changed. Your other sign-ins have ended.", "success")

    async def _invite(self) -> None:
        r = await Account().invite()
        box = by_id("set-invite")
        if not box or failed(r, "make an invite"):
            return
        code = esc(r["code"])
        box.innerHTML = (
            '<div class="pt-invite"><p>Give this code to the person you invite. It works once, for 7 days, '
            'and won\'t be shown again.</p>'
            f'<code class="pt-code">{code}</code>'
            f'<button class="pt-btn small" data-act="copy-code" data-code="{code}">'
            '<i class="mdi mdi-content-copy"></i>Copy</button></div>')

    async def _can_create(self, uid: str, allowed: bool) -> None:
        r = await Account().set_can_create_projects(uid, allowed)
        if failed(r, "change that"):
            await self.load_users()
            return
        toast("They can create projects now." if allowed else "They can no longer create projects.", "success")

    async def _reset(self, uid: str, name: str) -> None:
        pw = await message.prompt(f"New password for {name} (at least {self._min()} characters). "
                                  "Their sign-ins end, and they are told it was reset.",
                                  title="Reset password", password=True)
        if not pw:
            return
        r = await Account().reset_password(uid, pw)
        if not failed(r, "reset the password"):
            toast(f"{name}'s password was reset.", "success")

    async def _able(self, uid: str, name: str, enable: bool) -> None:
        if not enable and not await message.confirm(
                f"Disable {name}? They are signed out everywhere and can't sign in until enabled again. "
                "Nothing of theirs is deleted.", title="Disable account", ok_text="Disable", danger=True):
            return
        r = await Account().set_disabled(uid, not enable)
        if not failed(r, "change the account"):
            toast(f"{name} {'enabled' if enable else 'disabled'}.", "success")
            await self.load_users()


class HelpView:
    """The guide (pantheon_web/assets/help.html, served at /pmedia/help.html)."""

    def __init__(self, app, arg: str = "") -> None:
        self.app = app
        self.root = None
        self.listeners = Listeners()

    def mount(self, root) -> None:
        self.root = root
        root.innerHTML = '<div class="pt-page pt-help"><div class="pt-kicker">guide</div><div id="help-body">…</div></div>'
        self.listeners.on(root, "click", self._on_click)
        from ui.common import spawn as _spawn

        _spawn(self.load(), "help")

    def unmount(self) -> None:
        self.listeners.clear()
        self.root = None

    async def load(self) -> None:
        resp = await js.fetch("/pmedia/help.html", js.JSON.parse('{"credentials":"same-origin"}'))
        if self.root is None:
            return
        # Our own page from our own template — trusted markup, not user content.
        by_id("help-body").innerHTML = str(await resp.text()) if resp.ok else "The guide could not be loaded."

    def _on_click(self, ev) -> None:
        btn = closest(ev, ".help-copy")
        if not btn:
            return
        pre = btn.closest(".help-example").querySelector("pre")
        js.navigator.clipboard.writeText(pre.textContent)
        btn.textContent = "Copied ✓"
