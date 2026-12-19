"""The cast member's profile modal (Ember's): cover, avatar, actions, then who they are.

Actions: **Edit** (the Studio) · **Export** (V2/V3 PNG) · **Delete** (confirmed). The body
shows what a GM reads at the table: about, personality, looks, how they talk, goals, the
people they know and their opening line.
"""
from __future__ import annotations

import js

from wapyt import message

from bff.library import Library
from ui.common import Modal, attr, avatar_html, closest, esc, failed, portrait_url, spawn, toast


def _paras(text: str) -> str:
    """Card prose as paragraphs; *asterisk* actions in serif italic."""
    import re

    out = []
    for block in [b.strip() for b in (text or "").split("\n\n") if b.strip()]:
        html = esc(block).replace("\n", "<br>")
        html = re.sub(r"\*([^*\n]+)\*", r'<em class="pt-act">\1</em>', html)
        out.append(f"<p>{html}</p>")
    return "".join(out)


class ProfileModal:
    def __init__(self, app, card_id: str, on_close=None) -> None:
        self.app = app
        self.card_id = card_id
        self.data: dict = {}
        self.greeting = 0
        self._on_close = on_close
        self.modal = Modal('<div class="pt-prof-loading"><span class="pt-spin"></span></div>',
                           cls="pt-prof", on_close=self._closed)
        self.modal.listeners.on(self.modal.panel, "click", self._on_click)
        spawn(self.load(), "profile")

    def close(self) -> None:
        self.modal.close()

    def _closed(self) -> None:
        """Runs once however the modal closes (button, Esc, backdrop, navigation)."""
        if self._on_close:
            self._on_close()

    async def load(self) -> None:
        r = await Library().profile(self.app.project_id, self.card_id)
        if not self.modal.open:
            return
        if failed(r, "open the profile"):
            self.close()
            return
        self.data = r
        self.render()

    # --- render ----------------------------------------------------------------
    def render(self) -> None:
        c = self.data["card"]
        url = portrait_url(self.app.project_id, c["id"], c.get("updated_at", "")) if c.get("has_portrait") else ""
        cover = (f'<img class="pt-prof-bg" src="{esc(url)}" alt=""><img class="pt-prof-coverimg" src="{esc(url)}" alt="">'
                 if url else '<div class="pt-prof-bg letter"></div>')
        stats = [f'<span>by <b>{esc(c["creator"])}</b></span>'] if c.get("creator") else []
        actions = [
            f'<a class="pt-btn primary pt-write" href="#/create/{esc(c["id"])}"><i class="mdi mdi-pencil-outline"></i>Edit</a>',
            '<button class="pt-btn" data-act="export"><i class="mdi mdi-export-variant"></i>Export</button>',
            *(['<button class="pt-btn" data-act="test" title="Talk to them to see how they play; nothing is kept">'
               '<i class="mdi mdi-chat-processing-outline"></i>Test</button>']
              if self.data.get("role") in ("owner", "editor", "tester") else []),
            '<button class="pt-btn danger pt-write" data-act="delete"><i class="mdi mdi-delete-outline"></i>Delete</button>',
            '<button class="pt-btn ghost" data-close="1">Close</button>',
        ]
        tags = "".join(f'<span class="pt-pill static">{esc(t)}</span>' for t in c.get("tags") or [])
        sections = []
        for title, key in (("About", "description"), ("Personality", "personality"),
                           ("Looks", "appearance"), ("How they talk", "speech_style"), ("Scenario", "scenario")):
            if (c.get(key) or "").strip():
                sections.append(f'<section class="pt-prof-sec"><h3>{title}</h3>'
                                f'<div class="pt-prose clamp" data-clamp="1">{_paras(c[key])}</div></section>')
        if c.get("goals"):
            items = "".join(f"<li>{esc(g)}</li>" for g in c["goals"])
            sections.append(f'<section class="pt-prof-sec"><h3>Goals</h3><ul>{items}</ul></section>')
        if c.get("people"):
            items = "".join(f'<li><b>{esc(p["name"])}</b>'
                            + (f' · {esc(p["relation"])}' if p.get("relation") else "")
                            + (f' — {esc(p["about"])}' if p.get("about") else "") + '</li>' for p in c["people"])
            sections.append(f'<section class="pt-prof-sec"><h3>People they know</h3><ul>{items}</ul></section>')
        sections.append(self._greeting_html())
        self.modal.set_html(
            f'<div class="pt-prof-cover">{cover}</div>'
            '<button class="pt-ibtn pt-prof-x" data-close="1" title="Close"><i class="mdi mdi-close"></i></button>'
            '<div class="pt-prof-body">'
            '<div class="pt-prof-head">'
            + avatar_html(c["name"], url, 76, "pt-prof-ava")
            + f'<div><h2>{esc(c["name"])}</h2><p>{esc(c.get("tagline") or "")}</p></div></div>'
            + (f'<div class="pt-prof-stats">{"".join(stats)}</div>' if stats else "")
            + f'<div class="pt-prof-actions">{"".join(actions)}</div>'
            + self._export_html(c)
            + (f'<div class="pt-prof-tags">{tags}</div>' if tags else "")
            + "".join(sections)
            + '</div>')

    def _export_html(self, c: dict) -> str:
        """The export panel (S-7): leaving the secrets out is the default, so a file made
        for the players can't carry them by accident."""
        n = int(c.get("secrets") or 0)
        what = (f"{n} hidden lore entr{'y' if n == 1 else 'ies'}" if n else "this NPC has none")
        return ('<div class="pt-prof-export" id="pt-export" hidden>'
                '<label class="pt-check"><input type="checkbox" id="pt-export-safe" checked> '
                f'<b>Leave out secrets</b> <span class="pt-dim">({esc(what)})</span></label>'
                '<p class="pt-dim">Untick it only for a copy you keep: the file then holds everything the '
                'narrator knows.</p>'
                '<div class="pt-prof-actions">'
                '<button class="pt-btn" data-export="2"><i class="mdi mdi-file-image-outline"></i>'
                'PNG card · V2 (SillyTavern, most tools)</button>'
                '<button class="pt-btn" data-export="3"><i class="mdi mdi-file-image-outline"></i>PNG card · V3</button>'
                '</div></div>')

    def _greeting_html(self) -> str:
        greetings = self.data["card"]["greetings"]
        if not greetings:
            return ""
        i = max(0, min(self.greeting, len(greetings) - 1))
        nav = ""
        if len(greetings) > 1:
            nav = (f'<span class="pt-swipe"><button class="pt-ibtn sm" data-greet="-1" title="Previous line">'
                   f'<i class="mdi mdi-chevron-left"></i></button><span>{i + 1}/{len(greetings)}</span>'
                   '<button class="pt-ibtn sm" data-greet="1" title="Next line"><i class="mdi mdi-chevron-right"></i></button></span>')
        return (f'<section class="pt-prof-sec"><h3>Opening line {nav}</h3>'
                f'<div class="pt-greet">{_paras(greetings[i])}</div></section>')

    # --- events ----------------------------------------------------------------
    def _on_click(self, ev) -> None:
        export = closest(ev, "[data-export]")
        if export:
            self._download(attr(export, "data-export"))
            return
        clamp = closest(ev, "[data-clamp]")
        if clamp:
            clamp.classList.toggle("clamp")
        greet = closest(ev, "[data-greet]")
        if greet:
            n = len(self.data["card"]["greetings"])
            self.greeting = (self.greeting + int(attr(greet, "data-greet"))) % n
            sec = greet.closest(".pt-prof-sec")
            sec.outerHTML = self._greeting_html()
            return
        act = closest(ev, "[data-act]")
        if not act:
            return
        which = attr(act, "data-act")
        if which == "export":
            panel = self.modal.panel.querySelector("#pt-export")
            panel.hidden = not panel.hidden
        elif which == "delete":
            spawn(self._delete(), "delete cast member")
        elif which == "test":
            from ui.console import open_console
            c = self.data["card"]
            greets = c.get("greetings") or []
            self.modal.close()
            open_console(self.app, c["id"], c["name"], greets[0] if greets else "")

    def _download(self, version: str) -> None:
        safe = self.modal.panel.querySelector("#pt-export-safe")
        secrets = "0" if (safe is None or safe.checked) else "1"
        a = js.document.createElement("a")
        a.href = (f"/pmedia/p/{js.encodeURIComponent(self.app.project_id)}/card/"
                  f"{js.encodeURIComponent(self.card_id)}/export.png?version={version}&secrets={secrets}")
        a.download = ""
        js.document.body.appendChild(a)
        a.click()
        a.remove()

    async def _delete(self) -> None:
        name = self.data["card"]["name"]
        if not await message.confirm(f"Delete {name}? It can't be undone.", title="Delete cast member",
                                     ok_text="Delete", danger=True):
            return
        r = await Library().delete_card(self.app.project_id, self.card_id)
        if failed(r, f"delete {name}"):
            return
        toast(f"{name} deleted.", "success")
        self.close()
        await self.app.refresh()
