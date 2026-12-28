"""npc_maker — the pytincture page (Ember's UX). Runs in the browser (Pyodide + wapyt).

The shell: the left rail (brand, tile nav, the project picker, theme swatches, account), the top bar (search,
backend status, + Create), hash routing between screens, the five colourways, and the mobile
drawer. Screens: the Cast (home), a profile, the Studio, Create with AI, Settings and the guide.

Conventions (shared with the Pytinc apps):
* BFF calls are ``await X().method()`` for async exports (no ``_async`` companion);
  every result is ``{"ok": ...}``.
* The UI is built in ``load_ui``, never ``__init__``.
* Import *names* from modules, never modules.
* DOM misses are ``JsNull``: falsy, but not ``None``.

The markup is hand-written (escaped) rather than wapyt widgets because Ember's look is the
point of the rewrite; wapyt supplies the context menu, toasts and dialogs.
"""
from __future__ import annotations

import js
from pyodide.ffi import create_proxy

from wapyt import CellConfig, LayoutConfig, MainWindow, message

from bff.shell import Shell
from ui.common import Listeners, attr, by_id, closest, esc, failed, sign_out, spawn, toast
from ui.creator import CreatorView
from ui.discover import DiscoverView
from ui.hub import HubView
from ui.portraits import PortraitStyleView, PresetLibraryView
from ui.settings import HelpView, SettingsView
from ui.studio import StudioView
from ui.tasks import TasksPanel

APP_ENTRYPOINT = "Pantheon"

TILES = [  # (route, label, icon)
    ("discover", "Cast", "mdi-account-group-outline"),   # the Cast screen, home
    ("create-ai", "Create with AI", "mdi-creation-outline"),
    ("portrait-style", "Portrait style", "mdi-palette-outline"),
    ("hub", "Hub", "mdi-bookshelf"),                      # content hubs: styles and characters to add
    ("settings", "Settings", "mdi-cog-outline"),
]
SCREENS = {
    "discover": DiscoverView, "create": StudioView, "settings": SettingsView,
    "character": DiscoverView,      # the Cast with a profile open: #/character/<id>
    "help": HelpView,
    "create-ai": CreatorView,       # Create with AI (#62): the list, or #/create-ai/<id>
    "portrait-style": PortraitStyleView,   # N3: the project's portrait templates, or #/portrait-style/<id>
    "hub": HubView,                 # jp-parent docs/spec-content-hub.md S-6: #/hub, or #/hub/character
    "portrait-presets": PresetLibraryView,  # the app-wide preset library, for admins (PRESETS_PLAN.md S-4)
}
# Routes that light up a tile other than their own name.
TILE_OF = {"character": "discover", "help": "settings", "create": "discover", "portrait-presets": "settings"}
THEMES = [("bone", "Bone", "#f5f1e8"), ("ember", "Ember", "#e8a33d"), ("moss", "Moss", "#9ec978"),
          ("dusk", "Dusk", "#b79df0"), ("harbor", "Harbor", "#7fb4d8")]
PROJECT_KEY = "npc_maker.project"   # per tab (sessionStorage): which project this tab shows
THEME_KEY = "pantheon.theme"     # per-browser cache only, to paint the right colours before
                                 # the account's own setting arrives; the account is the truth.
STATUS_MS = 30_000

_KEEP: list = []


def _proxy(fn):
    p = create_proxy(fn)
    _KEEP.append(p)            # held for the page's lifetime (timers)
    return p


def _session_get(key: str) -> str:
    try:
        return str(js.window.sessionStorage.getItem(key) or "")
    except Exception:  # noqa: BLE001
        return ""


def _session_set(key: str, value: str) -> None:
    try:
        js.window.sessionStorage.setItem(key, value)
    except Exception:  # noqa: BLE001
        pass


def _local_get(key: str) -> str:
    try:
        return str(js.window.localStorage.getItem(key) or "")
    except Exception:  # noqa: BLE001 - private windows can refuse storage
        return ""


def _local_set(key: str, value: str) -> None:
    try:
        js.window.localStorage.setItem(key, value)
    except Exception:  # noqa: BLE001
        pass


