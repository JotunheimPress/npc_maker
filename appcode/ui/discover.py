"""Cast — the home screen: a short hero and the 3:4 portrait grid of your cast, filtered by
tag and by the top bar's search (name, tagline, tags).

Clicking a card opens its profile (ui/profile.py); the corner pill, **Edit →**, opens it in
the Studio. ``#/character/<id>`` opens a profile directly.
"""
from __future__ import annotations

import random

import js

from ui.common import Listeners, attr, closest, esc, portrait_url
from ui.profile import ProfileModal


def _card_html(project_id: str, c: dict) -> str:
    art = (f'<img src="{esc(portrait_url(project_id, c["id"], c.get("updated_at", "")))}" alt="" loading="lazy">'
           if c.get("has_portrait") else
           f'<span class="pt-card-letter">{esc((c["name"] or "?")[:1].upper())}</span>')
    meta = "".join(f'<span class="pt-tag">{esc(t)}</span>' for t in (c.get("tags") or [])[:2])
    return (
        f'<article class="pt-card" data-open="{esc(c["id"])}" tabindex="0" '
        f'aria-label="{esc(c["name"])}">'
        f'<div class="pt-card-art">{art}</div>'
        f'<a class="pt-card-pill pt-write" href="#/create/{esc(c["id"])}">Edit →</a>'
        '<div class="pt-card-foot">'
        f'<b>{esc(c["name"])}</b>'
        f'<span class="pt-card-tag">{esc(c.get("tagline") or "")}</span>'
        f'<span class="pt-card-meta">{meta}</span></div></article>')


IMPORT_BTN = ('<label class="pt-btn pt-write" data-act="import-cast"><i class="mdi mdi-folder-zip-outline"></i>Import cast…<input type="file" id="dc-import" accept=".zip,application/zip" hidden></label>')


