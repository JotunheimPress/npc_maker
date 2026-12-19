"""Portrait style (N3_PLAN.md S-1, D-3): the project's portrait templates, at #/portrait-style.

A list on the left (the built-in first; the default marked), the chosen template's editor on the right.
Owner and editor make, edit, copy, delete and choose the default; everyone else reads. Choosing a model
family fills that family's shipped settings, which can then be changed.

The presets (PRESETS_PLAN.md D-1) are listed first and can only be copied or made the default here; admins
change them in the library, `PresetLibraryView` at #/portrait-presets (from Settings), the same editor.
"""
from __future__ import annotations

import asyncio
import copy
import uuid

import js
from pyodide.ffi import create_once_callable
from wapyt import message

from bff.portraits import Portraits
from ui.common import Listeners, attr, closest, download_json, esc, failed, spawn, toast
from ui.tasks import waiting

LISTS = (("aesthetic", "Look"), ("lighting", "Lighting"), ("detail", "Detail"), ("palette", "Palette"))
CAMERA = (("lens", "Lens"), ("aperture", "Aperture"), ("composition", "Framing"), ("pose", "Pose"))
FAMILY_LABEL = {"sdxl": "SDXL", "zimage": "Z-Image", "flux2": "FLUX.2"}
LETTERINGS = (("roman", "Roman capitals"), ("oldbook", "Old book"), ("blackletter", "Blackletter"),
              ("script", "Script"), ("plain", "Plain serif"))          # services/portrait_templates.py
SOURCES_MAX = 3                           # documents per style (services/style_maker.py)
DOC_TYPES = ".txt,.md,.docx,.pdf,.html,.htm,.json"


