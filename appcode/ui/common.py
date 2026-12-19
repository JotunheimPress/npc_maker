"""Browser-side helpers shared by every screen. Runs in Pyodide only.

Import *names* from here (``from ui.common import spawn``), never the module: pytincture's
packager follows only that form, and the other boots a blank page.
"""
from __future__ import annotations

import asyncio
import html
import traceback

import js
from pyodide.ffi import create_proxy

from wapyt import message

APPLICATION = "pantheon"


def spawn(coro, label: str):
    """Run a coroutine detached, but never silently — ensure_future swallows errors."""

    async def _guarded():
        try:
            await coro
        except Exception:  # noqa: BLE001 - last line of defence
            js.console.error(f"[pantheon] {label} failed:\n{traceback.format_exc()}")

    return asyncio.ensure_future(_guarded())


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def md(text: str) -> str:
    """Escape, then light markup: *actions*, **bold**, line breaks."""
    import re

    html = esc(text or "")
    html = re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", html)
    html = re.sub(r"\*([^*\n]+)\*", r'<em class="pt-act">\1</em>', html)
    paras = [p.replace("\n", "<br>") for p in re.split(r"\n{2,}", html.strip())]
    return "".join(f"<p>{p}</p>" for p in paras if p) or "<p></p>"


_TOAST_BORN: dict = {}       # toast id -> when we showed it (ms), to tell a new toast from a fading one


def toast(text: str, kind: str = "info", timeout_ms: int = 4000) -> None:
    """A wapyt toast. Works around wapyt 0.3.1 (message.js `toast`): past four toasts it dismisses the
    oldest element in a loop, and a toast already fading out (gone from its list, still in the page for
    200 ms) can't be dismissed again, so the loop never ends and the page freezes. Toasts that are fading
    (no `data-visible`, and not ones we showed a moment ago, whose `data-visible` comes next frame) are taken
    out of the page first."""
    now = js.Date.now()
    for host in js.document.querySelectorAll(".wapyt-toasts"):
        for el in list(host.children):
            if not el.hasAttribute("data-visible") and now - _TOAST_BORN.get(str(el.id), 0) > 100:
                el.remove()
    for tid in [t for t, born in _TOAST_BORN.items() if now - born > 60_000]:
        del _TOAST_BORN[tid]
    _TOAST_BORN[str(message.toast(text, kind=kind, timeout_ms=timeout_ms))] = now


def failed(result, what: str) -> bool:
    """True (and a toast) when a BFF result is an error: ``if failed(r, "x"): return``.
    A signed-out answer goes back to the login page instead."""
    if isinstance(result, dict) and result.get("ok"):
        return False
    if isinstance(result, dict) and result.get("signed_out"):
        js.window.location.assign(f"/{APPLICATION}/login")
        return True
    error = result.get("error") if isinstance(result, dict) else None
    toast(f"Could not {what}: {error}" if error else f"Could not {what}.", "error", 7000)
    return True


def by_id(element_id: str):
    """``getElementById``; a miss is ``JsNull`` (falsy, but not ``None``)."""
    return js.document.getElementById(element_id)


def attr(element, name: str) -> str:
    """``getAttribute`` as a str ('' when missing). ``dataset`` raises in Pyodide."""
    if not element:
        return ""
    value = element.getAttribute(name)
    return str(value) if value else ""


def closest(event, selector: str):
    target = event.target
    return target.closest(selector) if target and hasattr(target, "closest") else None


def portrait_url(project_id: str, card_id: str, version: str = "") -> str:
    return (f"/pmedia/p/{js.encodeURIComponent(project_id)}/card/{js.encodeURIComponent(card_id)}.png" + (
        f"?v={js.encodeURIComponent(version)}" if version else ""))


def avatar_html(name: str, url: str = "", size: int = 38, cls: str = "") -> str:
    """A round avatar: the image when there is one, else the name's initial on the
    accent — Ember's fallback, so a card without art still has a face in the rail."""
    initial = esc((name or "?").strip()[:1].upper() or "?")
    style = f"width:{size}px;height:{size}px;font-size:{max(12, size // 2.4):.0f}px"
    if url:
        return (f'<span class="pt-ava {cls}" style="{style}">'
                f'<img src="{esc(url)}" alt="" loading="lazy"></span>')
    return f'<span class="pt-ava pt-ava-letter {cls}" style="{style}">{initial}</span>'


def csrf_token() -> str:
    for part in str(js.document.cookie).split(";"):
        name, _, value = part.strip().partition("=")
        if "csrf" in name.lower() and APPLICATION in name.lower():
            return str(js.decodeURIComponent(value))
    for part in str(js.document.cookie).split(";"):
        name, _, value = part.strip().partition("=")
        if "csrf" in name.lower():
            return str(js.decodeURIComponent(value))
    return ""