class DiscoverView:
    def __init__(self, app, arg: str = "") -> None:
        self.app = app
        self.open_id = arg
        self.tag = ""
        self.archived: list | None = None      # the Archived pill's list, while it is shown
        self.listeners = Listeners()
        self.root = None
        self.modal = None

    # --- mount -----------------------------------------------------------------
    def mount(self, root) -> None:
        self.root = root
        self.listeners.on(root, "click", self._on_click)
        self.listeners.on(root, "keydown", self._on_key)
        self.listeners.on(root, "change", self._on_change)
        self.render()
        if self.open_id and self.app.shell:
            self.open_profile(self.open_id)

    def unmount(self) -> None:
        self.listeners.clear()
        if self.modal is not None:
            self.modal.close()

    def on_shell(self, _data) -> None:
        self.render()
        if self.open_id and self.modal is None:
            self.open_profile(self.open_id)

    def on_query(self, _query: str) -> None:
        self._render_grid()

    # --- render ----------------------------------------------------------------
    def render(self) -> None:
        shell = self.app.shell or {}
        chars = shell.get("characters") or []
        if not shell:
            self.root.innerHTML = '<div class="pt-page"><div class="pt-skel-hero"></div></div>'
            return
        if shell.get("no_project"):
            self.root.innerHTML = (
                '<div class="pt-page"><div class="pt-empty"><div class="pt-empty-ico">'
                '<i class="mdi mdi-account-group-outline"></i></div>'
                "You aren't in any project yet. Ask a project's owner to add you, or an admin to let "
                'you create projects.</div></div>')
            return
        if not shell.get("project"):
            # The database is down (or the project list couldn't be read): say so; nothing is lost.
            self.root.innerHTML = (
                '<div class="pt-page"><div class="pt-empty"><div class="pt-empty-ico">'
                '<i class="mdi mdi-database-alert-outline"></i></div>'
                f'Your cast can\'t be reached right now: {esc(shell.get("error") or "the database is down")}. '
                'Nothing is lost; try again in a moment.'
                '<div><button class="pt-btn" data-act="retry">Try again</button></div></div></div>')
            return
        archived_n = int((shell.get("project") or {}).get("archived") or 0)
        archived_pill = (f'<button class="pt-pill{" on" if self.archived is not None else ""}" data-act="archived">'
                         f'<i class="mdi mdi-archive-outline"></i> Archived ({archived_n})</button>' if archived_n else "")
        if not chars and self.archived is None:
            self.root.innerHTML = (
                '<div class="pt-page"><section class="pt-hero">'
                '<div class="pt-kicker">This cast is empty</div>'
                '<h1 class="pt-h1 big">Make someone. <em>Your table will meet them.</em></h1>'
                '<p class="pt-lead">Write an NPC in the Studio, let the AI interview you for one, or '
                'import a V2/V3 card from SillyTavern or Chub.</p>'
                '<div class="pt-hero-btns"><a class="pt-btn primary pt-write" href="#/create">'
                '<i class="mdi mdi-plus"></i>New NPC</a>'
                '<a class="pt-btn pt-write" href="#/create-ai"><i class="mdi mdi-creation-outline"></i>Create with AI</a>'
                + IMPORT_BTN +
                f'</div>{f"<div class=pt-pills>{archived_pill}</div>" if archived_pill else ""}</section></div>')
            return
        tags: dict[str, int] = {}
        for c in chars:
            for t in c.get("tags") or []:
                tags[t] = tags.get(t, 0) + 1
        top_tags = sorted(tags, key=lambda t: (-tags[t], t.lower()))[:12]
        pills = "".join(
            f'<button class="pt-pill{" on" if self.tag == t else ""}" data-tag="{esc(t)}">{esc(t or "All tags")}</button>'
            for t in ["", *top_tags]) + archived_pill
        self.root.innerHTML = (
            '<div class="pt-page">'
            '<section class="pt-hero">'
            '<div class="pt-kicker">npcs · secrets · people they know</div>'
            '<h1 class="pt-h1 big">Your cast. <em>Ready for the table.</em></h1>'
            '<p class="pt-lead">Every NPC your game needs: how they look and talk, what they want, '
            'what only you know about them, and who they know. Export them as character cards.</p>'
            '<div class="pt-hero-btns">'
            '<a class="pt-btn primary pt-write" href="#/create"><i class="mdi mdi-plus"></i>New NPC</a>'
            '<a class="pt-btn pt-write" href="#/create-ai"><i class="mdi mdi-creation-outline"></i>Create with AI</a>'
            '<button class="pt-btn" data-act="surprise"><i class="mdi mdi-shuffle-variant"></i>Surprise me</button>'
            '<button class="pt-btn" data-act="export-cast"><i class="mdi mdi-download-outline"></i>Export cast…</button>'
            + IMPORT_BTN +
            '</div><div id="dc-io"></div></section>'
            '<div class="pt-section-h" id="dc-cast"><h2>Cast</h2>'
            '<span id="dc-count"></span></div>'
            f'<div class="pt-pills">{pills}</div>'
            '<div class="pt-grid" id="dc-grid"></div>'
            '</div>')
        self._render_grid()

    def _render_grid(self) -> None:
        grid = self.root.querySelector("#dc-grid") if self.root else None
        if not grid:
            return
        if self.archived is not None:
            count = self.root.querySelector("#dc-count")
            if count:
                count.textContent = f"{len(self.archived)} archived"
            grid.innerHTML = "".join(
                f'<div class="pt-arch"><b>{esc(c["name"])}</b>'
                '<span class="pt-dim">archived by a tool using the API; out of the cast until restored</span>'
                f'<button class="pt-btn small pt-write" data-restore="{esc(c["id"])}" data-name="{esc(c["name"])}">'
                '<i class="mdi mdi-archive-arrow-up-outline"></i>Restore</button></div>' for c in self.archived
            ) or '<div class="pt-empty" style="grid-column:1/-1">Nothing is archived.</div>'
            return
        chars = (self.app.shell or {}).get("characters") or []
        q = (self.app.query or "").strip().lower()

        def match(c: dict) -> bool:
            if self.tag and self.tag not in (c.get("tags") or []):
                return False
            if not q:
                return True
            hay = " ".join([c["name"], c.get("tagline") or "", *(c.get("tags") or [])]).lower()
            return all(word in hay for word in q.split())

        shown = [c for c in chars if match(c)]
        count = self.root.querySelector("#dc-count")
        if count:
            count.textContent = (f"{len(shown)} of {len(chars)}" if len(shown) != len(chars)
                                 else f"{len(chars)} NPC{'s' if len(chars) != 1 else ''}")
        grid.innerHTML = "".join(_card_html(self.app.project_id, c) for c in shown) or (
            '<div class="pt-empty" style="grid-column:1/-1">'
            '<div class="pt-empty-ico"><i class="mdi mdi-magnify"></i></div>'
            'No one matches. Try another tag or search — or <a href="#/create">make someone</a>.</div>')

    async def _show_archived(self) -> None:
        from bff.library import Library
        from ui.common import failed
        r = await Library().archived(self.app.project_id)
        if self.root is None or failed(r, "list the archived NPCs"):
            return
        self.archived = r["characters"]
        self.render()

    async def _restore(self, card_id: str, name: str) -> None:
        from bff.library import Library
        from ui.common import failed, toast
        r = await Library().restore(self.app.project_id, card_id)
        if failed(r, f"restore {name}"):
            return
        toast(f"{name} is back in the cast.", "success")
        self.archived = None
        await self.app.refresh()

    # --- cast export and import (N3 S-6) -----------------------------------------------
    def _export_panel(self) -> None:
        box = self.root.querySelector("#dc-io")
        if box is None:
            return
        chars = sorted((self.app.shell or {}).get("characters") or [], key=lambda c: c["name"].lower())
        role = ((self.app.shell or {}).get("project") or {}).get("role")
        rows = "".join(f'<label class="pt-cast-row"><input type="checkbox" data-exp="{esc(c["id"])}" checked>'
                       f'{esc(c["name"])}</label>' for c in chars)
        secrets = ('<label class="pt-cast-row"><input type="checkbox" id="dc-exp-secrets"> Include secrets and '
                   'hidden lore <span class="pt-dim">(only for people you trust with them)</span></label>'
                   if role in ("owner", "editor") else "")
        box.innerHTML = (
            '<div class="pt-cast"><h3 class="pt-sub">Export cast</h3>'
            '<p class="pt-dim">A zip of character cards with their portraits, for another project or another '
            'npc_maker. Without secrets unless you tick it.</p>'
            '<div class="pt-cast-btns"><button class="pt-btn small ghost" data-act="exp-all">All</button>'
            '<button class="pt-btn small ghost" data-act="exp-none">None</button></div>'
            f'<div class="pt-cast-list pt-exp-list">{rows}</div>{secrets}'
            '<div class="pt-cast-btns"><button class="pt-btn primary" data-act="exp-go">'
            '<i class="mdi mdi-download-outline"></i>Download</button>'
            '<button class="pt-btn ghost" data-act="exp-close">Close</button></div></div>')

    def _export_go(self) -> None:
        from ui.common import toast
        boxes = list(self.root.querySelectorAll("[data-exp]"))
        ids = [attr(b, "data-exp") for b in boxes if b.checked]
        if not ids:
            toast("Tick at least one NPC.", "info")
            return
        sec = self.root.querySelector("#dc-exp-secrets")
        skip = [attr(b, "data-exp") for b in boxes if not b.checked]
        # The shorter list goes in the address: a few hundred ids would be too long for it.
        pick = ("" if not skip else "ids=" + js.encodeURIComponent(",".join(ids)) + "&" if len(ids) <= len(skip)
                else "skip=" + js.encodeURIComponent(",".join(skip)) + "&")
        q = pick + f"secrets={1 if sec is not None and sec.checked else 0}"
        a = js.document.createElement("a")
        a.href = f"/pmedia/p/{js.encodeURIComponent(self.app.project_id)}/cast.zip?{q}"
        a.download = "cast.zip"
        js.document.body.appendChild(a)
        a.click()
        a.remove()
        toast(f"Exporting {len(ids)} NPC{'s' if len(ids) != 1 else ''}.", "success")

    async def _import(self, file) -> None:
        from ui.common import post, toast, upload_parts
        box = self.root.querySelector("#dc-io")
        if box is not None:
            box.innerHTML = '<div class="pt-cast"><span class="pt-spin"></span> <span id="dc-io-st">Uploading…</span></div>'
        base = f"/pmedia/p/{js.encodeURIComponent(self.app.project_id)}/imports"
        status = self.root.querySelector("#dc-io-st") or js.document.createElement("span")
        upload = await upload_parts(base, file, status)
        if upload:
            status.textContent = "Reading the cards…"
            r = await post(f"{base}/{upload}/finish")
            if r.get("_error") or not r.get("ok"):
                toast(f"Import failed: {r.get('_error') or r.get('error')}", "error", 8000)
            else:
                n = len(r["added"])
                renamed = "; ".join(f'{x["from"]} is {x["to"]}' for x in r["renamed"])
                toast(f"{n} NPC{'s' if n != 1 else ''} imported." + (f" Already here, so renamed: {renamed}." if renamed else ""),
                      "success", 8000)
                await self.app.refresh()
                return
        if self.root is not None and self.root.querySelector("#dc-io") is not None:
            self.root.querySelector("#dc-io").innerHTML = ""

    def _on_change(self, ev) -> None:
        el = ev.target
        if attr(el, "id") == "dc-import" and el.files.length:
            from ui.common import spawn
            f = el.files.item(0)
            el.value = ""
            spawn(self._import(f), "import cast")

    # --- events ----------------------------------------------------------------
    def _on_click(self, ev) -> None:
        if closest(ev, ".pt-card-pill"):
            ev.stopPropagation()               # the link navigates; don't open the profile too
            return
        restore = closest(ev, "[data-restore]")
        if restore:
            from ui.common import spawn
            spawn(self._restore(attr(restore, "data-restore"), attr(restore, "data-name")), "restore")
            return
        tag = closest(ev, "[data-tag]")
        if tag:
            self.archived = None
            self.tag = attr(tag, "data-tag")
            for el in self.root.querySelectorAll(".pt-pill"):
                el.classList.toggle("on", attr(el, "data-tag") == self.tag)
            self._render_grid()
            return
        act = closest(ev, "[data-act]")
        which = attr(act, "data-act") if act else ""
        if which == "export-cast":
            self._export_panel()
            return
        if which in ("exp-all", "exp-none"):
            for b in self.root.querySelectorAll("[data-exp]"):
                b.checked = which == "exp-all"
            return
        if which == "exp-go":
            self._export_go()
            return
        if which == "exp-close":
            self.root.querySelector("#dc-io").innerHTML = ""
            return
        if act and attr(act, "data-act") == "archived":
            from ui.common import spawn
            spawn(self._show_archived(), "archived")
            return
        if act and attr(act, "data-act") == "retry":
            from ui.common import spawn
            spawn(self.app.refresh(), "shell")
            return
        if act and attr(act, "data-act") == "surprise":
            chars = (self.app.shell or {}).get("characters") or []
            if chars:
                self.app.go(f"character/{random.choice(chars)['id']}")
            return
        card = closest(ev, "[data-open]")
        if card:
            self.app.go(f"character/{attr(card, 'data-open')}")

    def _on_key(self, ev) -> None:
        if ev.key in ("Enter", " "):
            card = closest(ev, "[data-open]")
            if card and ev.target == card:
                ev.preventDefault()
                self.app.go(f"character/{attr(card, 'data-open')}")

    # --- profile ---------------------------------------------------------------
    def open_profile(self, card_id: str) -> None:
        if self.modal is not None and self.modal.card_id == card_id:
            return
        if self.modal is not None:
            self.modal.close()

        def closed() -> None:
            self.modal = None
            self.open_id = ""
            # Closing the profile returns the URL to the plain Cast, so a reload does
            # not reopen it — unless the close was itself a navigation elsewhere (Edit
            # moves the hash to #/create/… before this runs, so read the URL, not the
            # app's route, which still names the profile at that moment).
            if str(js.window.location.hash).startswith("#/character/"):
                self.app.go("discover")

        self.open_id = card_id
        self.modal = ProfileModal(self.app, card_id, on_close=closed)