class PortraitStyleView:
    library = False                       # True: the app-wide preset library, not a project's templates

    def __init__(self, app, arg: str = "") -> None:
        self.app = app
        self.root = None
        self.data: dict = {}
        self.chosen = arg or ""
        # #/portrait-style/job:<id>: a finished style job's draft, opened from the Tasks panel (D-20)
        self.open_job = arg[4:] if arg.startswith("job:") else ""
        if self.open_job:
            self.chosen = ""
        self.draft: dict | None = None        # the template being edited (a copy), or None
        self._copying = False                 # the draft is a copy: saving makes a new template
        self.listeners = Listeners()
        # Make a style with AI (STYLE_MAKER_PLAN.md S-4)
        self.maker: dict | None = None        # the form: name, description, look_for, paste, sources
        self.style_job = ""                   # the running style job
        self.marks: dict = {}                 # field -> {"by": "source"|"ai", "quote"} of an AI draft
        self.passages: list = []              # read from the documents; sent back by a retry
        self.look_for: list = []
        self.sample: dict = {}                # Try it: npc, job, progress, candidate, error

    def mount(self, root) -> None:
        self.root = root
        root.innerHTML = '<div class="pt-chat-loading"><span class="pt-spin"></span></div>'
        self.listeners.on(root, "click", self._on_click)
        self.listeners.on(root, "change", self._on_change)
        self.listeners.on(js.window, "beforeunload", self._before_unload)
        spawn(self.load(), "portrait style")

    def unmount(self) -> None:
        self.listeners.clear()
        self.root = None

    def unsaved(self) -> bool:
        """An edited or AI-written style not saved yet: leaving asks first (the router calls this)."""
        return self.draft is not None

    def _before_unload(self, ev) -> None:
        if self.unsaved():
            ev.preventDefault()
            ev.returnValue = ""

    async def load(self, chosen: str = "") -> None:
        r = await (Portraits().presets() if self.library else Portraits().templates(self.app.project_id))
        if self.root is None or failed(r, "load the portrait styles"):
            return
        self.data = r
        ids = [t["id"] for t in r["templates"]]
        self.chosen = chosen or (self.chosen if self.chosen in ids else r["default"] or (ids[0] if ids else ""))
        self.draft = None
        self.marks, self.passages, self.sample = {}, [], {}
        self.render()
        if self.open_job and not self.library:
            jid, self.open_job = self.open_job, ""
            await self._open_style_job(jid)

    async def _open_style_job(self, job_id: str) -> None:
        got = await Portraits().style_job(self.app.project_id, job_id)
        if self.root is None or failed(got, "open that style"):
            return
        res = got.get("result") or {}
        if got["state"] != "done" or not res.get("draft"):
            toast(res.get("error") or "That style isn't ready, or it couldn't be written.", "warning")
            return
        self.draft, self._copying, self.marks = res["draft"], True, res.get("marks") or {}
        self.passages, self.look_for, self.sample = res.get("passages") or [], res.get("look_for") or [], {}
        self._show()

    def _locked(self, t: dict) -> bool:
        """A preset, seen from a project: copy it or make it the default, never change it."""
        return bool(t["built_in"]) and not self.library

    def _template(self, tid: str) -> dict:
        return next((t for t in self.data["templates"] if t["id"] == tid), self.data["templates"][0])

    # --- render ----------------------------------------------------------------
    def render(self) -> None:
        d = self.data
        rows = "".join(
            f'<button class="pt-tpl{" on" if t["id"] == self.chosen else ""}" data-tpl="{esc(t["id"])}">'
            f'<b>{esc(t["template"]["name"])}</b>'
            f'<small>{FAMILY_LABEL.get(t["template"]["model"]["family"], "")}'
            f'{" · preset" if self._locked(t) else ""}{" · default" if t["is_default"] else ""}</small></button>'
            for t in d["templates"])
        if self.library:
            head = ('<div class="pt-kicker">Every project · admins</div><h1 class="pt-h1">Portrait presets</h1>'
                    '<p class="pt-dim">The styles every project can choose as its default or copy. A change here '
                    'reaches every project that uses the preset; portraits already made keep their look.</p>')
        else:
            head = ('<div class="pt-kicker">This project</div><h1 class="pt-h1">Portrait style</h1>'
                    '<p class="pt-dim">How this project\'s generated portraits look. The default is what makes them '
                    'match; an NPC can still use another.</p>')
        make = ('<button class="pt-btn pt-write" data-act="sm-open"><i class="mdi mdi-auto-fix"></i>Make a style '
                'with AI</button>' if not self.library and d.get("can_write") else "")
        # Import and export (style files: one style, or a bundle of them)
        own = self._exportable()
        if d.get("can_write"):
            make += ('<label class="pt-btn ghost" title="Add the styles in an exported .json file; nothing is '
                     'overwritten"><i class="mdi mdi-file-import-outline"></i>Import'
                     '<input type="file" id="tpl-import" accept=".json,application/json" hidden></label>')
        if own:
            what = "every preset" if self.library else "this project's own styles"
            make += (f'<button class="pt-btn ghost" data-act="export-all" title="Save {what} as one .json file">'
                     '<i class="mdi mdi-file-export-outline"></i>Export all</button>')
        self.root.innerHTML = (
            f'<div class="pt-page pt-portrait-style"><div class="pt-studio-head"><div>{head}</div>'
            f'<div class="pt-tpl-btns">{make}</div></div>'
            f'<div class="pt-tpl-wrap"><nav class="pt-tpl-list">{rows}</nav>'
            f'<section class="pt-tpl-edit" id="tpl-edit">{self._pane() if d["templates"] else ""}</section>'
            '</div></div>')

    def _pane(self) -> str:
        return self._maker() if self.maker is not None and self.draft is None else self._editor()

    def _show(self) -> None:
        """Redraw the right-hand pane only."""
        if self.root is not None:
            pane = self.root.querySelector("#tpl-edit")
            if pane:
                pane.innerHTML = self._pane()

    # --- make a style with AI (STYLE_MAKER_PLAN.md S-4) ------------------------------
    def _maker(self) -> str:
        m = self.maker
        running = bool(self.style_job)
        off = " disabled" if running else ""
        docs = "".join(
            f'<li><i class="mdi mdi-file-document-outline"></i>{esc(src["name"])}'
            + ("" if running else f' <button class="pt-btn ghost sm" data-act="sm-drop" data-i="{i}" '
                                  'title="Remove"><i class="mdi mdi-close"></i></button>') + '</li>'
            for i, src in enumerate(m["sources"]))
        add = ("" if running or len(m["sources"]) >= SOURCES_MAX else
               f'<label class="pt-btn"><i class="mdi mdi-paperclip"></i>Add a document'
               f'<input type="file" id="sm-file" accept="{DOC_TYPES}" multiple hidden></label>')
        status = (f'<div class="pt-sm-run"><span class="pt-spin"></span><span id="sm-progress">'
                  f'{esc(m.get("progress") or "starting")}</span>'
                  '<button class="pt-btn ghost" data-act="sm-cancel">Cancel</button></div>' if running else "")
        retry = (f'<p class="pt-sm-error">{esc(m["error"])}' + (
            ' <button class="pt-btn" data-act="sm-retry"><i class="mdi mdi-refresh"></i>Write it again</button>'
            if self.passages or m.get("read") else "") + '</p>' if m.get("error") and not running else "")
        return (
            '<div class="pt-sm"><h2>Make a style with AI</h2>'
            '<p class="pt-dim">Describe the look you want. Add the documents that describe it, and the AI reads only '
            'what they say about it; anything it adds on its own is marked as the AI\'s. The style opens here '
            'unsaved, to try on an NPC, change and save.</p>'
            f'<label class="pt-setting wide"><span><b>Name</b> <small>optional</small></span>'
            f'<input type="text" id="sm-name" maxlength="60" value="{esc(m["name"])}"{off}></label>'
            f'<label class="pt-setting wide"><span><b>Describe the look</b></span>'
            f'<textarea id="sm-desc" rows="3" maxlength="1000" placeholder="Amber characters, in the style of the '
            f'Trumps in the story"{off}>{esc(m["description"])}</textarea></label>'
            f'<label class="pt-setting wide"><span><b>What the story calls it</b> <small>optional; the parts of '
            'your documents that name it are read. Left empty: the capitalised words above</small></span>'
            f'<input type="text" id="sm-look" maxlength="200" placeholder="Trumps, Trump cards" value="{esc(m["look_for"])}"{off}>'
            '</label>'
            f'<div class="pt-setting wide"><span><b>Documents</b> <small>up to {SOURCES_MAX}: Word, PDF, text or '
            f'Markdown</small></span><ul class="pt-sm-docs">{docs}</ul>{add}</div>'
            f'<label class="pt-setting wide"><span><b>Or paste a passage</b> <small>optional</small></span>'
            f'<textarea id="sm-paste" rows="3"{off}>{esc(m["paste"])}</textarea></label>'
            f'{retry}{status}'
            '<div class="pt-tpl-btns">'
            + ("" if running else
               '<button class="pt-btn primary" data-act="sm-go"><i class="mdi mdi-auto-fix"></i>Write the style</button>'
               '<button class="pt-btn ghost" data-act="sm-close">Close</button>')
            + '</div></div>')

    def _keep_form(self) -> None:
        """What's typed in the form, kept before the pane is redrawn."""
        if self.maker is None or self.root is None or self.style_job:
            return
        for key, el_id in (("name", "sm-name"), ("description", "sm-desc"), ("look_for", "sm-look"),
                           ("paste", "sm-paste")):
            el = self.root.querySelector(f"#{el_id}")
            if el:
                self.maker[key] = str(el.value or "")

    def _read_files(self, files) -> None:
        room = SOURCES_MAX - len(self.maker["sources"])
        queue = [files.item(i) for i in range(files.length)][:max(room, 0)]
        if files.length > room:
            toast(f"Up to {SOURCES_MAX} documents: the rest were left out.", "warning")

        def next_file():
            if not queue or self.maker is None:
                self._keep_form()
                self._show()
                return
            f = queue.pop(0)
            reader = js.FileReader.new()

            def loaded(*_):
                url = str(reader.result)
                if self.maker is not None:
                    self.maker["sources"].append({"name": str(f.name), "data_b64": url.split(",", 1)[1] if "," in url else ""})
                next_file()
            reader.addEventListener("load", create_once_callable(loaded))
            reader.readAsDataURL(f)
        next_file()

    async def _make(self, retry: bool = False) -> None:
        self._keep_form()
        m = self.maker
        if not m["description"].strip():
            toast("Describe the look you want first.", "warning")
            return
        sources = list(m["sources"]) + ([{"name": "pasted passage", "text": m["paste"]}] if m["paste"].strip() else [])
        if len(sources) > SOURCES_MAX:
            toast(f"Up to {SOURCES_MAX} documents, a pasted passage counting as one.", "warning")
            return
        m["error"], m["progress"], m["read"] = "", "starting", bool(sources)
        r = await Portraits().make_style(self.app.project_id, m["description"], m["look_for"], m["name"],
                                         None if retry else sources, self.passages if retry else None,
                                         str(uuid.uuid4()))
        if failed(r, "write the style"):
            return
        self.style_job = r["id"]
        self.app.tasks.track(r)
        self._show()
        while self.root is not None and self.style_job == r["id"]:
            await asyncio.sleep(1)
            got = await Portraits().style_job(self.app.project_id, r["id"])
            if not got.get("ok"):
                self.style_job, m["error"] = "", got.get("error") or "The style job is gone."
                break
            if got["state"] in ("queued", "running"):
                el = self.root.querySelector("#sm-progress") if self.root is not None else None
                m["progress"] = waiting(got)
                if el:
                    el.textContent = m["progress"]
                continue
            self.style_job = ""
            if got["state"] == "cancelled":
                break
            if got["state"] == "failed":
                m["error"] = got.get("error") or "The style couldn't be written."
                break
            res = got.get("result") or {}
            self.passages, self.look_for = res.get("passages") or [], res.get("look_for") or []
            if res.get("error"):
                m["error"] = res["error"][:1].upper() + res["error"][1:]
                break
            self.draft, self._copying, self.marks = res["draft"], True, res.get("marks") or {}
            self.sample = {}
        self._show()

    def _mark(self, key: str) -> str:
        """The "from the story" / "by the AI" tag of an AI-written draft's field (data-tf key)."""
        if not self.marks or self.draft is None:
            return ""
        m = self.marks.get(key if key.startswith(("model.", "border.")) else "style." + key)
        if not m:
            return ""
        if m["by"] == "source":
            return f' <span class="pt-mark src" title="{esc(m["quote"])}">from the story</span>'
        return ' <span class="pt-mark ai" title="Not in your documents: the AI\'s own">by the AI</span>'

    def _ai_head(self) -> str:
        """Above an AI draft: what was read, and what it rests on."""
        if not self.marks or self.draft is None:
            return ""
        if self.passages:
            items = "".join(f"<li>{esc(p['text'])}</li>" for p in self.passages)
            read = (f'<details class="pt-sm-passages"><summary>{len(self.passages)} passage'
                    f'{"s" if len(self.passages) != 1 else ""} from your documents</summary><ol>{items}</ol></details>')
        elif self.maker and self.maker.get("read"):
            read = (f'<p class="pt-sm-error">No passage in your documents mentions '
                    f'{esc(", ".join(self.look_for) or "what you named")}: the style is written from your '
                    'description alone, every part by the AI.</p>')
        else:
            read = ""
        return ('<p class="pt-dim">Written with AI, not saved yet. Each field says where it came from; hover over '
                '<span class="pt-mark src">from the story</span> to see the passage. Try it on an NPC, change '
                'anything, then save.</p>' + read)

    def _try_it(self) -> str:
        if self.library or self.draft is None:
            return ""
        chars = (getattr(self.app, "shell", None) or {}).get("characters") or []
        if not chars:
            return ('<div class="pt-sm-try"><h3>Try it</h3><p class="pt-dim">Make an NPC first to draw a sample '
                    'with this style.</p></div>')
        s = self.sample
        pick = s.get("npc") or chars[0]["id"]
        opts = "".join(f'<option value="{esc(c["id"])}"{" selected" if c["id"] == pick else ""}>{esc(c["name"])}'
                       '</option>' for c in chars)
        running = bool(s.get("job"))
        if running:
            out = (f'<div class="pt-sm-run"><span class="pt-spin"></span><span id="try-progress">'
                   f'{esc(s.get("progress") or "starting")}</span>'
                   '<button class="pt-btn ghost" data-act="try-cancel">Cancel</button></div>')
        elif s.get("candidate"):
            pid = js.encodeURIComponent(self.app.project_id)
            out = (f'<img class="pt-sm-sample" src="/pmedia/p/{pid}/candidate/{js.encodeURIComponent(s["candidate"])}'
                   '.png" alt="Sample portrait">'
                   + (f'<p class="pt-dim">{esc(s["note"])}</p>' if s.get("note") else "")
                   + '<p class="pt-dim">Kept with this NPC\'s portraits, where it can be approved or deleted.</p>')
        elif s.get("error"):
            out = f'<p class="pt-sm-error">{esc(s["error"])}</p>'
        else:
            out = ""
        return ('<div class="pt-sm-try"><h3>Try it</h3><p class="pt-dim">One picture of an NPC drawn with this style '
                'as it is now, saved or not.</p><div class="pt-sm-try-row">'
                f'<label class="pt-setting"><select id="try-npc"{" disabled" if running else ""}>{opts}</select></label>'
                + ("" if running else '<button class="pt-btn" data-act="try"><i class="mdi mdi-brush"></i>Try it</button>')
                + f'</div>{out}</div>')

    async def _try(self) -> None:
        doc = self._read()
        self.draft = doc
        el = self.root.querySelector("#try-npc")
        npc = str(el.value) if el else ""
        r = await Portraits().draw_sample(self.app.project_id, npc, doc, str(uuid.uuid4()))
        if failed(r, "draw a sample"):
            if r.get("field") and self.root is not None:
                f = self.root.querySelector(f'[data-tf="{r["field"].replace("style.", "")}"]')
                if f:
                    f.focus()
            return
        self.sample = {"npc": npc, "job": r["id"], "progress": waiting(r)}
        self.app.tasks.track(r)
        self._redraw_editor()
        while self.root is not None and self.sample.get("job") == r["id"]:
            await asyncio.sleep(1.5)
            got = await Portraits().job(self.app.project_id, r["id"])
            if not got.get("ok"):
                self.sample = {"npc": npc, "error": got.get("error") or "That job is gone."}
                break
            if got["state"] in ("queued", "running"):
                self.sample["progress"] = waiting(got)
                p = self.root.querySelector("#try-progress") if self.root is not None else None
                if p:
                    p.textContent = self.sample["progress"]
                continue
            ids = got.get("candidate_ids") or []
            self.sample = ({"npc": npc, "candidate": ids[0], "note": got.get("note") or ""} if got["state"] == "done"
                           and ids else {"npc": npc, "error": "" if got["state"] == "cancelled" else
                                         got.get("error") or "The sample couldn't be drawn."})
        self._redraw_editor()

    def _redraw_editor(self) -> None:
        """The editor again, keeping what's typed in it."""
        if self.root is None or self.draft is None:
            return
        self.draft = self._read()
        self._show()

    def _editor(self) -> str:
        t = self._template(self.chosen)
        editing = self.draft is not None
        doc = self.draft if editing else t["template"]
        can = self.data.get("can_write")
        ro = "" if editing else " disabled"
        st, m = doc.get("style") or {}, doc["model"]

        def field(key, label, value, wide=False, kind="text", extra=""):
            return (f'<label class="pt-setting{" wide" if wide else ""}"><span><b>{label}</b>{self._mark(key)}</span>'
                    f'<input type="{kind}" data-tf="{key}" value="{esc(value)}"{ro}{extra}></label>')

        def select(key, label, value, options, labels=None):
            opts = "".join(f'<option value="{esc(o)}"{" selected" if o == value else ""}>'
                           f'{esc((labels or {}).get(o, o))}</option>' for o in options)
            return f'<label class="pt-setting"><span><b>{label}</b></span><select data-tf="{key}"{ro}>{opts}</select></label>'

        buttons = []
        if not editing:
            buttons.append('<button class="pt-btn ghost" data-act="export" title="Save this style as a .json file '
                           'to import elsewhere"><i class="mdi mdi-file-export-outline"></i>Export</button>')
        if can and not editing:
            if not self._locked(t):
                buttons.append('<button class="pt-btn primary" data-act="edit"><i class="mdi mdi-pencil-outline"></i>Edit</button>')
            buttons.append('<button class="pt-btn" data-act="copy"><i class="mdi mdi-content-copy"></i>Copy</button>')
            if not t["is_default"] and not self.library:
                buttons.append('<button class="pt-btn" data-act="default"><i class="mdi mdi-star-outline"></i>Make default</button>')
            if not self._locked(t):
                buttons.append('<button class="pt-btn danger" data-act="delete"><i class="mdi mdi-delete-outline"></i>Delete</button>')
        if editing:
            buttons += ['<button class="pt-btn primary" data-act="save"><i class="mdi mdi-content-save-outline"></i>Save</button>',
                        '<button class="pt-btn ghost" data-act="cancel">Cancel</button>']
        note = ('<p class="pt-dim">A preset is shared by every project; an admin changes it in Settings. '
                'Copy it to make your own.'
                + (' <a href="#/portrait-presets">Portrait presets</a>' if self.data.get("is_admin") else "")
                + '</p>' if self._locked(t) and can and not editing else "")
        presets = [x for x in self.data["templates"] if x.get("preset") and x["id"] != t["id"]]
        fallback = ('<label class="pt-setting wide"><span><b>If its model isn\'t installed</b> <small>draw with this '
                    'preset instead</small></span>'
                    f'<select data-tf="fallback"{ro}><option value="">Fail and say so</option>'
                    + "".join(f'<option value="{esc(x["id"])}"{" selected" if x["id"] == doc.get("fallback") else ""}>'
                              f'{esc(x["template"]["name"])}</option>' for x in presets)
                    + '</select></label>')
        return (
            f'<div class="pt-tpl-btns">{"".join(buttons)}</div>{note}{self._ai_head()}'
            '<div class="pt-row2">' + field("name", "Name", doc.get("name", "")) + field("medium", "Medium", st.get("medium", ""))
            + '</div><div class="pt-row2">'
            + "".join(field(k, label + " <small>comma separated</small>", ", ".join(st.get(k) or [])) for k, label in LISTS)
            + '</div><div class="pt-row4">'
            + "".join(field("camera." + k, label, (st.get("camera") or {}).get(k, "")) for k, label in CAMERA)
            + '</div><div class="pt-row2">'
            + field("default_setting", "Setting <small>when the NPC has none</small>", st.get("default_setting", ""))
            + field("default_clothing", "Clothing <small>when the NPC has none</small>", st.get("default_clothing", ""))
            + '</div>' + self._border_fields(doc, ro) + '<h3>Model</h3><div class="pt-row4">'
            + select("model.family", "Family", m["family"], list(self.data["profiles"]), FAMILY_LABEL)
            + field("model.checkpoint", "Checkpoint", m["checkpoint"])
            + field("model.width", "Width", m["width"], kind="number", extra=' step="64" min="512" max="1536"')
            + field("model.height", "Height", m["height"], kind="number", extra=' step="64" min="512" max="1536"')
            + field("model.steps", "Steps", m["steps"], kind="number", extra=' min="1" max="60"')
            + select("model.sampler", "Sampler", m["sampler"], self.data["samplers"])
            + select("model.scheduler", "Scheduler", m["scheduler"], self.data["schedulers"])
            + field("model.cfg", "CFG / guidance", m["cfg"], kind="number", extra=' step="0.1" min="0.1" max="20"')
            + '</div><label class="pt-setting wide"><span><b>Negative prompt</b> <small>SDXL only; the others '
            f'ignore it</small>{self._mark("model.negative")}</span>'
            f'<textarea data-tf="model.negative" rows="3"{ro}>{esc(m.get("negative", ""))}</textarea></label>'
            + fallback + self._try_it())

    def _border_fields(self, doc: dict, ro: str) -> str:
        """The border (BORDERS_AND_TASKS_PLAN.md S-3): the model draws the frame; npc_maker letters the name."""
        b = doc.get("border") or {}
        named = " checked" if b.get("name") else ""
        opts = "".join(f'<option value="{k}"{" selected" if k == (b.get("lettering") or "roman") else ""}>{label}'
                       '</option>' for k, label in LETTERINGS)
        return (
            '<h3>Border</h3>'
            '<label class="pt-setting wide"><span><b>Border</b> <small>the frame drawn around every portrait, e.g. '
            f'a gilt-edged playing card or a carved portrait frame; empty: none</small>{self._mark("border.description")}'
            f'</span><textarea data-tf="border.description" rows="2" maxlength="300"{ro}>'
            f'{esc(b.get("description", ""))}</textarea></label>'
            '<div class="pt-row2"><label class="pt-setting check"><input type="checkbox" data-tf="border.name"'
            f'{named}{ro}><span><b>Name on the border</b><small>lettered by npc_maker on a plate at the foot of the '
            'frame, always spelled right</small></span></label>'
            f'<label class="pt-setting"><span><b>Lettering</b></span><select data-tf="border.lettering"{ro}>{opts}'
            '</select></label></div>')

    # --- reading the form ----------------------------------------------------------
    def _read(self) -> dict:
        doc = copy.deepcopy(self.draft)
        style = doc.setdefault("style", {})
        border = {}
        for el in self.root.querySelectorAll("[data-tf]"):
            key, value = attr(el, "data-tf"), str(el.value or "")
            if key.startswith("border."):
                border[key[7:]] = bool(el.checked) if key == "border.name" else value
            elif key.startswith("model."):
                k = key[6:]
                if k in ("width", "height", "steps"):
                    try:
                        value = int(float(value))
                    except ValueError:
                        pass
                elif k == "cfg":
                    try:
                        value = float(value)
                    except ValueError:
                        pass
                doc["model"][k] = value
            elif key.startswith("camera."):
                style.setdefault("camera", {})[key[7:]] = value
            elif key == "name":
                doc["name"] = value
            elif key == "fallback":
                if value:
                    doc["fallback"] = value
                else:
                    doc.pop("fallback", None)
            elif key in dict(LISTS):
                style[key] = [p.strip() for p in value.split(",") if p.strip()]
            else:
                style[key] = value
        if border.get("description", "").strip():
            doc["border"] = border
        else:
            doc.pop("border", None)                  # no description: no border
        return doc

    # --- events ------------------------------------------------------------------
    def _on_change(self, ev) -> None:
        if str(ev.target.id or "") == "tpl-import":
            files = ev.target.files
            if files.length:
                self._import_file(files.item(0))
            ev.target.value = ""
            return
        if str(ev.target.id or "") == "sm-file" and self.maker is not None:
            self._keep_form()
            self._read_files(ev.target.files)
            return
        if attr(ev.target, "data-tf") == "model.family" and self.draft is not None:
            self.draft = self._read()
            self.draft["model"] = dict(self.data["profiles"][str(ev.target.value)])
            self.root.querySelector("#tpl-edit").innerHTML = self._editor()

    def _on_click(self, ev) -> None:
        pick = closest(ev, "[data-tpl]")
        if pick and self.draft is None:
            self.chosen = attr(pick, "data-tpl")
            if not self.style_job:
                self.maker = None
            self.render()
            return
        act = closest(ev, "[data-act]")
        if not act:
            return
        which = attr(act, "data-act")
        t = self._template(self.chosen)
        if which == "export":
            self._export([t["template"]], t["template"]["name"])
            return
        if which == "export-all":
            docs = self._exportable()
            self._export(docs, ("npc_maker presets" if self.library else "portrait styles") + f" ({len(docs)})")
            return
        if which.startswith("sm-") or which.startswith("try"):
            self._maker_click(which, act)
            return
        if which == "edit":
            self.draft = copy.deepcopy(t["template"])
            self.root.querySelector("#tpl-edit").innerHTML = self._editor()
        elif which == "copy":
            self.draft = copy.deepcopy(t["template"])
            self.draft["name"] = (t["template"]["name"] + " (copy)")[:60]
            self._copying = True
            self.root.querySelector("#tpl-edit").innerHTML = self._editor()
        elif which == "cancel":
            self.draft = None
            self._copying = False
            self.marks, self.sample = {}, {}
            self.render()
        elif which == "save":
            spawn(self._save(), "save portrait style")
        elif which == "default":
            spawn(self._default(t["id"]), "default portrait style")
        elif which == "delete":
            spawn(self._delete(t), "delete portrait style")

    def _maker_click(self, which: str, act) -> None:
        if which == "sm-open":
            if self.draft is not None:
                toast("Save or cancel the style you're editing first.", "warning")
                return
            self.maker = self.maker or {"name": "", "description": "", "look_for": "", "paste": "", "sources": []}
            self._show()
        elif which == "sm-close":
            self.maker = None
            self._show()
        elif which == "sm-drop":
            self._keep_form()
            del self.maker["sources"][int(attr(act, "data-i"))]
            self._show()
        elif which == "sm-go":
            self.passages = []
            spawn(self._make(), "make a style")
        elif which == "sm-retry":
            spawn(self._make(retry=bool(self.passages)), "make a style")
        elif which == "sm-cancel" and self.style_job:
            spawn(Portraits().cancel(self.app.project_id, self.style_job), "cancel the style")
        elif which == "try":
            spawn(self._try(), "try the style")
        elif which == "try-cancel" and self.sample.get("job"):
            spawn(Portraits().cancel(self.app.project_id, self.sample["job"]), "cancel the sample")

    # --- import and export ------------------------------------------------------------
    def _exportable(self) -> list:
        """What Export all saves: the project's own styles (presets come with every install), or in the
        library, every preset."""
        ts = (self.data or {}).get("templates") or []
        return [t["template"] for t in ts if self.library or not t.get("preset")]

    @staticmethod
    def _export(docs: list, name: str) -> None:
        if len(docs) == 1:
            download_json(name, docs[0], "portrait-style")
        else:
            download_json(name, {"schema": "npc_maker.portrait_styles", "version": 1, "styles": docs},
                          "portrait-styles")

    def _import_file(self, f) -> None:
        if int(f.size) > 1024 * 1024:
            toast("That file is over 1 MB: it isn't an exported portrait style.", "error", 7000)
            return
        reader = js.FileReader.new()

        def loaded(*_):
            spawn(self._import(str(reader.result)), "import portrait styles")
        reader.addEventListener("load", create_once_callable(loaded))
        reader.readAsText(f)

    async def _import(self, text: str) -> None:
        if self.draft is not None:
            toast("Save or cancel the style you're editing first.", "warning")
            return
        r = await (Portraits().import_presets(text) if self.library
                   else Portraits().import_styles(self.app.project_id, text))
        if failed(r, "import those styles"):
            return
        names = [m["name"] for m in r["imported"]]
        toast(f'Imported {len(names)}: {", ".join(names)}.' if len(names) > 1 else f"Imported {names[0]}.",
              "success", 6000)
        for note in r.get("notes") or []:
            toast(note[:1].upper() + note[1:] + ".", "warning", 9000)
        await self.load(r["imported"][0]["id"])

    async def _save(self) -> None:
        doc = self._read()
        t = self._template(self.chosen)
        new = self._copying or self._locked(t)
        tid, rev = (None, None) if new else (t["id"], t["revision"])
        r = await (Portraits().save_preset(tid, doc, rev) if self.library
                   else Portraits().save(self.app.project_id, tid, doc, rev))
        if failed(r, "save the portrait style"):
            if r.get("field") and self.root is not None:
                el = self.root.querySelector(f'[data-tf="{r["field"].replace("style.", "")}"]')
                if el:
                    el.focus()
            return
        self._copying = False
        self.maker = None
        toast(f'{r["template"]["name"]} saved.', "success")
        await self.load(r["id"])

    async def _default(self, tid: str) -> None:
        r = await Portraits().set_default(self.app.project_id, tid)
        if not failed(r, "make it the default"):
            await self.load(tid)

    async def _delete(self, t: dict) -> None:
        name = t["template"]["name"]
        ask = (f"Delete the preset {name} for every project? Projects using it go back to the FLUX.2 preset; "
               "portraits already made keep their look." if self.library else
               f"Delete the portrait style {name}? Portraits already made keep their look.")
        if not await message.confirm(ask, title="Delete portrait style", ok_text="Delete", danger=True):
            return
        r = await (Portraits().delete_preset(t["id"]) if self.library
                   else Portraits().delete(self.app.project_id, t["id"]))
        if not failed(r, "delete it"):
            toast(f"{name} deleted.", "success")
            await self.load()


class PresetLibraryView(PortraitStyleView):
    """The app-wide preset library (PRESETS_PLAN.md S-4): admins make, edit, copy and delete; others read."""
    library = True
