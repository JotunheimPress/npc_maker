"""The Studio — create or edit an NPC (Ember's "Character Studio").

A full page: the form on the left in sections, a phone-shaped live preview on the right
(the profile header and the opening line, updated as you type):

* fields, greetings (a repeater, not one-per-line), People, lorebook entries;
* portrait and appearance;
* import a V2/V3 PNG/JSON card (or any character file, converted), duplicate, delete.

Chat-only fields from the card's chat-app days (starters, scene buttons, reply length, writing reminder, system
prompt, power and social sliders) aren't shown; a save keeps them on the card.

The DOM is the form's state: inputs carry ``data-f="<card field>"`` and ``collect()``
reads them at save time. Leaving with unsaved changes stores a draft in this browser
(``localStorage``) and the next visit offers to restore it — Ember's "drafts auto-restore".
"""
from __future__ import annotations

import asyncio
import json

import js
from pyodide.ffi import create_proxy

from wapyt import message

from bff.library import Library
from bff.portraits import Portraits
from bff.studio import Studio
from ui.common import (Listeners, ago, attr, avatar_html, by_id, closest, csrf_token, esc, failed, lore_row,
                       md, person_row, portrait_url, read_lore, read_people, spawn, toast)
from ui.style_pick import still_there, style_name, style_options
from ui.tasks import waiting

PORTRAIT_MAX = 8 * 1024 * 1024      # services/portraits.py MAX_BYTES (N1_PLAN.md S-6)


def _wc(fields: str, limit: int, title: str) -> str:
    """A live word count for the space-separated `data-f` fields (see Studio._counts)."""
    return (f'<span class="pt-wc" data-wc="{fields}" data-limit="{limit}" title="{esc(title)}">'
            f'</span>')
PRONOUNS = [("", "she / her (default)"), ("he/him", "he / him"), ("they/them", "they / them"), ("it/its", "it / its")]
SECTIONS = [("basics", "Basics"), ("persona", "Personality"), ("people", "People"), ("greet", "Opening lines"),
            ("lore", "Lorebook"), ("look", "Looks"), ("advanced", "Advanced")]
LOOKS = [("age", "Age", "about forty"), ("hair", "Hair", "salt-grey braid"), ("eyes", "Eyes", "pale green eyes"),
         ("build", "Build", "wiry, weathered hands"), ("face", "Face", "sun-lined, a scar on the chin"),
         ("clothing", "Clothing", "an oilskin coat over a wool jumper"),
         ("setting", "Setting", "a lighthouse lamp room at dusk")]


def _draft_key(card_id: str) -> str:
    return f"pantheon.draft.{card_id or 'new'}"


def _local(op: str, key: str, value: str = ""):
    try:
        store = js.window.localStorage
        if op == "get":
            return str(store.getItem(key) or "")
        if op == "set":
            store.setItem(key, value)
        else:
            store.removeItem(key)
    except Exception:  # noqa: BLE001 - private windows can refuse storage
        return ""
    return ""


