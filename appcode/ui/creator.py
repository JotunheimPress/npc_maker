"""Create with AI (#62): ``#/create-ai`` lists what can be made and the interviews so far;
``#/create-ai/<id>`` is one interview.

The interview is laid out like a chat: the conversation on the left, the **draft** on the
right (a tab on a phone). Each AI question comes with suggested answers as chips, plus You
decide; Skip, Add documents and Generate now sit above the box. Clicking a draft row edits
it by hand (the value becomes yours). After Generate, the box gives way to the review: who
decided what, the dry run's warnings, Import (then Open it) and Download.

Every step that waits on the model is a ``@bff_stream`` (``bff/creator.py``): its progress
lines show in the typing bubble, and the server's interview replaces the page's copy when it
is done. The step runs on the server on its own, so if the stream is cut (pytincture's
stream time limit) or the page is left and reopened, the page shows what it's doing
(``working``) and checks back until it's done. Nothing is kept on the page between visits.
"""
from __future__ import annotations

import asyncio

import js
from pyodide.ffi import create_once_callable
from wapyt import message

from bff.creator import Creator
from ui.common import md
from ui.common import Listeners, ago, attr, by_id, closest, download_json, esc, failed, spawn, toast

STATUS = {"yours": ("yours", "Your answer"), "ai": ("AI", "The AI decided this"),
          "source": ("sources", "Taken from your documents"), "skipped": ("skipped", "Left out"),
          "open": ("", "Not settled yet")}
UNCHECKED = ("AI, not checked", "AI-generated from model knowledge. Not independently verified against source material.")
BASES = {"original": "My own character", "established": "From a book, film or game", "altered": "Alternate version"}
BASIS_TEXTS = ("work", "moment", "changes")
ACCEPT = ".txt,.md,.markdown,.json,.html,.htm,.docx,.pdf"


async def start_ai(app, kind: str, ask_title: bool = True) -> None:
    """Start a Create with AI interview and open it: from the list or the Studio (#63)."""
    title = ""
    if ask_title:
        title = await message.prompt("A working title (optional):", title="Create with AI", value="")
        if title is None:
            return
    r = await Creator().start(app.project_id, kind, title)
    if failed(r, "start that"):
        return
    app.go(f"create-ai/{r['data']['id']}")


