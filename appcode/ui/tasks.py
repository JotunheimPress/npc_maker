"""The Tasks panel (BORDERS_AND_TASKS_PLAN.md S-5): the project's queued, running and finished jobs.

A Tasks button in the top bar shows how many are waiting or running, and opens the panel. Screens that start
a job hand it to `track`, so its id is remembered (localStorage, per project) and a restart that loses it
can say so (D-11). While the panel is open, or one of your jobs is unfinished, the list is asked for every
POLL_MS; otherwise not at all (D-12). When one of yours ends, a toast says so.
"""
from __future__ import annotations

import asyncio
import json

import js

from bff.tasks import Tasks
from ui.common import attr, by_id, closest, esc, failed, spawn, toast

POLL_MS = 2000
KNOWN_MAX = 50
ICON = {"portrait": "mdi-brush", "style": "mdi-auto-fix", "cast-people": "mdi-account-search-outline",
        "cast-person": "mdi-account-plus-outline", "npc-from-brief": "mdi-account-plus-outline"}


def waiting(job: dict) -> str:
    """"Waiting (2 ahead)", "Running: drawing", … for a job view or a task row."""
    state = job.get("state", "")
    if state == "queued":
        n = int(job.get("ahead") or 0)
        return f"Waiting ({n} ahead)" if n else "Waiting"
    if state == "running":
        return "Running" + (f": {job['progress']}" if job.get("progress") else "")
    if state == "failed":
        return "Failed" + (f": {job['error']}" if job.get("error") else "")
    if state == "lost":
        return "Lost when npc_maker restarted: start it again"
    return {"done": "Done", "cancelled": "Cancelled"}.get(state, state.capitalize())