async def post(url: str, body=None) -> dict:
    """A POST to one of the plain /pmedia routes, with pytincture's CSRF header."""
    import json

    opts = js.Object.new()
    opts.method = "POST"
    opts.credentials = "same-origin"
    if body is not None:
        opts.body = body
    headers = js.Object.new()
    setattr(headers, "X-CSRF-Token", csrf_token())
    opts.headers = headers
    try:
        resp = await js.fetch(url, opts)
        data = json.loads(str(await resp.text()) or "{}")
    except Exception as exc:  # noqa: BLE001
        return {"_error": str(exc)}
    if not resp.ok:
        detail = data.get("detail")
        return {"_error": detail if isinstance(detail, str) else f"HTTP {resp.status}"}
    return data


async def upload_parts(base: str, file, status) -> str:
    """Send a picked file in parts (the server takes at most 8 MiB a request) to
    ``{base}/start`` and ``{base}/<upload>/part``. Returns the upload, or '' after a toast."""
    r = await post(f"{base}/start")
    if r.get("_error"):
        toast(f"Import failed: {r['_error']}", "error", 8000)
        return ""
    upload, part, offset, size = r["upload"], int(r["part_max"]), 0, int(file.size)
    while offset < size:
        status.textContent = f"Uploading… {offset * 100 // size}%"
        r = await post(f"{base}/{upload}/part?offset={offset}", file.slice(offset, min(offset + part, size)))
        if r.get("_error"):
            toast(f"Import failed: {r['_error']}", "error", 8000)
            return ""
        offset = int(r["size"])
    return upload


async def sign_out() -> None:
    """pytincture's logout is a POST that needs the CSRF header, hence a fetch."""
    options = js.Object.new()
    options.method = "POST"
    options.credentials = "same-origin"
    headers = js.Object.new()
    setattr(headers, "X-CSRF-Token", csrf_token())
    options.headers = headers
    try:
        await js.fetch(f"/{APPLICATION}/auth/logout", options)
    except Exception:  # noqa: BLE001
        pass
    js.window.location.assign(f"/{APPLICATION}/login")


def ago(iso: str) -> str:
    """'just now' / '5 min' / '3 h' / 'Oct 12' from an ISO timestamp."""
    if not iso:
        return ""
    try:
        then = js.Date.new(iso).getTime()
    except Exception:  # noqa: BLE001
        return ""
    s = max(0, int((js.Date.now() - then) / 1000))
    if s < 60:
        return "just now"
    if s < 3600:
        return f"{s // 60} min"
    if s < 86400:
        return f"{s // 3600} h"
    return str(js.Date.new(iso).toLocaleDateString(js.undefined, js.JSON.parse('{"month":"short","day":"numeric"}')))


class Listeners:
    """Owns DOM listeners and their proxies, so a screen can drop them all at once."""

    def __init__(self) -> None:
        self._items: list = []

    def on(self, target, name: str, handler) -> None:
        if not target:
            return
        proxy = create_proxy(handler)
        target.addEventListener(name, proxy)
        self._items.append((target, name, proxy))

    def clear(self) -> None:
        for target, name, proxy in self._items:
            try:
                target.removeEventListener(name, proxy)
                proxy.destroy()
            except Exception:  # noqa: BLE001
                pass
        self._items = []


class Modal:
    """Ember's modal: centred panel (max 640 px, 22 px radius) over a blurred backdrop.

    Hand-built rather than wapyt's ModalWindow because Ember's profile has no title bar —
    the cover image runs to the top edge. Esc, a backdrop click and anything carrying
    ``data-close`` close it; ``on_close`` runs once either way.
    """

    def __init__(self, inner_html: str, cls: str = "", on_close=None) -> None:
        self._on_close = on_close
        self.listeners = Listeners()
        self.overlay = js.document.createElement("div")
        self.overlay.className = "pt-modal-veil"
        self.overlay.innerHTML = f'<div class="pt-modal {cls}" role="dialog" aria-modal="true">{inner_html}</div>'
        js.document.body.appendChild(self.overlay)
        self.panel = self.overlay.firstElementChild
        self.listeners.on(self.overlay, "click", self._click)
        self.listeners.on(js.document, "keydown", self._key)
        self.open = True

    def _click(self, ev) -> None:
        if ev.target == self.overlay or closest(ev, "[data-close]"):
            self.close()

    def _key(self, ev) -> None:
        # A wapyt dialog (confirm) on top owns Escape; only close when we are topmost.
        if ev.key == "Escape" and not js.document.querySelector(".wapyt-msg-overlay"):
            self.close()

    def set_html(self, inner_html: str) -> None:
        self.panel.innerHTML = inner_html

    def close(self) -> None:
        if not self.open:
            return
        self.open = False
        self.overlay.remove()
        # close() usually runs inside one of these listeners; destroying the proxy that is
        # executing fails, so release them on the next tick.
        asyncio.get_event_loop().call_soon(self.listeners.clear)
        if self._on_close:
            self._on_close()


