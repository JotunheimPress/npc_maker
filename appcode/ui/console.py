"""The chat test console (N2_PLAN.md S-9, D-14): a side panel to talk to an NPC and see how they play.

Opened by **Test** on the profile or in the Studio. The scratch persona (a name and one line) and the
conversation live in this panel only: closing it, or leaving the page, keeps nothing. Each turn sends the
whole conversation (bff/console.py), and the reply streams in.
"""
from __future__ import annotations

import js

from bff.console import Console
from ui.common import Listeners, closest, esc, spawn

_OPEN = None             # one console at a time


def open_console(app, card_id: str, name: str, opener: str = "") -> None:
    global _OPEN
    if _OPEN is not None:
        _OPEN.close()
    _OPEN = ConsolePanel(app, card_id, name, opener)


class ConsolePanel:
    def __init__(self, app, card_id: str, name: str, opener: str = "") -> None:
        self.app, self.card_id, self.name = app, card_id, name
        self.project_id = app.project_id
        self.turns: list = [{"role": "npc", "text": opener}] if opener.strip() else []
        self.busy = False
        self.task = None
        self.listeners = Listeners()
        self.el = js.document.createElement("aside")
        self.el.className = "pt-console"
        self.el.setAttribute("aria-label", f"Test {name}")
        self.el.innerHTML = (
            '<header class="pt-con-head"><span class="pt-con-title"><b>Test ' + esc(name) + '</b>'
            '<small>A scratch conversation: nothing is kept.</small></span>'
            '<button class="pt-ibtn" data-con-close="1" title="Close (keeps nothing)"><i class="mdi mdi-close"></i></button>'
            '</header>'
            '<div class="pt-con-who">'
            '<input id="con-name" maxlength="60" placeholder="Who is talking to them" value="A stranger">'
            '<input id="con-line" maxlength="300" placeholder="One line about them (optional)"></div>'
            '<div class="pt-con-msgs" id="con-msgs"></div>'
            '<div class="pt-con-note" id="con-note"></div>'
            '<form class="pt-con-say" id="con-form"><textarea id="con-text" rows="2" maxlength="4000" '
            'placeholder="Say something…"></textarea>'
            '<button class="pt-btn primary" id="con-send" type="submit"><i class="mdi mdi-send"></i></button></form>')
        js.document.body.appendChild(self.el)
        self.listeners.on(self.el, "click", self._click)
        self.listeners.on(self.el.querySelector("#con-form"), "submit", self._submit)
        self.listeners.on(self.el.querySelector("#con-text"), "keydown", self._key)
        self._render()
        self.el.querySelector("#con-text").focus()

    # --- render ----------------------------------------------------------------
    def _render(self, live: str = "") -> None:
        rows = "".join(
            f'<div class="pt-con-msg {"me" if t["role"] == "user" else "them"}">{esc(t["text"])}</div>'
            for t in self.turns)
        if live is not None and self.busy:
            rows += f'<div class="pt-con-msg them live">{esc(live) or "…"}</div>'
        box = self.el.querySelector("#con-msgs")
        box.innerHTML = rows or f'<p class="pt-dim">Say something to {esc(self.name)}.</p>'
        box.scrollTop = box.scrollHeight

    def _note(self, text: str) -> None:
        self.el.querySelector("#con-note").textContent = text

    # --- events ----------------------------------------------------------------
    def _click(self, ev) -> None:
        if closest(ev, "[data-con-close]"):
            self.close()

    def _key(self, ev) -> None:
        if ev.key == "Enter" and not ev.shiftKey:
            ev.preventDefault()
            self._send()

    def _submit(self, ev) -> None:
        ev.preventDefault()
        self._send()

    def _send(self) -> None:
        box = self.el.querySelector("#con-text")
        text = str(box.value or "").strip()
        if self.busy or not text:
            return
        box.value = ""
        self.turns.append({"role": "user", "text": text})
        self.task = spawn(self._reply(), "test reply")

    async def _reply(self) -> None:
        persona = {"name": str(self.el.querySelector("#con-name").value or "").strip() or "A stranger",
                   "line": str(self.el.querySelector("#con-line").value or "").strip()}
        self.busy = True
        self._note("")
        got = ""
        self._render(got)
        error = ""
        try:
            async for ev in Console().reply(self.project_id, self.card_id, persona, list(self.turns)):
                if not isinstance(ev, dict):
                    continue
                if "text" in ev:
                    got += str(ev["text"])
                    if self.el.isConnected:
                        self._render(got)
                elif ev.get("dropped"):
                    self._note(f"The oldest {ev['dropped']} lines no longer fit; they were left out.")
                elif "error" in ev:
                    error = str(ev["error"])
        except Exception as exc:  # noqa: BLE001 - the stream broke off
            error = error or f"the reply broke off ({exc})"
        finally:
            self.busy = False
        if not self.el.isConnected:
            return
        if got.strip() and not error:
            self.turns.append({"role": "npc", "text": got.strip()})
        elif not error:
            error = "no reply came; try again"
        if error:
            mine = self.turns.pop()               # their line goes back in the box, to try again
            self.el.querySelector("#con-text").value = mine["text"]
            self._note(error[:1].upper() + error[1:])
        self._render()

    def close(self) -> None:
        global _OPEN
        if self.task is not None and not self.task.done():
            self.task.cancel()
        self.listeners.clear()
        self.el.remove()
        self.turns = []
        if _OPEN is self:
            _OPEN = None
