"""BFF: the Tasks panel (BORDERS_AND_TASKS_PLAN.md S-5): a project's queued, running and finished jobs.

Everyone in the project sees its jobs, so they can tell why theirs waits (D-10); only your own can be
cancelled. Jobs live in services/jobs.py, in memory: after a restart the page asks about the ids it
remembers, and those come back `lost` (D-11).
"""
from __future__ import annotations

from pytincture.dataclass import backend_for_frontend

KNOWN_MAX = 50


def _failed(exc) -> dict:
    from fastapi import HTTPException
    if isinstance(exc, HTTPException):
        return {"ok": False, "error": str(exc.detail), "signed_out": exc.status_code == 401}
    return {"ok": False, "error": "The task list can't be read right now."}


def _link(job) -> str:
    """Where its result is: the link it was started with, else the NPC it made."""
    if job.link and not (job.link == "#/create-ai" and (job.result or {}).get("npc_id")):
        return job.link
    npc = (job.result or {}).get("npc_id")
    return f"#/create/{npc}" if npc else job.link


@backend_for_frontend
class Tasks:
    def __init__(self, _user: dict = None) -> None:
        self._user = _user or {}

    async def _access(self, project_id: str, need: str = "read"):
        import main
        from pantheon_web.auth import ctx_for

        cur = await ctx_for(self._user)
        if cur is None:
            from fastapi import HTTPException
            raise HTTPException(401, "not signed in")
        self._me = cur.user.id
        return await main._project_access(project_id or "", cur, need)

    def _row(self, job) -> dict:
        from services import jobs
        mine = job.owner == self._me
        return {"id": job.id, "kind": job.kind, "title": job.title or job.kind, "state": job.state,
                "progress": job.progress, "error": job.error, "ahead": jobs.ahead(job), "mine": mine,
                "link": _link(job) if mine else "", "created_at": job.created_at, "finished_at": job.finished_at,
                "note": str((job.result or {}).get("note") or "")}

    async def list(self, project_id: str, known_ids: list | None = None) -> dict:
        """The project's jobs (unfinished first, in queue order), plus any of `known_ids` (the page's own,
        remembered) that a restart lost."""
        from services import jobs
        try:
            await self._access(project_id)
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
        rows = [self._row(j) for j in jobs.listing(project_id)]
        seen = {r["id"] for r in rows}
        lost = []
        for jid in [str(x) for x in (known_ids or [])][:KNOWN_MAX]:
            j = jobs.get(jid)
            if jid not in seen and j is not None and j.state == "lost":
                lost.append(jid)
        return {"ok": True, "tasks": rows, "lost": lost,
                "active": sum(1 for r in rows if r["state"] in ("queued", "running")),
                "mine_active": sum(1 for r in rows if r["mine"] and r["state"] in ("queued", "running"))}

    async def cancel(self, project_id: str, job_id: str) -> dict:
        """Cancel one of your own jobs in this project."""
        from services import jobs
        try:
            await self._access(project_id, "write")
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
        job = jobs.get(job_id)
        if job is None or job.project_id != project_id or job.owner != self._me:
            return {"ok": False, "error": "Only your own jobs can be cancelled here."}
        return {"ok": True, "task": self._row(await jobs.cancel(job))}