class Pantheon(MainWindow):
    layout_config = LayoutConfig(rows=[CellConfig(id="app", grow=1)])

    # --- construction ------------------------------------------------------------
    def load_ui(self):
        self.shell: dict = {}
        self.project_id = _session_get(PROJECT_KEY)   # "" until the shell says which
        self.screen = None
        self.route = ("", "")
        self._leave_ok = False              # the GM said yes to leaving unsaved work (STYLE_MAKER_PLAN.md S-4)
        self.tasks = TasksPanel(self)       # BORDERS_AND_TASKS_PLAN.md S-5
        self.query = ""
        self.listeners = Listeners()
        self._load_css()
        self.set_theme("dark")
        self.apply_theme(_local_get(THEME_KEY) or "bone")
        js.document.title = "npc_maker"

        self.attach_html("app", self._skeleton())
        root = by_id("pt-app")
        self.listeners.on(root, "click", self._on_click)
        self.listeners.on(by_id("pt-q"), "keydown", self._on_search_key)
        self.listeners.on(by_id("pt-q"), "input", self._on_search_input)
        self.listeners.on(root, "change", self._on_change)
        self.listeners.on(js.window, "hashchange", lambda _e: self._route())

        if self.project_id:
            self._route()
            spawn(self.refresh(), "shell")
        else:
            # A new tab doesn't know its project yet, and the screens ask for NPCs by project:
            # learn it from the shell first (a link to #/create/<id> opened in a new tab).
            spawn(self._first_load(), "shell")
        spawn(self.refresh_status(), "status")
        js.setInterval(_proxy(lambda *_: spawn(self.refresh_status(), "status")), STATUS_MS)

    def _load_css(self) -> None:
        if by_id("pt-css"):
            return
        link = js.document.createElement("link")
        link.id = "pt-css"
        link.rel = "stylesheet"
        link.href = "/pstatic/pantheon.css"
        js.document.head.appendChild(link)

    def _skeleton(self) -> str:
        tiles = "".join(
            f'<a class="pt-tile{" pt-write" if r == "create-ai" else ""}" href="#/{r}" data-tile="{r}">'
            f'<i class="mdi {i}"></i><span>{esc(label)}</span></a>'
            for r, label, i in TILES)
        swatches = "".join(
            f'<button class="pt-swatch" data-theme="{t}" title="{esc(label)}"><i style="background:{dot}"></i></button>'
            for t, label, dot in THEMES)
        return (
            '<div class="pt-app" id="pt-app">'
            '<aside class="pt-side" id="pt-side">'
            '<a class="pt-brand" href="#/discover"><span class="pt-logo">N</span>'
            '<span><b>npc_maker</b><small>a cast for every table</small></span></a>'
            f'<nav class="pt-nav">{tiles}</nav>'
            '<div class="pt-side-scroll" id="pt-side-scroll"></div>'
            '<div class="pt-side-foot">'
            f'<div class="pt-themes"><span id="pt-theme-name">BONE</span>{swatches}</div>'
            '<div class="pt-me"><i class="mdi mdi-account-circle-outline"></i>'
            '<span class="pt-flex"><b id="pt-user">…</b> <span id="pt-role"></span></span>'
            '<button class="pt-btn ghost small" id="pt-signout">Sign out</button></div>'
            '</div>'
            '</aside>'
            '<div class="pt-veil" id="pt-veil"></div>'
            '<main class="pt-main">'
            '<header class="pt-top">'
            '<button class="pt-ibtn pt-burger" id="pt-burger" title="Menu"><i class="mdi mdi-menu"></i></button>'
            '<label class="pt-search"><i class="mdi mdi-magnify"></i>'
            '<input id="pt-q" type="search" autocomplete="off" placeholder="Search the cast, tags…"></label>'
            '<span class="pt-spacer"></span>'
            + self.tasks.button() +
            '<span class="pt-status" id="pt-status" title="Backends">'
            '<span class="pt-dot" id="pt-dot-k"></span>'
            '<span class="pt-status-txt" id="pt-status-txt">checking…</span></span>'
            '<a class="pt-btn primary pt-write" href="#/create"><i class="mdi mdi-plus"></i>'
            '<span class="pt-create-txt">New NPC</span></a>'
            '</header>'
            '<div class="pt-view" id="pt-view"></div>'
            + self.tasks.shell() +
            '</main>'
            '</div>')

    # --- theme -------------------------------------------------------------------
    def apply_theme(self, theme: str) -> None:
        names = {t: label for t, label, _ in THEMES}
        theme = theme if theme in names else "bone"
        js.document.documentElement.setAttribute("data-ptheme", theme)
        _local_set(THEME_KEY, theme)
        label = by_id("pt-theme-name")
        if label:
            label.textContent = names[theme].upper()
        for el in js.document.querySelectorAll(".pt-swatch"):
            el.classList.toggle("on", attr(el, "data-theme") == theme)

    async def _set_theme(self, theme: str) -> None:
        self.apply_theme(theme)
        r = await Shell().set_theme(theme)
        failed(r, "save the theme")

    # --- routing -------------------------------------------------------------------
    def go(self, route: str) -> None:
        js.window.location.hash = f"#/{route}"

    def _route(self) -> None:
        raw = str(js.window.location.hash or "").lstrip("#").strip("/")
        name, _, arg = raw.partition("/")
        if name not in SCREENS:
            name, arg = "discover", ""
        js.document.getElementById("pt-app").classList.remove("drawer")
        if (name, arg) == self.route and self.screen is not None:
            return
        # Discover <-> a profile on it: open/close the modal in place, so the grid (and
        # its scroll position) survives instead of being rebuilt under the modal.
        if (name in ("discover", "character") and self.route[0] in ("discover", "character")
                and isinstance(self.screen, DiscoverView)):
            self.route = (name, arg)
            if name == "character" and arg:
                self.screen.open_profile(arg)
            elif self.screen.modal is not None:
                self.screen.modal.close()
            return
        unsaved = getattr(self.screen, "unsaved", None)
        if unsaved is not None and not self._leave_ok and unsaved():
            # Back to where we were (that hashchange finds the same route and stops), then ask.
            js.window.location.hash = "#/" + "/".join(p for p in self.route if p)
            spawn(self._ask_leave(raw), "leave unsaved")
            return
        self._leave_ok = False
        if self.screen is not None:
            try:
                self.screen.unmount()
            except Exception:  # noqa: BLE001
                js.console.error(f"[pantheon] unmount {self.route[0]} failed")
        self.route = (name, arg)
        view = by_id("pt-view")
        view.innerHTML = ""
        view.scrollTop = 0
        host = js.document.createElement("div")
        view.appendChild(host)
        self.screen = SCREENS[name](self, arg)
        self.screen.mount(host)
        for el in js.document.querySelectorAll(".pt-tile"):
            el.classList.toggle("on", attr(el, "data-tile") == TILE_OF.get(name, name))

    async def _ask_leave(self, target: str) -> None:
        if await message.confirm("You have an unsaved portrait style. Leave it?", title="Leave without saving",
                                 ok_text="Leave", danger=True):
            self._leave_ok = True
            js.window.location.hash = f"#/{target}"

    async def _first_load(self) -> None:
        await self.refresh()
        self._route()

    # --- data ----------------------------------------------------------------------
    async def refresh(self, project_id: str = "") -> None:
        r = await Shell().shell(project_id or self.project_id)
        if failed(r, "load your cast"):
            return
        self.shell = r
        # What this person's role in the project lets them change (N2_PLAN.md S-4): write controls
        # carry .pt-write and are hidden when it can't. The server refuses them anyway.
        role = (r.get("project") or {}).get("role")
        js.document.body.setAttribute("data-write", "1" if role in ("owner", "editor") else "0")
        if r.get("project"):
            self.project_id = r["project"]["id"]
            _session_set(PROJECT_KEY, self.project_id)
            self.tasks.kick()                # the badge, and any of this browser's jobs still running
        elif r.get("unavailable"):
            toast(f"Your cast can't be reached: {r.get('error')}", "error", 7000)
        self.apply_theme(r.get("theme") or "bone")
        self._render_rail()
        if self.screen is not None and hasattr(self.screen, "on_shell"):
            self.screen.on_shell(r)

    async def refresh_status(self) -> None:
        r = await Shell().status()
        if not isinstance(r, dict) or not r.get("ok"):
            return
        k = r.get("kobold") or {}
        by_id("pt-dot-k").className = "pt-dot " + ("on" if k.get("online") else "off")
        if k.get("online"):
            model = str(k.get("model") or "").split("/", 1)[-1]
            text = model[:28] + ("…" if len(model) > 28 else "")
        else:
            text = "KoboldCPP offline"
        by_id("pt-status-txt").textContent = text
        by_id("pt-status").title = (
            f"KoboldCPP: {'up · ' + str(k.get('model')) if k.get('online') else 'offline'}")

    # --- rail ----------------------------------------------------------------------
    def _render_rail(self) -> None:
        s = self.shell
        current = s.get("project") or {}
        me = s.get("me") or {}
        opts = "".join(
            f'<option value="{esc(p["id"])}"{" selected" if p["id"] == current.get("id") else ""}>'
            f'{esc(p["name"])} ({p.get("npcs", 0)}){"" if p.get("role") == "owner" else " · " + esc(p.get("role") or "")}'
            '</option>' for p in s.get("projects") or [])
        by_id("pt-side-scroll").innerHTML = (
            '<h4>Project</h4><div class="pt-proj">'
            + (f'<select id="pt-project" title="The project whose cast you see">{opts}</select>' if opts else
               '<span class="pt-dim">None yet</span>' if s.get("no_project") else
               '<span class="pt-dim">Not available</span>')
            + ('<button class="pt-ibtn sm" data-pact="new" title="New project"><i class="mdi mdi-plus"></i></button>'
               if me.get("can_create_projects") else "")
            + ('<button class="pt-ibtn sm" data-pact="rename" title="Rename this project">'
               '<i class="mdi mdi-pencil-outline"></i></button>'
               '<button class="pt-ibtn sm" data-pact="delete" title="Delete this project">'
               '<i class="mdi mdi-delete-outline"></i></button>' if current.get("role") == "owner" else "")
            + '</div>')
        by_id("pt-user").textContent = me.get("username", "")
        by_id("pt-role").textContent = "· admin" if me.get("role") == "admin" else ""

    # --- events --------------------------------------------------------------------
    def _on_click(self, ev) -> None:
        app = by_id("pt-app")
        if self.tasks.on_click(ev):
            return
        if closest(ev, "#pt-burger"):
            app.classList.toggle("drawer")
            return
        if closest(ev, "#pt-veil"):
            app.classList.remove("drawer")
            return
        pact = closest(ev, "[data-pact]")
        if pact:
            spawn(self._project_action(attr(pact, "data-pact")), "project")
            return
        swatch = closest(ev, "[data-theme]")
        if swatch:
            spawn(self._set_theme(attr(swatch, "data-theme")), "theme")
            return
        if closest(ev, "#pt-signout"):
            spawn(sign_out(), "sign out")
            return
        if closest(ev, "a[href^='#']"):
            app.classList.remove("drawer")      # every navigation closes the drawer

    # --- projects --------------------------------------------------------------
    def _on_change(self, ev) -> None:
        if str(getattr(ev.target, "id", "")) == "pt-project":
            spawn(self.switch_project(str(ev.target.value)), "switch project")

    async def switch_project(self, project_id: str) -> None:
        self.query = ""
        by_id("pt-q").value = ""
        await self.refresh(project_id)
        if self.route[0] != "discover":
            self.go("discover")

    async def _project_action(self, which: str) -> None:
        current = self.shell.get("project") or {}
        if which == "new":
            name = await message.prompt("Name the new project:", title="New project", value="")
            if not name or not name.strip():
                return
            r = await Shell().create_project(name.strip())
            if failed(r, "make the project"):
                return
            toast(f"{r['data']['name']} made.", "success")
            await self.switch_project(r["data"]["id"])
        elif which == "rename" and current:
            name = await message.prompt("Rename the project:", title="Rename project", value=current["name"])
            if not name or not name.strip() or name.strip() == current["name"]:
                return
            r = await Shell().rename_project(current["id"], name.strip())
            if not failed(r, "rename the project"):
                await self.refresh()
        elif which == "delete" and current:
            n = int(current.get("npcs") or 0)
            what = (f"and its {n} NPCs" if n > 1 else "and its one NPC" if n == 1 else "(it has no NPCs)")
            if not await message.confirm(f"Delete {current['name']} {what}? This can't be undone.",
                                         title="Delete project", ok_text="Delete", danger=True):
                return
            r = await Shell().delete_project(current["id"])
            if failed(r, "delete the project"):
                return
            toast(f"{current['name']} deleted.", "success")
            self.project_id = ""
            _session_set(PROJECT_KEY, "")
            await self.switch_project("")

    def _on_search_input(self, _ev) -> None:
        self.query = str(by_id("pt-q").value or "")
        if self.screen is not None and hasattr(self.screen, "on_query"):
            self.screen.on_query(self.query)

    def _on_search_key(self, ev) -> None:
        if ev.key == "Enter" and self.route[0] not in ("discover", "character"):
            # The grid on Discover is what filters; from anywhere else, go there.
            self.go("discover")
        elif ev.key == "Escape":
            by_id("pt-q").value = ""
            self._on_search_input(ev)
