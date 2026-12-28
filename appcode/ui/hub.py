"""Hub (jp-parent docs/spec-content-hub.md S-6): portrait styles and characters shared as files, at #/hub.

Two tabs. Each item says who made it, what it is based on and whether the project has it already; adding makes the
project's own copy, and a style is never made the default. A character whose name is taken is asked about. Admins
can publish one of the project's styles to the hub on this machine, after reading every text that goes out.
Item texts are other people's: always escaped, never markup.
"""
from __future__ import annotations

from bff.hub import HubPage
from ui.common import Listeners, Modal, attr, by_id, closest, esc, failed, spawn, toast

TABS = (("style", "Portrait styles"), ("character", "Characters"))
RATING = {"everyone": "for everyone", "teen": "for teens and up", "mature": "for adults"}
BASIS = (("original", "My own work"), ("fan work", "A fan work of someone else's"), ("licensed", "Used under a licence"))


class HubView:
    def __init__(self, app, arg: str = "") -> None:
        self.app = app
        self.root = None
        self.tab = arg if arg in dict(TABS) else "style"
        self.data: dict | None = None
        self.modal: Modal | None = None
        self.busy = False
        self.listeners = Listeners()

    def mount(self, root) -> None:
        self.root = root
        root.innerHTML = '<div class="pt-chat-loading"><span class="pt-spin"></span></div>'
        self.listeners.on(root, "click", self._on_click)
        spawn(self.load(), "hub")

    def unmount(self) -> None:
        self.listeners.clear()
        if self.modal is not None:
            self.modal.close()
        self.root = None

    async def load(self) -> None:
        r = await HubPage().items(self.app.project_id)
        if self.root is None or failed(r, "open the hub"):
            return
        self.data = r
        self.render()

    # --- render ----------------------------------------------------------------
    def render(self) -> None:
        d = self.data
        tabs = "".join(f'<button class="pt-btn{" primary" if k == self.tab else " ghost"}" data-tab="{k}">{label} '
                       f'({sum(i["kind"] == k for i in d["items"])})</button>' for k, label in TABS)
        publish = ('<button class="pt-btn" data-act="publish"><i class="mdi mdi-upload-outline"></i>Publish a style'
                   '</button>' if d["can_publish"] and d["shelf"] and d["styles"] and self.tab == "style" else "")
        problems = "".join(f'<p class="pt-sm-error">{esc(p["source"])}: {esc(p["detail"])}</p>' for p in d["problems"])
        items = [i for i in d["items"] if i["kind"] == self.tab]
        if items:
            body = f'<div class="pt-hub-list">{"".join(self._item(i) for i in items)}</div>'
        else:
            body = ('<div class="pt-empty"><b>Nothing here yet.</b><br>' + (
                "No hub is set up on this npc_maker." if not d["hubs"] else
                "Styles an admin publishes show up here." if self.tab == "style" else
                "Characters are published from Whimsy.") + '</div>')
        self.root.innerHTML = (
            '<div class="pt-page pt-hub"><div class="pt-studio-head"><div><div class="pt-kicker">Shared</div>'
            '<h1 class="pt-h1">Hub</h1><p class="pt-dim">Portrait styles and characters to add to this project. You '
            'get a copy of your own; a style changes nothing until you choose it.</p></div>'
            f'<div class="pt-tpl-btns">{publish}</div></div><div class="pt-tpl-btns">{tabs}</div>{problems}{body}</div>')

    def _item(self, i: dict) -> str:
        here = i.get("here")
        same = bool(here) and here["by"] == "id" and (here["version"] or 0) >= i["version"]
        label = "Add"
        note = ""
        if here and here["by"] == "id":
            note = f'You have it as {esc(here["name"])}' + (
                f', from version {here["version"]}' if here["version"] and not same else "") + "."
            label = "Add again" if same or i["kind"] == "character" else "Add the new version"
        elif here:
            note = f'You have a character called {esc(here["name"])}.'
        add = (f'<button class="pt-btn{"" if here else " primary"} pt-write" data-act="add" data-id="{esc(i["id"])}" '
               f'data-source="{esc(i["source"])}">{label}</button>' if self.data["can_write"] else "")
        return (
            f'<article class="pt-hub-item" data-item="{esc(i["id"])}"><div><b>{esc(i["name"])}</b> '
            f'<small>version {int(i["version"])} · by {esc(i["by"])} · {esc(i["basis"])}, {esc(i["licence"])} · '
            f'{RATING.get(i["rating"], "")} · {esc(i["source"])}</small>'
            + (f'<p>{esc(i["about"])}</p>' if i["about"] else "")
            + (f'<p class="pt-dim">{note}</p>' if note else "") + f'</div>{add}</article>')

    # --- events ------------------------------------------------------------------
    def _on_click(self, ev) -> None:
        tab = closest(ev, "[data-tab]")
        if tab and self.data is not None:
            self.tab = attr(tab, "data-tab")
            self.render()
            return
        act = closest(ev, "[data-act]")
        if not act:
            return
        if attr(act, "data-act") == "publish":
            self._publish_form()
        elif attr(act, "data-act") == "add":
            item = next((i for i in self.data["items"] if i["kind"] == self.tab and i["id"] == attr(act, "data-id")
                         and i["source"] == attr(act, "data-source")), None)
            if item is None:
                return
            if item.get("here") and item["kind"] == "character":
                self._ask(item)
            else:
                newer = item.get("here") and (item["here"]["version"] or 0) < item["version"]
                spawn(self._add(item, "beside" if item.get("here") and not newer else "keep"), "add from the hub")

    def _open(self, html: str, on_click) -> None:
        if self.modal is not None:
            self.modal.close()
        self.modal = Modal(f'<div class="pt-hub-modal">{html}</div>', on_close=self._closed)
        self.modal.listeners.on(self.modal.panel, "click", on_click)

    def _closed(self) -> None:
        self.modal = None

    def _ask(self, item: dict) -> None:
        """They are here already, by hub id or by name (D-12): the person says which."""
        name = esc(item["here"]["name"])
        self._open(
            f'<h2>{name} is here already</h2><p>What should happen with {esc(item["name"])} from the hub?</p>'
            '<div class="pt-tpl-btns"><button class="pt-btn primary" data-close="1">Keep mine</button>'
            '<button class="pt-btn" data-take="beside">Add beside mine</button>'
            '<button class="pt-btn danger" data-take="replace">Replace mine</button></div>'
            '<p class="pt-dim">Replacing keeps their place in worlds and playthroughs, and loses what you wrote.</p>',
            lambda ev: self._taken(ev, item))

    def _taken(self, ev, item: dict) -> None:
        b = closest(ev, "[data-take]")
        if b:
            take = attr(b, "data-take")
            self.modal.close()
            spawn(self._add(item, take), "add from the hub")

    async def _add(self, item: dict, name_taken: str) -> None:
        if self.busy:
            return
        self.busy = True
        try:
            r = await HubPage().add(self.app.project_id, item["kind"], item["id"], item["version"], item["source"],
                                    name_taken)
        finally:
            self.busy = False
        if failed(r, "add it"):
            return
        got = r["added"]
        toast(f'{got["added_as"]} {"replaced" if got["how"] == "replaced" else "added"}.', "success")
        for note in r["notes"]:
            toast(note[:1].upper() + note[1:] + ".", "warning", 9000)
        if item["kind"] == "character":
            await self.app.refresh()                  # the count beside the project's name
        if self.root is not None:
            await self.load()

    # --- publishing (admins) --------------------------------------------------------
    def _publish_form(self) -> None:
        opts = "".join(f'<option value="{esc(s["id"])}">{esc(s["name"])}'
                       f'{" (version " + str(s["published"]) + " is out)" if s["published"] else ""}</option>'
                       for s in self.data["styles"])

        def pick(options):
            return "".join(f'<option value="{esc(v)}">{esc(label)}</option>' for v, label in options)

        def line(key, label, small="", most=80):
            return (f'<label class="pt-setting wide"><span><b>{label}</b> <small>{small}</small></span>'
                    f'<input type="text" data-hub="{key}" maxlength="{most}"></label>')
        self._open(
            f'<h2>Publish a style to {esc(self.data["shelf"])}</h2>'
            f'<label class="pt-setting wide"><span><b>Style</b></span><select data-hub="style">{opts}</select></label>'
            + line("by", "By", "a name to show; it isn't taken from your account")
            + line("about", "About", "a sentence or two", 600)
            + f'<label class="pt-setting wide"><span><b>What it is</b></span><select data-hub="basis">{pick(BASIS)}'
            '</select></label>' + line("licence", "Licence", "such as CC BY 4.0, or: for this household only")
            + f'<label class="pt-setting wide"><span><b>Who it is for</b></span><select data-hub="rating">'
            f'{pick(RATING.items())}</select></label>' + line("notes", "What changed", "optional", 600)
            + '<div class="pt-tpl-btns"><button class="pt-btn primary" data-hub-act="preview">See what goes out</button>'
            '<button class="pt-btn ghost" data-close="1">Cancel</button></div><div id="hub-out"></div>', self._on_publish)

    def _form(self) -> tuple:
        got = {attr(el, "data-hub"): str(el.value or "").strip()
               for el in self.modal.panel.querySelectorAll("[data-hub]")}
        return got.pop("style"), got

    def _on_publish(self, ev) -> None:
        b = closest(ev, "[data-hub-act]")
        if b and not self.busy:
            spawn(self._publish(attr(b, "data-hub-act") == "send"), "publish a style")

    async def _publish(self, send: bool) -> None:
        style, about = self._form()
        if send and (style, about) != self.read:      # changed since the preview: read it again first
            send = False
        self.busy = True
        try:
            page = HubPage()
            r = await (page.publish(self.app.project_id, style, about) if send
                       else page.preview(self.app.project_id, style, about))
        finally:
            self.busy = False
        if self.modal is None or failed(r, "publish it" if send else "show what goes out"):
            return
        if send:
            toast(f'{r["item"]["name"]} version {r["item"]["version"]} is in {r["item"]["source"]}.', "success")
            self.modal.close()
            await self.load()
            return
        self.read = (style, about)
        rows = "".join(f'<li><small>{esc(t["where"])}</small> {esc(t["text"])}</li>' for t in r["texts"])
        out = by_id("hub-out")
        out.innerHTML = (
            f'<h3>Everything that goes out</h3><ul class="pt-hub-texts">{rows}</ul>'
            f'<button class="pt-btn primary" data-hub-act="send">Publish to {esc(self.data["shelf"])}</button>')
        out.scrollIntoView()

    read: tuple | None = None                          # what the preview showed