class CreatorView:
    def __init__(self, app, arg: str = "") -> None:
        self.app = app
        self.iid = arg
        self.root = None
        self.data: dict = {}
        self.loaded_for = None                 # the project the screen shows (None: still loading)
        self.busy = False
        self.task = None
        self.cast: dict | None = None          # a document's people, waiting to be picked (N3 S-5)
        self.cast_reading = ""                 # the document being read for people
        self.cast_jobs: dict = {}              # job id -> {state, progress, error}
        self.basis: dict | None = None         # what it is based on, as chosen here and not saved yet
        self.basing = False                    # the choice opened again, after the questions began
        self.listeners = Listeners()

    # --- mount -----------------------------------------------------------------
    def mount(self, root) -> None:
        self.root = root
        self.listeners.on(root, "click", self._on_click)
        self.listeners.on(root, "change", self._on_change)
        root.innerHTML = '<div class="pt-page"><div class="pt-skel-hero"></div></div>'
        spawn(self.load(), "create with AI")

    def unmount(self) -> None:
        self.listeners.clear()
        if self.task is not None and not self.task.done():
            self.task.cancel()
        self.root = None

    def on_shell(self, _data) -> None:
        """Another project picked: its interviews, not the last one's (N2_PLAN.md S-7)."""
        if self.root is not None and self.loaded_for is not None and self.app.project_id != self.loaded_for:
            if self.iid:
                self.app.go("create-ai")           # an interview belongs to the project it was started in
            else:
                spawn(self.load(), "create with AI")

    async def load(self) -> None:
        if not self.iid:
            r = await Creator().overview(self.app.project_id)
            if self.root is None or failed(r, "open Create with AI"):
                return
            self.data, self.loaded_for = r, self.app.project_id
            self._render_list()
            return
        r = await Creator().get(self.app.project_id, self.iid)
        if self.root is None:
            return
        if not r.get("ok"):
            self.root.innerHTML = ('<div class="pt-page"><div class="pt-empty">'
                                   f'{esc(r.get("error") or "Could not open that.")}'
                                   '<div><a class="pt-btn" href="#/create-ai">Back</a></div></div></div>')
            return
        self.data, self.loaded_for = r["data"], self.app.project_id
        self._render()
        if self.data.get("working"):
            self.task = spawn(self._watch(self.data["working"]), "check back")

    # --- the list --------------------------------------------------------------
    def _render_list(self) -> None:
        kinds = self.data.get("kinds") or []
        cards = "".join(
            f'<button class="pt-crow" data-start="{esc(k["name"])}"><span class="pt-ava pt-ava-ico" '
            'style="width:44px;height:44px"><i class="mdi mdi-creation"></i></span>'
            f'<span class="pt-crow-txt"><span class="pt-crow-name">Make {esc(k["label"])}</span>'
            f'<span class="pt-crow-sub">About {k["required"]} questions, then more if you like</span></span></button>'
            for k in kinds) or '<p class="pt-dim">Nothing to make yet.</p>'
        if any(k["name"] == "character" for k in kinds):
            cards += ('<label class="pt-crow" data-cast-pick><span class="pt-ava pt-ava-ico" style="width:44px;height:44px">'
                      '<i class="mdi mdi-account-multiple-plus-outline"></i></span>'
                      '<span class="pt-crow-txt"><span class="pt-crow-name">Make a cast from a document</span>'
                      '<span class="pt-crow-sub">It lists the people the document describes; you pick who to '
                      'make, then answer what it doesn\'t say</span></span>'
                      '<input type="file" id="cr-cast-file" hidden '
                      'accept=".txt,.md,.json,.html,.htm,.docx,.pdf"></label>')
        rows = "".join(
            f'<a class="pt-crow" href="#/create-ai/{esc(i["id"])}"><span class="pt-crow-txt">'
            f'<span class="pt-crow-name">{esc(i["title"] or i["kind"])}</span>'
            f'<span class="pt-crow-sub">{esc(i["kind"])} · {i["answered"]} of {i["aspects"]} settled · '
            f'{esc(i["status"])}</span></span><span class="pt-crow-meta">{esc(ago(i["updated_at"]))}</span></a>'
            for i in self.data.get("interviews") or [])
        self.root.innerHTML = (
            '<div class="pt-page"><div class="pt-kicker">talk it through</div>'
            '<h1 class="pt-h1">Create <em>with AI</em></h1>'
            '<p class="pt-lead">The AI asks about what matters, one question at a time, with suggestions. '
            'Give it your own documents to read too. You review everything before it is imported.</p>'
            f'<div class="pt-chatlist">{cards}</div><div id="cr-cast">{self._cast_html()}</div>'
            + (f'<h3 class="pt-sub">Your interviews</h3><div class="pt-chatlist">{rows}</div>' if rows else "")
            + '</div>')

    # --- a cast from one document (N3 S-5) ------------------------------------------
    def _cast_html(self) -> str:
        if self.cast_reading:
            return f'<div class="pt-cast"><span class="pt-spin"></span> Reading {esc(self.cast_reading)} for the people in it…</div>'
        if self.cast_jobs:
            left = sum(1 for j in self.cast_jobs.values() if j["state"] in ("queued", "running"))
            failed_ = [j for j in self.cast_jobs.values() if j["state"] in ("failed", "lost")]
            now = next((j["progress"] for j in self.cast_jobs.values() if j["state"] == "running" and j["progress"]), "")
            return ('<div class="pt-cast">'
                    + (f'<span class="pt-spin"></span> Making {left} more · {esc(now)}' if left else
                       f'Done: {len(self.cast_jobs) - len(failed_)} ready in Your interviews.')
                    + "".join(f'<p class="pt-dim">One couldn\'t be made: {esc(j["error"])}</p>' for j in failed_)
                    + '</div>')
        c = self.cast
        if not c:
            return ""
        if not c["people"]:
            return (f'<div class="pt-cast"><p>{esc(c["name"])} doesn\'t describe anyone to make.</p>'
                    '<button class="pt-btn small ghost" data-cast-close>Close</button></div>')
        rows = "".join(
            f'<label class="pt-cast-row"><input type="checkbox" data-cast-name="{esc(p["name"])}"'
            f'{" checked" if p.get("sure") else ""}><b>{esc(p["name"])}</b>'
            f'<span class="pt-dim">{esc(p.get("line") or "")}{"" if p.get("sure") else " (maybe not a person)"}</span></label>'
            for p in c["people"])
        return (f'<div class="pt-cast"><h3 class="pt-sub">The people in {esc(c["name"])}</h3>'
                '<p class="pt-dim">Tick who to make. Each is read from the document on its own, one at a time. '
                'Detailed asks you what the document doesn\'t say; fast lets the AI fill it, marked as the AI\'s. '
                'Either way, you review and import each one.</p>'
                f'<div class="pt-cast-list">{rows}</div>'
                '<div class="pt-cast-btns">'
                '<button class="pt-btn" data-cast-make="detailed" title="Read the document, then ask me the rest">'
                '<i class="mdi mdi-comment-question-outline"></i>Make them, detailed</button>'
                '<button class="pt-btn" data-cast-make="fast" title="Read the document, then let the AI fill the rest">'
                '<i class="mdi mdi-creation-outline"></i>Make them, fast</button>'
                '<button class="pt-btn ghost" data-cast-close>Cancel</button></div></div>')

    def _cast_render(self) -> None:
        box = by_id("cr-cast")
        if box is not None:
            box.innerHTML = self._cast_html()

    def _cast_file(self, f) -> None:
        reader = js.FileReader.new()

        def loaded(*_):
            url = str(reader.result)
            spawn(self._cast_read(str(f.name), url.split(",", 1)[1] if "," in url else ""), "read a cast document")
        reader.addEventListener("load", create_once_callable(loaded))
        reader.readAsDataURL(f)

    async def _cast_read(self, name: str, b64: str) -> None:
        self.cast, self.cast_reading = None, name
        self._cast_render()
        import asyncio
        r = await Creator().cast_people(self.app.project_id, name, b64)
        if r.get("ok") and r.get("job"):
            self.app.tasks.track({"id": r["job"], "title": f"Reading {name} for people"})
        while self.root is not None and r.get("ok") and r.get("job"):
            await asyncio.sleep(2)
            got = await Creator().cast_jobs(self.app.project_id, [r["job"]])
            if not got.get("ok"):
                r = got
                break
            j = got["jobs"][0]
            if j["state"] == "done":
                r = {"ok": True, **j["cast"]}
            elif j["state"] in ("queued", "running"):
                box = self.root.querySelector(".pt-cast") if self.root is not None else None
                if box is not None and j["progress"]:
                    box.innerHTML = (f'<span class="pt-spin"></span> Reading {esc(name)} for the people in it… '
                                     f'<span class="pt-dim">{esc(j["progress"])}</span>')
            else:
                r = {"ok": False, "error": j["error"] or "it stopped"}
        self.cast_reading = ""
        if self.root is None:
            return
        if failed(r, f"read {name}"):
            self._cast_render()
            return
        self.cast = r
        self._cast_render()

    async def _cast_make(self, mode: str) -> None:
        names = [attr(el, "data-cast-name") for el in self.root.querySelectorAll("[data-cast-name]") if el.checked]
        if not names:
            toast("Tick at least one person.", "info")
            return
        r = await Creator().cast_make(self.app.project_id, self.cast["source_id"], names, mode)
        if self.root is None or failed(r, "start making them"):
            return
        self.cast = None
        self.cast_jobs = {jid: {"state": "queued", "progress": "", "error": ""} for jid in r["jobs"]}
        for jid, who in zip(r["jobs"], names):
            self.app.tasks.track({"id": jid, "title": f"Cast: {who}"})
        toast(f"Making {len(names)}: each appears below when it is ready to review.", "success")
        self._cast_render()
        await self._cast_follow()

    async def _cast_follow(self) -> None:
        import asyncio
        seen_done = 0
        while self.root is not None and any(j["state"] in ("queued", "running") for j in self.cast_jobs.values()):
            await asyncio.sleep(2)
            r = await Creator().cast_jobs(self.app.project_id, list(self.cast_jobs))
            if self.root is None or not r.get("ok"):
                return
            for j in r["jobs"]:
                self.cast_jobs[j["id"]] = j
            done = sum(1 for j in self.cast_jobs.values() if j["state"] == "done")
            if done != seen_done:
                seen_done = done
                await self.load()                    # the new interviews in the list
            else:
                self._cast_render()
        if self.root is not None:
            await self.load()

    async def _start(self, kind: str) -> None:
        await start_ai(self.app, kind)

    # --- one interview ---------------------------------------------------------
    def _render(self) -> None:
        iv = self.data
        title = iv.get("title") or f"Make {iv.get('kind_label', '')}"
        self.root.innerHTML = (
            '<div class="pt-chat has-side"><div class="pt-chatwrap">'
            '<header class="pt-chead">'
            '<a class="pt-ibtn" href="#/create-ai" title="All interviews"><i class="mdi mdi-arrow-left"></i></a>'
            f'<span class="pt-chead-who"><span class="pt-chead-txt"><b>{esc(title)}</b>'
            f'<span class="pt-chead-sub">Create with AI · {esc(iv.get("kind_label", ""))}</span></span></span>'
            '<button class="pt-ibtn pt-cside-toggle" data-side="1" title="The draft"><i class="mdi mdi-file-document-edit-outline"></i></button>'
            '</header>'
            '<div class="pt-msgs" id="cr-msgs"></div>'
            '<div class="pt-inputbar" id="cr-bar"></div></div>'
            '<aside class="pt-cside" id="cr-side"><div class="pt-cside-body" id="cr-draft"></div></aside></div>')
        self._render_msgs()
        self._render_bar()
        self._render_draft()

    def _render_msgs(self) -> None:
        iv = self.data
        out = []
        for t in iv.get("turns") or []:
            who = "user" if t["role"] == "you" else "narrator"
            out.append(f'<div class="pt-msg {who}"><div class="pt-msg-col">'
                       f'<div class="pt-bubble">{md(t["text"])}</div></div></div>')
        if iv.get("sources"):
            names = ", ".join(s["name"] for s in iv["sources"])
            out.append(f'<div class="pt-hint">Documents: {esc(names)}</div>')
        box = by_id("cr-msgs")
        if box:
            box.innerHTML = "".join(out)
            box.scrollTop = box.scrollHeight

    def _render_bar(self) -> None:
        iv = self.data
        bar = by_id("cr-bar")
        if not bar:
            return
        status = iv.get("status")
        if status == "imported":
            made = iv.get("imported") or {}
            bar.innerHTML = (f'<div class="pt-review"><p><b>Imported{": " + esc(made.get("label")) if made.get("label") else ""}.</b></p>'
                             + (f'<a class="pt-btn primary" href="{esc(made["open"])}"><i class="mdi mdi-open-in-app"></i>Open it</a>'
                                if made.get("open") else "") + '</div>')
            return
        if status == "generated":
            rv = iv.get("review") or {}
            rep = rv.get("report") or {}
            counts = {}
            for a in rv.get("aspects") or []:
                k = a["status"] if a["status"] != "open" or a["required"] else "not asked"
                k = "unchecked" if a.get("unchecked") else k
                counts[k] = counts.get(k, 0) + 1
            words = {"yours": "yours", "ai": "by the AI", "source": "from your documents", "skipped": "skipped",
                     "unchecked": "by the AI, not checked", "open": "still open", "not asked": "optional, not asked"}
            said = " · ".join(f"{n} {words[k]}" for k, n in counts.items() if n)
            warn = "".join(f"<li>{esc(w)}</li>" for w in rep.get("warnings") or [])
            bar.innerHTML = (
                '<div class="pt-review"><p><b>Ready to import.</b> ' + esc(rep.get("summary") or "") + '</p>'
                f'<p class="pt-dim">{esc(said)}. The draft on the right shows who decided each part.</p>'
                + (f'<p>Before you import:</p><ul class="pt-warn">{warn}</ul>' if warn else "")
                + '<div class="pt-form-actions"><button class="pt-btn ghost" data-download="1">'
                  '<i class="mdi mdi-download"></i>Download</button>'
                  '<button class="pt-btn primary" data-import="1"><i class="mdi mdi-import"></i>Import</button></div></div>')
            return
        last = (iv.get("turns") or [{}])[-1]
        began = bool(iv.get("current")) or status == "offered"
        chips = "".join(f'<button class="pt-sug" data-opt="{esc(o)}">{esc(o)}</button>'
                        for o in (last.get("options") or []) if last.get("role") == "ai")
        tools = (
            '<div class="pt-rpbar">'
            + ('' if began else '<button class="pt-rpbtn" data-begin="1"><i class="mdi mdi-play"></i>Start the questions</button>')
            + '<label class="pt-rpbtn" title="Text, Markdown, JSON, HTML, Word or PDF: the AI reads it and uses '
              'what it says, and asks about the rest."><i class="mdi mdi-paperclip"></i>Add documents'
              f'<input type="file" id="cr-file" accept="{ACCEPT}" multiple hidden></label>'
            + ('<button class="pt-rpbtn" data-skip="1"><i class="mdi mdi-debug-step-over"></i>Skip</button>' if iv.get("current") else '')
            + '<button class="pt-rpbtn" data-generate="1" title="Stop asking: the AI fills whatever is still open '
              '(marked), then you review it."><i class="mdi mdi-creation"></i>Generate now</button></div>')
        bar.innerHTML = (
            (self._basis_form(began) if not began or self.basing else "")
            + tools + (f'<div class="pt-sugs">{chips}</div>' if chips else "")
            + '<div class="pt-inrow"><textarea id="cr-input" rows="1" placeholder="'
            + ("Your answer…" if began else "Add documents first, or start the questions") + '" aria-label="Your answer"></textarea>'
            '<button class="pt-send" id="cr-send" title="Send"><i class="mdi mdi-send"></i></button></div>')
        inp = by_id("cr-input")
        self.listeners.on(inp, "keydown", self._on_key)

    # --- what they are based on (CHARACTER_BASIS_PLAN.md S-4) --------------------
    def _based(self) -> dict:
        """The choice as it stands here: what is not saved yet, else the interview's."""
        return self.basis or {k: self.data.get(k) or "" for k in ("basis", *BASIS_TEXTS)}

    def _basis_form(self, began: bool) -> str:
        b = self._based()
        now = b["basis"] or "original"
        choices = "".join(
            f'<label><input type="radio" name="cr-basis" value="{k}"{" checked" if k == now else ""}>'
            f'<span>{esc(label)}</span></label>' for k, label in BASES.items())
        fields = ""
        if now != "original":
            def field(key, label, hint, limit):
                return (f'<label class="pt-field"><span>{label}</span><input type="text" id="cr-b-{key}" data-bf="{key}" '
                        f'maxlength="{limit}" value="{esc(b[key])}" placeholder="{hint}"></label>')
            fields = ('<div class="pt-basis-fields">'
                      + field("work", "Which one?", "The Chronicles of Amber", 200)
                      + field("moment", "When in the story? (optional)", "Just after Patternfall", 200)
                      + ('<label class="pt-field"><span>What’s different? (optional)</span><textarea id="cr-b-changes" '
                         'data-bf="changes" rows="2" maxlength="1000" placeholder="Her brother never fell">'
                         f'{esc(b["changes"])}</textarea></label>' if now == "altered" else "")
                      + '</div><p class="pt-dim">The AI often gets details wrong from memory. Adding a document about '
                        'them helps.</p>')
        return ('<fieldset class="pt-radio pt-basis" id="cr-basis"><legend>What are they based on?</legend>'
                f'<div class="pt-basis-pick">{choices}</div>{fields}'
                + ('<button class="pt-rpbtn" data-basis-done="1"><i class="mdi mdi-check"></i>Done</button>' if began else "")
                + '</fieldset>')

    def _basis_row(self) -> str:
        iv = self.data
        now = iv.get("basis") or "original"
        said = BASES.get(now, "") + ("" if now == "original" else ": " + ". ".join(
            iv[k] for k in BASIS_TEXTS if iv.get(k) and (k != "changes" or now == "altered")))
        inside = f'<span class="pt-asp-head"><b>Based on</b></span><span class="pt-asp-val">{esc(said)}</span>'
        if iv.get("status") in ("generated", "imported"):
            return f'<div class="pt-asp still">{inside}</div>'
        return f'<button class="pt-asp" data-basis-edit="1" title="Click to change">{inside}</button>'

    def _read_basis(self) -> dict:
        """The form's values, or what was there when a field isn't shown."""
        b = dict(self._based())
        for key in BASIS_TEXTS:
            el = by_id(f"cr-b-{key}")
            if el:
                b[key] = str(el.value or "").strip()
        return b

    async def _save_basis(self, quiet: bool = False) -> bool:
        """Save the choice if it changed. False when it can't be: no work named, or refused."""
        if by_id("cr-basis"):
            self.basis = self._read_basis()
        b = self.basis
        if b is None or all((self.data.get(k) or "") == v for k, v in b.items()):
            self.basis = None
            return True
        if b["basis"] != "original" and not b["work"]:
            if not quiet:
                toast("Say which book, film or game they come from.", "info")
                if by_id("cr-b-work"):
                    by_id("cr-b-work").focus()
            return False
        r = await Creator().basis(self.app.project_id, self.iid, b["basis"], b["work"], b["moment"], b["changes"])
        if self.root is None or failed(r, "save what they are based on"):
            return False
        if self.basis == b:
            self.basis = None
        self.data = {**self.data, **{k: r["data"][k] for k in ("basis", *BASIS_TEXTS, "aspects")}}
        self._render_draft()
        return True

    async def _basis_then(self, step) -> None:
        """A step that uses the basis: saved first, so the AI is told."""
        if self.busy or not await self._save_basis():
            return
        self.basing = False
        step()

    async def _basis_done(self) -> None:
        if await self._save_basis():
            self.basing = False
            self._render_bar()

    def _begin(self) -> None:
        self.task = spawn(self._run(Creator().begin(self.app.project_id, self.iid), "Thinking of a question"), "begin")

    def _render_draft(self) -> None:
        iv = self.data
        rows = [self._basis_row()]
        for a in iv.get("aspect_list") or []:
            st = (iv.get("aspects") or {}).get(a["key"]) or {"status": "open"}
            tag, why = UNCHECKED if st.get("unchecked") else STATUS.get(st["status"], ("", ""))
            v = st.get("value")
            shown = "; ".join(v) if isinstance(v, list) else (v or "")
            rows.append(
                f'<button class="pt-asp {esc(st["status"])}" data-asp="{esc(a["key"])}" title="Click to edit. {esc(why)}">'
                f'<span class="pt-asp-head"><b>{esc(a["label"])}</b>'
                + ('' if a["required"] else ' <small>optional</small>')
                + (f' <span class="pt-tag" title="{esc(why)}">{esc(tag)}</span>' if tag else '')
                + '</span>'
                + (f'<span class="pt-asp-val">{esc(shown)}</span>' if shown else
                   f'<span class="pt-asp-val pt-dim">{esc(a.get("hint") or "")}</span>')
                + '</button>')
        side = by_id("cr-draft")
        if side:
            side.innerHTML = '<h3 class="pt-sub">The draft</h3>' + "".join(rows)

    # --- steps -----------------------------------------------------------------
    async def _run(self, stream, typing: str = "") -> None:
        """A streamed step: progress in the typing bubble, then the server's interview."""
        if self.busy:
            return
        self.busy = True
        self._live(typing)
        done, error, last = None, "", typing
        try:
            async for ev in stream:
                if not isinstance(ev, dict):
                    continue
                if "progress" in ev:
                    last = str(ev["progress"])
                    if by_id("cr-progress"):
                        by_id("cr-progress").textContent = last
                elif "error" in ev:
                    error = str(ev["error"])
                elif ev.get("done"):
                    done = ev.get("interview")
        except asyncio.CancelledError:
            error = "stopped"
        except Exception:  # noqa: BLE001 — the stream broke off; the step may still be running
            pass
        finally:
            try:
                await stream.aclose()
            except Exception:  # noqa: BLE001
                pass
            self.busy = False
        if self.root is None:
            return
        if done:
            self._show(done)
        elif not error:
            # The stream was cut, not the step: it carries on on the server. Check back.
            if by_id("cr-live"):
                by_id("cr-live").remove()
            await self._watch(last or "Still working")
        else:
            if by_id("cr-live"):
                by_id("cr-live").remove()
            toast(f"That didn't work: {error}" if error != "stopped" else "Stopped: nothing was saved.",
                  "error" if error != "stopped" else "info", 6000)

    def _live(self, text: str) -> None:
        """The typing bubble with a progress line."""
        box = by_id("cr-msgs")
        if box:
            box.insertAdjacentHTML("beforeend", '<div class="pt-msg narrator live" id="cr-live"><div class="pt-msg-col">'
                                   f'<div class="pt-bubble"><span class="pt-typing"><i></i><i></i><i></i></span> '
                                   f'<span id="cr-progress">{esc(text)}</span></div></div></div>')
            box.scrollTop = box.scrollHeight

    def _show(self, iv: dict) -> None:
        self.data = iv
        self._render_msgs()
        self._render_bar()
        self._render_draft()

    async def _watch(self, text: str) -> None:
        """A step still running on the server: show it, and check every few seconds until it's
        done (the server clears `working` when it saves, or when nothing is running)."""
        if self.busy:
            return
        self.busy = True
        iid = self.iid
        self._live(text)
        try:
            while True:
                await asyncio.sleep(3)
                if self.root is None or self.iid != iid:
                    return
                r = await Creator().get(self.app.project_id, iid)
                if self.root is None:
                    return
                if not r.get("ok"):
                    failed(r, "check on that")
                    return
                iv = r["data"]
                if not iv.get("working"):
                    self.busy = False
                    self._show(iv)
                    return
                if by_id("cr-progress"):
                    by_id("cr-progress").textContent = iv["working"]
        except asyncio.CancelledError:
            return
        finally:
            self.busy = False

    def _say(self, text: str, action: str = "answer") -> None:
        if self.busy:
            return
        if action == "answer" and text.strip():
            box = by_id("cr-msgs")
            if box:
                box.insertAdjacentHTML("beforeend", '<div class="pt-msg user"><div class="pt-msg-col">'
                                       f'<div class="pt-bubble">{md(text)}</div></div></div>')
        self.task = spawn(self._run(Creator().answer(self.app.project_id, self.iid, text, action), "Noting that down"), "answer")

    def _send(self) -> None:
        inp = by_id("cr-input")
        text = str(inp.value or "").strip() if inp else ""
        if not text:
            return
        inp.value = ""
        if not self.data.get("current") and self.data.get("status") == "asking":
            toast("Start the questions first, or add documents.", "info")
            inp.value = text
            return
        self._say(text)

    def _read_files(self, files) -> None:
        """Each file read as base64 and sent: read, digested, used to fill what it settles."""
        queue = [files.item(i) for i in range(files.length)]

        def next_file():
            if not queue:
                return
            f = queue.pop(0)
            reader = js.FileReader.new()

            def loaded(*_):
                url = str(reader.result)
                b64 = url.split(",", 1)[1] if "," in url else ""
                spawn(self._source(str(f.name), b64, next_file), "add a document")
            reader.addEventListener("load", create_once_callable(loaded))
            reader.readAsDataURL(f)
        next_file()

    async def _source(self, name: str, b64: str, then) -> None:
        await self._run(Creator().add_source(self.app.project_id, self.iid, name, b64), f"Reading {name}")
        then()

    async def _edit(self, key: str) -> None:
        a = next((x for x in self.data.get("aspect_list") or [] if x["key"] == key), None)
        if a is None or self.busy:
            return
        st = (self.data.get("aspects") or {}).get(key) or {}
        v = st.get("value")
        now = "\n".join(v) if isinstance(v, list) else (v or "")
        how = (" One of: " + ", ".join(a["choices"]) + "." if a["shape"] == "choice" else
               " One per line." if a["shape"] == "list" else "")
        new = await message.prompt(f"{a['label']}.{how} Leave it empty to ask about it again.", title="Edit the draft",
                                   value=now)
        if new is None:
            return
        value = [x.strip() for x in str(new).splitlines() if x.strip()] if a["shape"] == "list" else str(new).strip()
        r = await Creator().edit(self.app.project_id, self.iid, key, value)
        if failed(r, "change that"):
            return
        self.data = r["data"]
        self._render_draft()

    async def _import(self) -> None:
        r = await Creator().do_import(self.app.project_id, self.iid)
        if failed(r, "import it"):
            return
        self.data = r["data"]
        spawn(self.app.refresh(), "shell")
        made = self.data.get("imported") or {}
        if made.get("open"):
            # Straight to what was made: a character's edit screen (user, 2026-12-04: "when confirming the import,
            # go to the edit character screen", no toast; the toast had covered the Open it button).
            js.window.location.hash = made["open"]
            return
        self._render_bar()                         # "Imported: <name>." when there's nothing to open

    async def _download(self) -> None:
        r = await Creator().files(self.app.project_id, self.iid)
        if failed(r, "download it"):
            return
        d = r["data"]
        download_json(f"{d.get('title') or d['kind']}-npc_maker-import.json", d, "import")

    # --- events ----------------------------------------------------------------
    def _on_key(self, ev) -> None:
        if ev.key == "Enter" and not ev.shiftKey and not ev.isComposing:
            ev.preventDefault()
            self._send()

    def _on_change(self, ev) -> None:
        el = ev.target
        if attr(el, "id") == "cr-file" and el.files.length:
            self._read_files(el.files)
            el.value = ""
        elif attr(el, "name") == "cr-basis":
            self.basis = {**self._read_basis(), "basis": str(el.value)}
            self._render_bar()
            spawn(self._save_basis(quiet=True), "save what they are based on")
        elif attr(el, "data-bf"):
            spawn(self._save_basis(quiet=True), "save what they are based on")
        elif attr(el, "id") == "cr-cast-file" and el.files.length:
            self._cast_file(el.files.item(0))
            el.value = ""

    def _on_click(self, ev) -> None:
        s = closest(ev, "[data-start]")
        if s:
            spawn(self._start(attr(s, "data-start")), "start")
            return
        m = closest(ev, "[data-cast-make]")
        if m:
            spawn(self._cast_make(attr(m, "data-cast-make")), "make a cast")
            return
        if closest(ev, "[data-cast-close]"):
            self.cast = None
            self._cast_render()
            return
        if closest(ev, "#cr-send"):
            self._send()
        elif closest(ev, "[data-begin]"):
            spawn(self._basis_then(self._begin), "begin")
        elif closest(ev, "[data-basis-edit]"):
            if not self.busy:
                self.basing = True
                self._render_bar()
                by_id("cr-side").classList.remove("open")
        elif closest(ev, "[data-basis-done]"):
            spawn(self._basis_done(), "save what they are based on")
        elif closest(ev, "[data-skip]"):
            self._say("", "skip")
        elif closest(ev, "[data-generate]"):
            spawn(self._basis_then(lambda: self._say("", "generate")), "generate")
        elif closest(ev, "[data-import]"):
            spawn(self._import(), "import")
        elif closest(ev, "[data-download]"):
            spawn(self._download(), "download")
        elif closest(ev, "[data-side]"):
            by_id("cr-side").classList.toggle("open")
        else:
            o = closest(ev, "[data-opt]")
            if o:
                opt = attr(o, "data-opt")
                self._say(opt, "decide" if opt == "You decide" else "answer")
                return
            a = closest(ev, "[data-asp]")
            if a:
                spawn(self._edit(attr(a, "data-asp")), "edit")