class TasksPanel:
    def __init__(self, app) -> None:
        self.app = app
        self.open = False
        self.rows: list = []
        self.lost: list = []
        self.states: dict = {}            # job id -> last state seen, for the "it ended" toast
        self._polling = False

    # --- what this browser remembers (D-11) -------------------------------------
    def _key(self) -> str:
        return f"npc_maker.tasks.{self.app.project_id}"

    def _known(self) -> dict:
        try:
            got = json.loads(str(js.window.localStorage.getItem(self._key()) or "{}"))
            return got if isinstance(got, dict) else {}
        except Exception:  # noqa: BLE001 - private windows, or a damaged value
            return {}

    def _remember(self, known: dict) -> None:
        try:
            keep = dict(list(known.items())[-KNOWN_MAX:])
            js.window.localStorage.setItem(self._key(), json.dumps(keep))
        except Exception:  # noqa: BLE001
            pass

    def track(self, job: dict) -> None:
        """A screen started `job` (a BFF job view): remember it and follow the queue."""
        if not isinstance(job, dict) or not job.get("id"):
            return
        known = self._known()
        known[job["id"]] = job.get("title") or "A task"
        self._remember(known)
        self.states[job["id"]] = job.get("state", "queued")
        self.kick()

    # --- polling ----------------------------------------------------------------
    def kick(self) -> None:
        if not self._polling:
            self._polling = True
            spawn(self._poll(), "tasks")

    async def _poll(self) -> None:
        try:
            while True:
                await self.refresh()
                mine_unfinished = any(r["mine"] and r["state"] in ("queued", "running") for r in self.rows)
                if not (self.open or mine_unfinished):
                    return
                await asyncio.sleep(POLL_MS / 1000)
        finally:
            self._polling = False

    async def refresh(self) -> None:
        if not self.app.project_id:
            return
        known = self._known()
        r = await Tasks().list(self.app.project_id, list(known))
        if not isinstance(r, dict) or not r.get("ok"):
            return
        self.rows, self.lost = r["tasks"], [(jid, known.get(jid, "A task")) for jid in r.get("lost") or []]
        for row in self.rows:
            if not row["mine"]:
                continue
            before = self.states.get(row["id"])
            if before in ("queued", "running") and row["state"] in ("done", "failed"):
                if row["state"] == "done":
                    toast(f'Done: {row["title"]}. Open it from Tasks.', "success", 6000)
                else:
                    toast(f'Failed: {row["title"]}: {row["error"] or "no reason given"}', "error", 9000)
            self.states[row["id"]] = row["state"]
        live = {row["id"] for row in self.rows} | {jid for jid, _ in self.lost}
        self._remember({k: v for k, v in known.items() if k in live})       # forget what the server forgot
        self._badge(r.get("active", 0))
        if self.open:
            self._render()

    # --- drawing ----------------------------------------------------------------
    def button(self) -> str:
        return ('<button class="pt-btn ghost pt-tasks-btn" id="pt-tasks-btn" title="Tasks: queued, running and '
                'finished jobs"><i class="mdi mdi-format-list-checks"></i><span class="pt-tasks-txt">Tasks</span>'
                '<b class="pt-badge" id="pt-tasks-n" hidden></b></button>')

    def shell(self) -> str:
        return '<aside class="pt-tasks" id="pt-tasks" hidden></aside>'

    def _badge(self, n: int) -> None:
        b = by_id("pt-tasks-n")
        if b is not None:
            b.textContent = str(n)
            b.hidden = not n

    def _row(self, row: dict) -> str:
        state = row["state"]
        actions = ""
        if row["mine"] and state in ("queued", "running"):
            actions += f'<button class="pt-btn ghost sm" data-task-cancel="{esc(row["id"])}">Cancel</button>'
        if row.get("link") and state == "done":
            actions += f'<a class="pt-btn sm" href="{esc(row["link"])}" data-task-open>Open</a>'
        who = "" if row["mine"] else '<small class="pt-dim"> · another GM\'s</small>'
        return (f'<li class="pt-task {state}"><i class="mdi {ICON.get(row["kind"], "mdi-cog-outline")}"></i>'
                f'<div class="pt-task-body"><b>{esc(row["title"])}</b>{who}'
                f'<small>{esc(waiting(row))}</small>'
                + (f'<small class="pt-dim">{esc(row["note"])}</small>' if row.get("note") else "")
                + f'</div><div class="pt-task-act">{actions}</div></li>')

    def _render(self) -> None:
        panel = by_id("pt-tasks")
        if panel is None:
            return
        live = [r for r in self.rows if r["state"] in ("queued", "running")]
        ended = [r for r in self.rows if r["state"] not in ("queued", "running")]
        lost = "".join(self._row({"id": jid, "kind": "", "title": title, "state": "lost", "mine": True})
                       for jid, title in self.lost)
        body = ("".join(self._row(r) for r in live) or '<li class="pt-dim pt-task-none">Nothing waiting or running.</li>')
        done = "".join(self._row(r) for r in ended) + lost
        panel.innerHTML = (
            '<div class="pt-tasks-head"><h2>Tasks</h2>'
            '<button class="pt-ibtn" data-task-close title="Close"><i class="mdi mdi-close"></i></button></div>'
            '<p class="pt-dim">One job runs at a time, in the order started: portraits, casts and styles share '
            'the GPU. Finished ones stay for an hour.</p>'
            f'<h3>Now</h3><ul class="pt-task-list">{body}</ul>'
            + (f'<h3>Finished</h3><ul class="pt-task-list">{done}</ul>'
               + ('<button class="pt-btn ghost sm" data-task-clear>Clear lost</button>' if self.lost else "")
               if done else ""))

    # --- events (from the app's click handler) -----------------------------------
    def on_click(self, ev) -> bool:
        """True when the click was the panel's."""
        if closest(ev, "#pt-tasks-btn"):
            self.toggle()
            return True
        if closest(ev, "[data-task-close]"):
            self.toggle(False)
            return True
        c = closest(ev, "[data-task-cancel]")
        if c:
            spawn(self._cancel(attr(c, "data-task-cancel")), "cancel task")
            return True
        if closest(ev, "[data-task-clear]"):
            known = self._known()
            self._remember({k: v for k, v in known.items() if k not in {jid for jid, _ in self.lost}})
            self.lost = []
            self._render()
            return True
        if closest(ev, "[data-task-open]"):
            self.toggle(False)          # the link itself navigates
        return False

    def toggle(self, show: bool | None = None) -> None:
        self.open = (not self.open) if show is None else show
        panel = by_id("pt-tasks")
        if panel is not None:
            panel.hidden = not self.open
        if self.open:
            self._render()
            spawn(self.refresh(), "tasks")        # now, not at the poller's next turn
            self.kick()

    async def _cancel(self, job_id: str) -> None:
        r = await Tasks().cancel(self.app.project_id, job_id)
        if not failed(r, "cancel it"):
            await self.refresh()