class StudioView:
    def __init__(self, app, arg: str = "") -> None:
        self.app = app
        self.card_id = arg
        self.root = None
        self.data: dict = {}
        self.lore: list = []                  # original entry dicts (unknown fields survive)
        self.portrait = ""                    # a newly picked image (data URL), not yet saved
        self.styles: dict = {}                # the project's portrait styles, once read
        self.style_id = ""                    # the one to draw in; "" is the project's default
        self.candidates: list = []            # generated portraits waiting for approval (N3 S-4)
        self.job_id = ""                      # the portrait job being followed
        self.draw_request = ""                # its request_id, so a double click is one job
        self.prompt_edited = False            # the GM changed the shown prompt
        self.remove_portrait = False
        self.import_source = None             # a converted file, kept with the card on save
        self.converting = None                # the running conversion (#26)
        self.dirty = False
        self.saving = False
        self.listeners = Listeners()
        self._keep: list = []

    # --- lifecycle ---------------------------------------------------------------
    def mount(self, root) -> None:
        self.root = root
        root.innerHTML = '<div class="pt-chat-loading"><span class="pt-spin"></span></div>'
        spawn(self.load(), "studio")

    def unmount(self) -> None:
        if self.dirty and self.data:
            self._save_draft()
        self.listeners.clear()
        self.root = None

    async def load(self) -> None:
        r = await Studio().load(self.app.project_id, self.card_id)
        if self.root is None:
            return
        if failed(r, "open the studio"):
            self.root.innerHTML = ('<div class="pt-page"><div class="pt-empty">That cast member could not be '
                                   'opened. <a href="#/discover">Back to Cast</a></div></div>')
            return
        self.data = r
        book = r["card"].get("character_book") or {}
        self.lore = [dict(e) for e in (book.get("entries") or [])]
        self.render()
        self._offer_draft()

    # --- render ------------------------------------------------------------------
    def render(self) -> None:
        c = self.data["card"]
        new = self.data["is_new"]
        title = "New <em>NPC</em>" if new else f"Edit <em>{esc(c['name'])}</em>"
        head_btns = []
        if new:
            head_btns.append('<button class="pt-btn" data-act="ai" title="The AI asks about the character, one '
                             'question at a time, and can read your notes"><i class="mdi mdi-creation-outline"></i>'
                             'Make one with AI</button>')
            head_btns.append('<label class="pt-btn" title="A character card (PNG or JSON), or any character '
                             'file: JSON in another shape, plain text or Markdown is converted by the model">'
                             '<i class="mdi mdi-file-import-outline"></i>Import card'
                             '<input type="file" id="st-import" accept=".png,.json,.txt,.md,application/json,'
                             'image/png,text/plain,text/markdown" hidden></label>')
        else:
            head_btns += ['<button class="pt-btn" data-act="test" title="Talk to them as last saved; nothing is kept">'
                          '<i class="mdi mdi-chat-processing-outline"></i>Test</button>',
                          '<button class="pt-btn" data-act="duplicate"><i class="mdi mdi-content-duplicate"></i>Duplicate</button>',
                          '<button class="pt-btn danger" data-act="delete"><i class="mdi mdi-delete-outline"></i>Delete</button>']
        nav = "".join(f'<a class="pt-pill" href="#sec-{k}" data-jump="{k}">{label}</a>' for k, label in SECTIONS)
        self.root.innerHTML = (
            '<div class="pt-page pt-studio">'
            '<div class="pt-studio-head"><div><div class="pt-kicker">Cast studio</div>'
            f'<h1 class="pt-h1">{title}</h1></div>'
            f'<div class="pt-studio-headbtns">{"".join(head_btns)}</div></div>'
            '<div id="st-draft"></div>'
            f'<nav class="pt-pills pt-studio-nav">{nav}</nav>'
            '<div class="pt-studio-grid">'
            f'<div class="pt-studio-form" id="st-form">{self._form_html()}</div>'
            '<aside class="pt-studio-side"><div class="pt-phone" id="st-preview"></div></aside>'
            '</div>'
            '<div class="pt-studio-bar"><span class="pt-dim" id="st-status"></span><span class="pt-flex"></span>'
            '<button class="pt-btn ghost" data-act="cancel">Cancel</button>'
            + ('<button class="pt-btn primary" data-act="save"><i class="mdi mdi-content-save-outline"></i>Create</button>'
               if new else
               '<button class="pt-btn primary" data-act="save"><i class="mdi mdi-content-save-outline"></i>Save</button>')
            + '</div></div>')
        form = by_id("st-form")
        self.listeners.on(self.root, "click", self._on_click)
        self.listeners.on(form, "input", self._on_input)
        self.listeners.on(form, "change", self._on_change)
        if by_id("st-import"):
            self.listeners.on(by_id("st-import"), "change", lambda _e: spawn(self._import(), "import"))
        self._render_preview()
        self._counts()
        self._show_styles()
        if not new:
            spawn(self.load_candidates(), "portrait candidates")
            spawn(self.load_styles(), "portrait styles")

    # Small field builders. Every value is escaped; data-f names the card field.
    @staticmethod
    def _inp(label: str, f: str, value, hint: str = "", ph: str = "") -> str:
        return (f'<label class="pt-field"><span>{label}</span>'
                f'<input type="text" data-f="{f}" value="{esc(value or "")}" placeholder="{esc(ph)}">'
                + (f'<small>{hint}</small>' if hint else "") + '</label>')

    @staticmethod
    def _area(label: str, f: str, value, rows: int = 3, hint: str = "", ph: str = "") -> str:
        return (f'<label class="pt-field"><span>{label}</span>'
                f'<textarea data-f="{f}" rows="{rows}" placeholder="{esc(ph)}">{esc(value or "")}</textarea>'
                + (f'<small>{hint}</small>' if hint else "") + '</label>')

    @staticmethod
    def _sel(label: str, f: str, options: list, value, hint: str = "") -> str:
        opts = "".join(f'<option value="{esc(v)}"{" selected" if str(v) == str(value or "") else ""}>{esc(t)}</option>'
                       for v, t in options)
        return (f'<label class="pt-field"><span>{label}</span><select data-f="{f}">{opts}</select>'
                + (f'<small>{hint}</small>' if hint else "") + '</label>')

    def _form_html(self) -> str:
        c = self.data["card"]
        new = self.data["is_new"]
        portrait = ""
        if c.get("has_portrait") and not new:
            portrait = portrait_url(self.app.project_id, c["id"], c.get("updated_at", ""))
        sec = []
        # --- basics
        sec.append(
            '<section class="pt-sec" id="sec-basics"><h2>Basics</h2>'
            '<div class="pt-portrait-row">'
            f'<div class="pt-portrait-pick" id="st-portrait">{avatar_html(c.get("name") or "?", portrait, 96)}</div>'
            '<div class="pt-portrait-btns">'
            '<label class="pt-btn small"><i class="mdi mdi-image-plus"></i>Choose portrait'
            '<input type="file" id="st-portrait-file" accept="image/png,image/jpeg,image/webp" hidden></label>'
            f'<button class="pt-btn small ghost" data-act="remove-portrait"{"" if portrait else " hidden"}>Remove</button>'
            '<small class="pt-dim">Shown on cards and in the export. Stored as PNG.</small>'
            '</div></div>'
            + '<div class="pt-row2">'
            + self._inp("Name", "name", c.get("name"), ph="Who are they?")
            + self._inp("Nickname", "nickname", c.get("nickname"))
            + '</div>'
            + self._inp("Tagline", "creator_notes", c.get("creator_notes"),
                        "One line under their name on cards and the profile (the card's creator notes).",
                        "Noir detective who reads you instantly")
            + self._inp("Tags", "tags", ", ".join(c.get("tags") or []), "Comma separated — they become filters on the Cast screen.")
            + '<div class="pt-row2">'
            + self._sel("Pronouns", "pronouns",
                        PRONOUNS + ([(c["pronouns"], c["pronouns"])] if c.get("pronouns") and c["pronouns"] not in dict(PRONOUNS) else []),
                        c.get("pronouns") or "",
                        "How they're written about; kept on the card for play.")
            + '</div></section>')
        # --- personality
        sec.append(
            '<section class="pt-sec" id="sec-persona"><h2>Personality <small>use {{char}} for them and {{user}} for the player</small></h2>'
            + self._area("Description", "description", c.get("description"), 6,
                         "The persistent definition: who they are, history, manner. "
                         + _wc("description personality", 500,
                               "Description and personality together: under 500 words is best; "
                               "put extra detail in the Lorebook."))
            + self._area("Personality", "personality", c.get("personality"), 2, ph="warm, observant, dry humour")
            + self._area("Scenario", "scenario", c.get("scenario"), 2, "The current situation or setting.")
            + self._area("Example dialogue", "mes_example", c.get("mes_example"), 4,
                         "Often the best way to show how {{char}} speaks: a few short exchanges in "
                         "their voice. &lt;START&gt; blocks, as in SillyTavern.",
                         "<START>\n{{user}}: Where are we headed?\n{{char}}: *She doesn't look up "
                         "from the map.* \"Somewhere the law isn't.\"")
            + '</section>')
        # --- people (#28)
        sec.append(
            '<section class="pt-sec" id="sec-people"><h2>People <small>the others in their life, up to twenty</small></h2>'
            '<p class="pt-dim pt-lore-tip">Family, friends, rivals, crew. They travel with the card, so in play '
            'the narrator brings them in instead of strangers.</p>'
            f'<div class="pt-rep" id="st-people">{"".join(person_row(p) for p in c.get("people") or [])}</div>'
            '<button class="pt-btn small" data-act="add-person"><i class="mdi mdi-plus"></i>Add a person</button>'
            '</section>')
        # --- greetings
        greets = [c.get("first_mes") or ""] + list(c.get("alternate_greetings") or [])
        sec.append(
            '<section class="pt-sec" id="sec-greet"><h2>Opening lines <small>what they say when the players meet them</small></h2>'
            f'<div class="pt-rep" id="st-greets">{"".join(self._greet_row(g, i) for i, g in enumerate(greets))}</div>'
            '<button class="pt-btn small" data-act="add-greet"><i class="mdi mdi-plus"></i>Add another</button>'
            '</section>')
        # --- lorebook
        sec.append(
            '<section class="pt-sec" id="sec-lore"><h2>Lorebook <small>what they know, and what you know about them</small></h2>'
            '<p class="pt-dim pt-lore-tip">Each entry is read on its own, so make it one short, self-contained fact that '
            'names its subject: “Mira\'s brother Tomas runs the harbour tavern”, not “He has a brother”. '
            'Visibility says who may learn it; "narrator only" keeps a secret from the players.</p>'
            f'<div class="pt-rep" id="st-lore">{"".join(self._lore_row(e, i) for i, e in enumerate(self.lore))}</div>'
            '<button class="pt-btn small" data-act="add-lore"><i class="mdi mdi-plus"></i>Add an entry</button>'
            '</section>')
        # --- appearance
        look = c.get("look") or {}
        sec.append('<section class="pt-sec" id="sec-look"><h2>Looks <small>what a portrait is drawn from</small></h2>'
                   + self._area("Appearance", "appearance", c.get("appearance"), 2,
                                "How they look, in a line or two.", "silver-haired archivist, round glasses, cardigan")
                   + '<div class="pt-row2">'
                   + "".join(f'<label class="pt-field"><span>{label}</span><input type="text" data-look="{k}" '
                             f'value="{esc(look.get(k) or "")}" placeholder="{esc(ph)}" maxlength="200"></label>'
                             for k, label, ph in LOOKS)
                   + '</div><p class="pt-dim">Clothing and setting left empty come from the portrait style. '
                   'The description, lore and secrets never go into a portrait.</p>'
                   '<button class="pt-btn small" data-act="prompt-preview"><i class="mdi mdi-text-search"></i>'
                   'Show the portrait prompt</button>'
                   '<textarea class="pt-prompt" id="st-prompt" rows="8" hidden '
                   'title="Edit it to draw from your words; the edit is kept with the pictures, not the NPC"></textarea>'
                   '<p class="pt-dim" id="st-negative" hidden></p>'
                   + self._draw_html(new)
                   + '</section>')
        # --- advanced
        sec.append(
            '<section class="pt-sec" id="sec-advanced"><h2>Advanced</h2>'
            + '<div class="pt-row2">'
            + self._inp("Creator", "creator", c.get("creator"))
            + self._inp("Version", "character_version", c.get("character_version"))
            + '</div></section>')
        return "".join(sec)

    @staticmethod
    def _greet_row(text: str, i: int) -> str:
        label = "First message" if i == 0 else f"Alternate {i}"
        rm = '' if i == 0 else '<button class="pt-mbtn" data-rm="1" title="Remove"><i class="mdi mdi-close"></i></button>'
        return (f'<div class="pt-rep-row" data-rep="greet"><div class="pt-rep-head"><span>{label}</span>{rm}</div>'
                f'<textarea rows="3" data-greet="1">{esc(text)}</textarea></div>')

    _lore_row = staticmethod(lore_row)

    async def _post_form(self, url: str, form) -> dict:
        """A multipart POST to one of the plain upload routes, with the CSRF header."""
        opts = js.Object.new()
        opts.method = "POST"
        opts.credentials = "same-origin"
        opts.body = form
        headers = js.Object.new()
        setattr(headers, "X-CSRF-Token", csrf_token())
        opts.headers = headers
        try:
            resp = await js.fetch(url, opts)
            body = json.loads(str(await resp.text()) or "{}")
        except Exception as exc:  # noqa: BLE001
            return {"_error": str(exc)}
        if not resp.ok:
            return {"_error": body.get("detail") or f"HTTP {resp.status}"}
        return body

    # --- import ----------------------------------------------------------------------
    async def _import(self) -> None:
        inp = by_id("st-import")
        if not inp or not inp.files.length:
            return
        file = inp.files.item(0)
        fd = js.FormData.new()
        fd.append("file", file)
        r = await self._post_form(f"/pmedia/p/{js.encodeURIComponent(self.app.project_id)}/import", fd)
        if r.get("convert"):
            # Not a standard card: the model rewrites it, and it opens here unsaved.
            text = str(await file.text())
            inp.value = ""
            await self._convert(text, str(file.name))
            return
        inp.value = ""
        if r.get("_error"):
            toast(f"Import failed: {r['_error']}", "error", 8000)
            return
        toast(f"Imported {r.get('name')}.", "success")
        await self.app.refresh()
        self.app.go(f"create/{r['id']}")

    async def _convert(self, text: str, name: str) -> None:
        """Convert a non-standard character file with the model (#26) and open the result
        as an unsaved card: the person checks it, then saves."""
        if self.converting:
            return
        box = by_id("st-draft")
        box.innerHTML = ('<div class="pt-banner" id="st-convert"><span class="pt-spin"></span>'
                         f'<span>{esc(name)} isn\'t a standard card, so the model is rewriting it '
                         'into a card. This takes about a minute. <b id="st-convert-s"></b></span>'
                         '<button class="pt-btn small ghost" data-act="stop-convert">Stop</button></div>')
        card, source, error = None, None, ""
        stream = Studio().convert(text, name)
        self.converting, self.stop_convert = stream, False
        try:
            async for ev in stream:
                if self.stop_convert:
                    error = "stopped"
                    break
                if not isinstance(ev, dict):
                    continue
                if "progress" in ev and by_id("st-convert-s"):
                    by_id("st-convert-s").textContent = f'{ev["progress"]} s'
                elif "error" in ev:
                    error = str(ev["error"])
                elif ev.get("done"):
                    card, source = ev["card"], ev.get("source")
        except asyncio.CancelledError:
            error = "stopped"
        finally:
            self.converting = None
            try:
                await stream.aclose()
            except Exception:  # noqa: BLE001
                pass
        if self.root is None:
            return
        if card is None:
            box.innerHTML = ""
            if error == "stopped":
                toast("Conversion stopped.", "info")
            else:
                toast(f"Could not convert {name}: {error or 'no answer'}", "error", 9000)
            return
        self.data["card"] = card
        book = card.get("character_book") or {}
        self.lore = [dict(e) for e in (book.get("entries") or [])]
        self.import_source = source
        self.listeners.clear()
        self.render()
        self._mark_dirty()
        by_id("st-draft").innerHTML = (
            '<div class="pt-banner"><i class="mdi mdi-auto-fix"></i>'
            f'<span>Converted from {esc(name)} by the model. Check each section (the lorebook and '
            'example dialogue were copied as they were), then Save. Nothing is saved until you do.</span>'
            '</div>')

    # --- collect + preview ------------------------------------------------------------
    def _field(self, f: str) -> str:
        el = self.root.querySelector(f'[data-f="{f}"]') if self.root else None
        return str(el.value) if el else ""

    def collect(self) -> dict:
        fields = {}
        for el in self.root.querySelectorAll("[data-f]"):
            fields[attr(el, "data-f")] = str(el.value)
        fields["tags"] = [t.strip() for t in fields.get("tags", "").split(",") if t.strip()]
        greets = [str(t.value) for t in self.root.querySelectorAll("[data-greet]")]
        fields["first_mes"] = greets[0] if greets else ""
        fields["alternate_greetings"] = [g for g in greets[1:] if g.strip()]
        look = {attr(el, "data-look"): str(el.value) for el in self.root.querySelectorAll("[data-look]")}
        return {"fields": fields, "lore": read_lore(self.root, self.lore), "people": read_people(self.root),
                "look": look}

    def _render_preview(self) -> None:
        box = by_id("st-preview")
        if not box:
            return
        name = self._field("name").strip() or "Unnamed"
        tagline = self._field("creator_notes").strip() or self._field("personality").strip()
        persona = "the player"
        greet_el = self.root.querySelector("[data-greet]")
        greeting = str(greet_el.value) if greet_el else ""
        greeting = greeting.replace("{{char}}", name).replace("{{user}}", persona)
        url = self._preview_url()
        box.innerHTML = (
            '<div class="pt-phone-notch"></div>'
            '<div class="pt-phone-head">' + avatar_html(name, url, 40)
            + f'<div><b>{esc(name)}</b><span>{esc(tagline[:80])}</span></div></div>'
            '<div class="pt-phone-body">'
            + (f'<div class="pt-msg char">{avatar_html(name, url, 26, "pt-msg-ava")}<div class="pt-msg-col">'
               f'<div class="pt-msg-head">{esc(name)}</div><div class="pt-bubble">{md(greeting)}</div></div></div>'
               if greeting.strip() else '<p class="pt-dim pt-phone-empty">Write an opening line to see it here.</p>')
            + '</div>')
        pick = by_id("st-portrait")
        if pick:
            pick.innerHTML = avatar_html(name, url, 96)

    def _preview_url(self) -> str:
        """The picture the card will show once saved, given the unsaved choices."""
        c = self.data["card"]
        if self.portrait:
            return self.portrait
        if not self.data["is_new"] and not self.remove_portrait and c.get("has_portrait"):
            return portrait_url(self.app.project_id, c["id"], c.get("updated_at", ""))
        return ""

    # --- drafts ------------------------------------------------------------------------
    def _mark_dirty(self) -> None:
        self.dirty = True
        st = by_id("st-status")
        if st:
            st.textContent = "Unsaved changes"

    def _save_draft(self) -> None:
        try:
            data = self.collect()
        except Exception:  # noqa: BLE001 - a half-torn-down DOM
            return
        data["at"] = str(js.Date.new().toISOString())
        _local("set", _draft_key(self.card_id), json.dumps(data))

    def _offer_draft(self) -> None:
        raw = _local("get", _draft_key(self.card_id))
        if not raw:
            return
        try:
            draft = json.loads(raw)
        except ValueError:
            _local("del", _draft_key(self.card_id))
            return
        self._draft = draft
        by_id("st-draft").innerHTML = (
            '<div class="pt-banner"><i class="mdi mdi-history"></i>'
            f'<span>You left unsaved changes here {esc(ago(draft.get("at", "")))} ago.</span>'
            '<button class="pt-btn small primary" data-act="restore">Restore</button>'
            '<button class="pt-btn small ghost" data-act="discard">Discard</button></div>')

    def _restore_draft(self) -> None:
        d = getattr(self, "_draft", None) or {}
        f = d.get("fields") or {}
        card = self.data["card"]
        for key, value in f.items():
            if key not in ("first_mes", "alternate_greetings", "tags"):
                card[key] = value
        tags = f.get("tags") or []
        card["tags"] = tags if isinstance(tags, list) else [t.strip() for t in str(tags).split(",") if t.strip()]
        card["first_mes"] = f.get("first_mes", card.get("first_mes"))
        card["alternate_greetings"] = f.get("alternate_greetings", card.get("alternate_greetings"))
        card["people"] = d.get("people", card.get("people"))
        card["look"] = d.get("look", card.get("look"))
        self.lore = d.get("lore", self.lore)
        self.listeners.clear()
        self.render()
        self._mark_dirty()
        _local("del", _draft_key(self.card_id))
        toast("Draft restored — Save to keep it.", "success")

    # --- events --------------------------------------------------------------------------
    def _on_input(self, ev) -> None:
        t = ev.target
        if t.id == "st-prompt":
            self.prompt_edited = True               # the GM's words, kept with the pictures, not the card
            return
        if t.id in ("st-gen-count", "st-gen-style"):          # how to draw: not part of the NPC
            return
        f = attr(t, "data-f")
        self._mark_dirty()
        if f in ("description", "personality"):
            self._counts()
        if f in ("name", "creator_notes", "personality") or t.hasAttribute("data-greet"):
            self._render_preview()

    @staticmethod
    def _draw_html(new: bool) -> str:
        """Generate portraits (N3 S-4): drawn from the saved NPC; nothing changes until one is approved."""
        if new:
            return '<p class="pt-dim">Save the NPC first to generate portraits.</p>'
        opts = "".join(f'<option value="{n}"{" selected" if n == 2 else ""}>{n}</option>' for n in range(1, 5))
        return ('<div class="pt-gen"><label class="pt-gen-count">Pictures <select id="st-gen-count">'
                f'{opts}</select></label>'
                '<label class="pt-gen-count pt-gen-style">Style <select id="st-gen-style">'
                f'{style_options({})}</select></label>'
                '<button class="pt-btn small primary" data-act="draw"><i class="mdi mdi-image-auto-adjust"></i>'
                'Generate portraits</button>'
                '<span class="pt-dim" id="st-gen-status"></span>'
                '<button class="pt-btn small ghost" data-act="draw-cancel" hidden>Cancel</button></div>'
                '<div class="pt-cands" id="st-cands"></div>')

    # --- the style to draw in --------------------------------------------------------------
    async def load_styles(self) -> None:
        r = await Portraits().templates(self.app.project_id)
        if self.root is None or not r.get("ok"):              # the picker keeps the default, which still draws
            return
        self.styles = r
        self.style_id = still_there(r, self.style_id)
        self._show_styles()
        self._render_candidates()                              # they say which style they were drawn in

    def _show_styles(self) -> None:
        box = by_id("st-gen-style")
        if box is not None:
            box.innerHTML = style_options(self.styles, self.style_id)
            box.value = self.style_id

    def _pick_style(self, value: str) -> None:
        self.style_id = value
        box = by_id("st-prompt")
        if box is None or box.hidden:
            return
        if self.prompt_edited:
            toast("Your own prompt is kept. Press Show the portrait prompt for this style's.", "info", 6000)
        else:
            spawn(self._prompt_preview(), "portrait prompt")

    async def load_candidates(self) -> None:
        if self.data.get("is_new") or self.root is None:
            return
        r = await Portraits().candidates(self.app.project_id, self.card_id)
        if self.root is None or not r.get("ok"):
            return
        self.candidates = r["candidates"]
        self._render_candidates()

    def _drawn_in(self, c: dict) -> str:
        name = style_name(self.styles, c.get("template_id") or "")
        return f'<span class="pt-cand-style" title="{esc(name)}">{esc(name)}</span>' if name else ""

    def _render_candidates(self) -> None:
        box = by_id("st-cands")
        if box is None:
            return
        pid = js.encodeURIComponent(self.app.project_id)
        box.innerHTML = "".join(
            f'<figure class="pt-cand{" on" if c.get("approved_at") else ""}" data-cand="{esc(c["id"])}">'
            f'<img src="/pmedia/p/{pid}/candidate/{js.encodeURIComponent(c["id"])}.png" alt="Candidate portrait" '
            f'loading="lazy" title="{esc(c["family"])} · seed {c["seed"]}">'
            + self._drawn_in(c) + '<figcaption>'
            + ('<span class="pt-dim"><i class="mdi mdi-check"></i>Approved</span>' if c.get("approved_at") else
               '<button class="pt-btn small primary" data-act="cand-approve">Approve</button>')
            + '<button class="pt-btn small ghost" data-act="cand-discard" title="Throw it away">'
              '<i class="mdi mdi-delete-outline"></i></button></figcaption></figure>'
            for c in self.candidates)

    def _gen_status(self, text: str, running: bool) -> None:
        st, stop, go = by_id("st-gen-status"), self.root.querySelector('[data-act="draw-cancel"]'), \
            self.root.querySelector('[data-act="draw"]')
        if st:
            st.textContent = text
        if stop:
            stop.hidden = not running
        if go:
            go.disabled = running

    async def _draw(self) -> None:
        if self.dirty or not self.card_id:
            # Portraits are drawn from the saved NPC, so unsaved edits are saved first (user, 2026-12-04: "it
            # should autosave the character so it captures any changes"). It used to refuse with "Save first".
            if not await self._save(quiet=True) or not self.card_id:
                return
        box = by_id("st-prompt")
        prompt = str(box.value) if box is not None and not box.hidden and self.prompt_edited else ""
        count = int(by_id("st-gen-count").value or 2)
        self.draw_request = self.draw_request or f"{self.card_id}.{js.Date.now()}"
        r = await Portraits().draw(self.app.project_id, self.card_id, count, prompt, self.style_id, self.draw_request)
        if self.root is None:
            return
        if r.get("busy"):
            self.job_id = r["busy"]
        elif failed(r, "start drawing"):
            self.draw_request = ""
            return
        else:
            self.job_id = r["id"]
            self.app.tasks.track(r)                      # in the Tasks panel (BORDERS_AND_TASKS_PLAN.md S-5)
        await self._follow_job()

    async def _follow_job(self) -> None:
        import asyncio
        while self.root is not None and self.job_id:
            r = await Portraits().job(self.app.project_id, self.job_id)
            if self.root is None:
                return
            if not r.get("ok"):
                self.job_id = ""
                self._gen_status("", False)
                return
            if r["state"] in ("queued", "running"):
                self._gen_status(waiting(r) + "…", True)
                await asyncio.sleep(1)
                continue
            self.job_id, self.draw_request = "", ""
            if r["state"] == "done":
                self._gen_status(f'{len(r["candidate_ids"])} new. Approve one to use it.'
                                 + (f' ({r["note"]}.)' if r.get("note") else ""), False)
            elif r["state"] == "cancelled":
                self._gen_status("Stopped.", False)
            else:
                self._gen_status("", False)
                toast(f'Could not draw: {r.get("error") or r["state"]}', "error", 9000)
            await self.load_candidates()

    async def _approve(self, cid: str) -> None:
        r = await Portraits().approve(self.app.project_id, cid)
        if self.root is None or failed(r, "use that portrait"):
            return
        c = self.data["card"]
        c["has_portrait"], c["updated_at"] = True, r["updated_at"]
        self.portrait, self.remove_portrait = "", False
        self._render_preview()
        toast("That's the portrait now.", "success")
        await self.load_candidates()

    async def _discard(self, cid: str) -> None:
        r = await Portraits().discard(self.app.project_id, cid)
        if self.root is not None and not failed(r, "throw it away"):
            await self.load_candidates()

    async def _prompt_preview(self) -> None:
        data = self.collect()
        style = self.style_id
        r = await Studio().portrait_prompt(self.app.project_id, data["fields"], data["look"], style)
        if self.root is None or style != self.style_id or failed(r, "show the portrait prompt"):   # another was picked since
            return
        box = by_id("st-prompt")
        box.value = r["positive"]
        box.hidden = False
        self.prompt_edited = False
        neg = by_id("st-negative")
        neg.textContent = ("Negative: " + r["negative"]) if r.get("negative") else ""
        neg.hidden = not r.get("negative")

    def _counts(self) -> None:
        """Word counts under the fields that have a sensible length (Perchance's advice:
        description and personality under ~500 words)."""
        if self.root is None:
            return
        for el in self.root.querySelectorAll("[data-wc]"):
            n = 0
            for f in attr(el, "data-wc").split():
                box = self.root.querySelector(f'[data-f="{f}"]')
                if box:
                    n += len(str(box.value).split())
            limit = int(attr(el, "data-limit") or 0)
            el.textContent = f"{n} / ~{limit} words" if n else ""
            el.classList.toggle("over", bool(limit) and n > limit)

    def _on_change(self, ev) -> None:
        t = ev.target
        if t.id == "st-portrait-file":
            self._pick_portrait(t)
        elif t.id == "st-gen-style":
            self._pick_style(str(t.value))

    def _pick_portrait(self, inp) -> None:
        if not inp.files.length:
            return
        f = inp.files.item(0)
        if f.size > PORTRAIT_MAX:     # the server checks too; this saves sending it
            toast(f"That picture is {f.size / 1048576:.1f} MiB; a portrait can be at most 8 MiB.", "error", 7000)
            inp.value = ""
            return
        reader = js.FileReader.new()

        def loaded(*_):
            self.portrait = str(reader.result)
            self.remove_portrait = False
            rm = self.root.querySelector('[data-act="remove-portrait"]')
            if rm:
                rm.hidden = False
            self._mark_dirty()
            self._render_preview()
        proxy = create_proxy(loaded)
        self._keep.append(proxy)
        reader.addEventListener("load", proxy)
        reader.readAsDataURL(f)

    def _on_click(self, ev) -> None:
        jump = closest(ev, "[data-jump]")
        if jump:
            ev.preventDefault()
            target = by_id(f"sec-{attr(jump, 'data-jump')}")
            if target:
                target.scrollIntoView(js.JSON.parse('{"behavior":"smooth","block":"start"}'))
            return
        rm = closest(ev, "[data-rm]")
        if rm:
            ev.preventDefault()
            rm.closest(".pt-rep-row").remove()
            self._renumber_greets()
            self._mark_dirty()
            self._render_preview()
            return
        act = closest(ev, "[data-act]")
        if not act:
            return
        ev.preventDefault()
        which = attr(act, "data-act")
        if which == "test":
            from ui.console import open_console
            c = self.data["card"]
            open_console(self.app, self.card_id, c.get("name") or "them", c.get("first_mes") or "")
            return
        if which == "ai":
            from ui.creator import start_ai
            spawn(start_ai(self.app, "character"), "make an NPC with AI")
            return
        if which == "prompt-preview":
            spawn(self._prompt_preview(), "portrait prompt")
            return
        if which == "draw":
            spawn(self._draw(), "generate portraits")
            return
        if which == "draw-cancel" and self.job_id:
            spawn(Portraits().cancel(self.app.project_id, self.job_id), "cancel drawing")
            return
        if which in ("cand-approve", "cand-discard"):
            cid = attr(closest(ev, "[data-cand]"), "data-cand")
            spawn(self._approve(cid) if which == "cand-approve" else self._discard(cid), "portrait candidate")
            return
        if which == "add-greet":
            box = by_id("st-greets")
            box.insertAdjacentHTML("beforeend", self._greet_row("", box.children.length))
            box.lastElementChild.querySelector("textarea").focus()
        elif which == "add-person":
            box = by_id("st-people")
            if box.children.length >= 20:
                toast("Twenty people at most.", "info")
                return
            box.insertAdjacentHTML("beforeend", person_row({}))
            box.lastElementChild.querySelector("input").focus()
            self._mark_dirty()
        elif which == "add-lore":
            box = by_id("st-lore")
            box.insertAdjacentHTML("beforeend", self._lore_row({}, -1))
            box.lastElementChild.querySelector("input").focus()
            self._mark_dirty()
        elif which == "remove-portrait":
            self.portrait = ""
            self.remove_portrait = True
            act.hidden = True
            self._mark_dirty()
            self._render_preview()
        elif which == "save":
            spawn(self._save(), "save")
        elif which == "cancel":
            spawn(self._cancel(), "cancel")
        elif which == "duplicate":
            spawn(self._duplicate(), "duplicate")
        elif which == "delete":
            spawn(self._delete(), "delete")
        elif which == "stop-convert":
            self.stop_convert = True
            act.disabled = True
        elif which == "reload":
            self.dirty = False
            _local("del", _draft_key(self.card_id))
            self.listeners.clear()
            self.root.innerHTML = '<div class="pt-chat-loading"><span class="pt-spin"></span></div>'
            spawn(self.load(), "reload")
        elif which == "restore":
            self._restore_draft()
        elif which == "discard":
            _local("del", _draft_key(self.card_id))
            by_id("st-draft").innerHTML = ""

    def _renumber_greets(self) -> None:
        for i, row in enumerate(self.root.querySelectorAll('[data-rep="greet"] .pt-rep-head span')):
            row.textContent = "First message" if i == 0 else f"Alternate {i}"

    # --- save / cancel / duplicate / delete ------------------------------------------------
    async def _save(self, quiet: bool = False) -> bool:
        """True when it saved. `quiet`: no "saved" toast (a save Generate portraits made on its own)."""
        if self.saving:
            return False
        data = self.collect()
        if not data["fields"].get("name", "").strip():
            toast("A cast member needs a name.", "warning")
            self.root.querySelector('[data-f="name"]').focus()
            return False
        self.saving = True
        by_id("st-status").textContent = "Saving…"
        c = self.data["card"]
        try:
            r = await Studio().save(self.app.project_id, self.card_id, data["fields"], self.portrait,
                                    self.remove_portrait, data["lore"], self.import_source, data["people"],
                                    int(c.get("revision") or 0), data["look"])
        finally:
            self.saving = False
        if isinstance(r, dict) and r.get("stale"):
            # D-5: someone saved this NPC since it was opened. Keep the edits; offer a reload.
            by_id("st-status").textContent = "Not saved: changed elsewhere"
            by_id("st-draft").innerHTML = (
                '<div class="pt-banner warn" id="st-stale"><i class="mdi mdi-alert-outline"></i>'
                f'<span>{esc(r["error"])}.</span>'
                '<button class="pt-btn small" data-act="reload">Reload it (drops your edits)</button></div>')
            toast("Not saved: this NPC was changed somewhere else. Your edits are still here; "
                  "the note at the top can reload it.", "error", 9000)
            return False
        if failed(r, "save"):
            by_id("st-status").textContent = "Not saved"
            if isinstance(r, dict) and r.get("field"):
                el = self.root.querySelector(f'[data-f="{r["field"]}"]')
                if el:
                    el.focus()
            return False
        self.dirty = False
        self.import_source = None
        _local("del", _draft_key(self.card_id))
        _local("del", _draft_key(r["id"]))
        name = data["fields"]["name"]
        await self.app.refresh()
        if not quiet:
            toast(f"{name} saved.", "success")
        if not self.card_id:
            self.app.go(f"create/{r['id']}")
            return True
        c["revision"] = r["revision"]
        c["has_portrait"] = bool(r.get("has_portrait"))
        self.portrait, self.remove_portrait = "", False
        c["updated_at"] = r.get("updated_at") or str(js.Date.now())
        by_id("st-status").textContent = "Saved"
        return True

    async def _cancel(self) -> None:
        if self.dirty and not await message.confirm("Discard your unsaved changes?", title="Discard changes",
                                                    ok_text="Discard", danger=True):
            return
        self.dirty = False
        _local("del", _draft_key(self.card_id))
        self.app.go(f"character/{self.card_id}" if self.card_id else "discover")

    async def _duplicate(self) -> None:
        if self.dirty and not await message.confirm(
                "The copy is made from the saved NPC — your unsaved changes stay here. Continue?",
                title="Duplicate", ok_text="Duplicate"):
            return
        r = await Studio().duplicate(self.app.project_id, self.card_id)
        if failed(r, "duplicate"):
            return
        toast("Copy made — you are editing the copy now.", "success")
        await self.app.refresh()
        self.app.go(f"create/{r['id']}")

    async def _delete(self) -> None:
        name = self.data["card"].get("name") or "this cast member"
        if not await message.confirm(f"Delete {name}? It can't be undone.", title="Delete cast member",
                                     ok_text="Delete", danger=True):
            return
        r = await Library().delete_card(self.app.project_id, self.card_id)
        if failed(r, f"delete {name}"):
            return
        self.dirty = False
        _local("del", _draft_key(self.card_id))
        toast(f"{name} deleted.", "success")
        await self.app.refresh()
        self.app.go("discover")