# --- shared editor rows: lorebook entries and People (the Studio) ----
# Who may learn an entry in play (models.schema.LORE_VISIBILITY); a stored min_stage survives.
LORE_VISIBILITY = [("public", "Anyone"), ("family", "Family"), ("restricted", "Some people"),
                   ("narrator", "Narrator only (a secret)"), ("undiscovered", "Hidden until found")]


def lore_row(e: dict, i: int) -> str:
    vis = e.get("visibility") or "public"
    if vis not in dict(LORE_VISIBILITY):
        vis = "narrator"                       # an unknown label reads as narrator (schema)
    shown = "".join(f'<option value="{v}"{" selected" if v == vis else ""}>{t}</option>'
                    for v, t in LORE_VISIBILITY)
    pos = e.get("position") or "before_char"
    return (
        f'<div class="pt-rep-row" data-rep="lore" data-idx="{i}">'
        '<div class="pt-lore-top">'
        f'<input type="text" data-lore="keys" value="{esc(", ".join(e.get("keys") or []))}" placeholder="Trigger keys, comma separated. None: found by meaning">'
        f'<label class="pt-check"><input type="checkbox" data-lore="constant"{" checked" if e.get("constant") else ""}>Always</label>'
        f'<select data-lore="position"><option value="before_char"{" selected" if pos == "before_char" else ""}>Before</option>'
        f'<option value="after_char"{" selected" if pos == "after_char" else ""}>After</option></select>'
        f'<select data-lore="visibility" title="Who may learn this in play">{shown}</select>'
        '<button class="pt-mbtn" data-rm="1" title="Remove entry"><i class="mdi mdi-close"></i></button></div>'
        f'<textarea rows="2" data-lore="content" placeholder="One fact, naming its subject…">{esc(e.get("content") or "")}</textarea>'
        '</div>')


def read_lore(root, originals: list) -> list:
    """The entries as edited; fields the editor doesn't show survive from ``originals``."""
    out = []
    for row in root.querySelectorAll('[data-rep="lore"]'):
        idx = attr(row, "data-idx")
        entry = dict(originals[int(idx)]) if idx.isdigit() and int(idx) < len(originals) else {}

        def get(key, row=row):
            return row.querySelector(f'[data-lore="{key}"]')
        entry["keys"] = [k.strip() for k in str(get("keys").value).split(",") if k.strip()]
        entry["content"] = str(get("content").value)
        entry["constant"] = bool(get("constant").checked)
        entry["position"] = str(get("position").value)
        entry["visibility"] = str(get("visibility").value)
        entry.setdefault("enabled", True)
        out.append(entry)
    return out


def person_row(p: dict) -> str:
    """One person in the character's life: name, who they are to them, a line about them."""
    return ('<div class="pt-rep-row" data-rep="person"><div class="pt-beat-top pt-person-top">'
            f'<input type="text" data-person="name" maxlength="60" value="{esc(p.get("name") or "")}" '
            'placeholder="Ron Weasley">'
            f'<input type="text" data-person="relation" maxlength="100" value="{esc(p.get("relation") or "")}" '
            'placeholder="Who they are to {{char}}: close friend, ex">'
            '<button class="pt-mbtn" data-rm="1" title="Remove"><i class="mdi mdi-close"></i></button></div>'
            f'<input type="text" data-person="about" maxlength="300" value="{esc(p.get("about") or "")}" '
            'placeholder="One line about them: funny, loyal, hopeless with paperwork">'
            '</div>')


def read_people(root) -> list:
    out = []
    for row in root.querySelectorAll('[data-rep="person"]'):
        vals = {k: " ".join(str(row.querySelector(f'[data-person="{k}"]').value).split())
                for k in ("name", "relation", "about")}
        if any(vals.values()):
            out.append(vals)
    return out


def download_json(name: str, data: dict, fallback: str = "file") -> None:
    """Save `data` as <name>.json through the browser."""
    import json

    a = js.document.createElement("a")
    a.href = "data:application/json;charset=utf-8," + str(js.encodeURIComponent(json.dumps(data, indent=2)))
    a.download = ("".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in name).strip() or fallback) + ".json"
    js.document.body.appendChild(a)
    a.click()
    a.remove()
