"""BFF: a project's portrait templates (N3_PLAN.md S-1, D-3), for ui/portraits.py, and portrait jobs and
candidates (S-4, D-6, D-7), for the Studio.

Everyone in the project reads templates; owner and editor change them, draw portraits, and approve one (D-10).
Holds nothing between calls: a job lives in services/jobs.py, shared with /api/v1.
"""
from __future__ import annotations

from pytincture.dataclass import backend_for_frontend


def _failed(exc) -> dict:
    from fastapi import HTTPException

    from services import cast_store, portrait_templates
    if isinstance(exc, HTTPException):
        return {"ok": False, "error": str(exc.detail), "signed_out": exc.status_code == 401}
    if isinstance(exc, portrait_templates.TemplateError):
        return {"ok": False, "error": str(exc), "field": exc.field}
    if isinstance(exc, cast_store.NotFound):
        what = str(exc).replace("no such ", "") or "template"
        return {"ok": False, "error": f"That {what} no longer exists."}
    if isinstance(exc, cast_store.Archived):
        return {"ok": False, "error": "This NPC is archived: restore it to change it."}
    if isinstance(exc, cast_store.Stale):
        return {"ok": False, "error": "Someone changed this template meanwhile; reopen it to see theirs.",
                "stale": True}
    if isinstance(exc, ValueError):
        return {"ok": False, "error": str(exc)[:1].upper() + str(exc)[1:]}
    return {"ok": False, "error": "The cast database can't be reached right now; nothing was changed.",
            "unavailable": True}


def _queued(start, view) -> dict:
    """A job started on the queue, or why not (BORDERS_AND_TASKS_PLAN.md D-7)."""
    from services import jobs
    try:
        return view(start())
    except jobs.QueueFull as exc:
        return {"ok": False, "error": str(exc)[:1].upper() + str(exc)[1:] + "."}


@backend_for_frontend
class Portraits:
    def __init__(self, _user: dict = None) -> None:
        self._user = _user or {}

    async def _access(self, project_id: str, need: str):
        import main
        from pantheon_web.auth import ctx_for

        cur = await ctx_for(self._user)
        if cur is None:
            from fastapi import HTTPException
            raise HTTPException(401, "not signed in")
        self._me = cur.user.id
        self._admin = cur.user.role == "admin"
        return await main._project_access(project_id or "", cur, need)

    async def _signed_in(self, admin: bool = False):
        """Any signed-in account; with `admin`, only an admin (the preset library, PRESETS_PLAN.md D-1)."""
        from fastapi import HTTPException

        from pantheon_web.auth import ctx_for
        cur = await ctx_for(self._user)
        if cur is None:
            raise HTTPException(401, "not signed in")
        if admin and cur.user.role != "admin":
            raise HTTPException(403, "only an admin changes portrait presets")
        return cur

    async def templates(self, project_id: str) -> dict:
        """The templates (the built-in first), the default, whether you may change them, and the model
        profiles that ship, for the editor's model picker."""
        import main
        from services import portrait_templates as pt
        try:
            a = await self._access(project_id, "read")
            got = await main.portrait_templates(project_id)
        except Exception as exc:  # noqa: BLE001 - every failure is an answer the page shows
            return _failed(exc)
        return {"ok": True, **got, "can_write": a.can("write"), "is_admin": self._admin, "profiles": pt.PROFILES,
                "samplers": list(pt.SAMPLERS), "schedulers": list(pt.SCHEDULERS), "built_in_id": pt.BUILT_IN_ID}

    async def save(self, project_id: str, template_id: str | None, template: dict, revision: int | None) -> dict:
        """A new template (no id) or an edit at `revision`."""
        import main
        try:
            await self._access(project_id, "write")
            return {"ok": True, **await main.save_portrait_template(project_id, template_id or None, template,
                                                                     revision)}
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)

    async def import_styles(self, project_id: str, text: str) -> dict:
        """Styles from an exported file, made new styles of the project; nothing is overwritten."""
        import main
        try:
            await self._access(project_id, "write")
            return {"ok": True, **await main.import_portrait_templates(project_id, text)}
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)

    async def import_presets(self, text: str) -> dict:
        """Admins: styles from an exported file, made new presets."""
        import main
        try:
            await self._signed_in(admin=True)
            return {"ok": True, **await main.import_portrait_templates("", text, presets=True)}
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)

    async def delete(self, project_id: str, template_id: str) -> dict:
        import main
        try:
            await self._access(project_id, "write")
            await main.delete_portrait_template(project_id, template_id)
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
        return {"ok": True}

    async def set_default(self, project_id: str, template_id: str) -> dict:
        import main
        try:
            await self._access(project_id, "write")
            return {"ok": True, **await main.set_default_portrait_template(project_id, template_id)}
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)

    # --- the preset library (PRESETS_PLAN.md S-4): admins change it ------------------
    async def presets(self) -> dict:
        """The library, as `templates` gives a project's list, for the admins' editor."""
        import main
        from services import portrait_templates as pt
        try:
            cur = await self._signed_in()
            got = await main.portrait_presets()
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
        return {"ok": True, "default": "", "templates": got, "can_write": cur.user.role == "admin",
                "is_admin": cur.user.role == "admin", "library": True, "profiles": pt.PROFILES,
                "samplers": list(pt.SAMPLERS), "schedulers": list(pt.SCHEDULERS), "built_in_id": pt.BUILT_IN_ID}

    async def save_preset(self, preset_id: str | None, template: dict, revision: int | None) -> dict:
        import main
        try:
            await self._signed_in(admin=True)
            return {"ok": True, **await main.save_portrait_preset(preset_id or None, template, revision)}
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)

    async def delete_preset(self, preset_id: str) -> dict:
        import main
        try:
            await self._signed_in(admin=True)
            await main.delete_portrait_preset(preset_id)
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
        return {"ok": True}

    # --- portrait jobs and candidates (S-4) ---------------------------------------
    @staticmethod
    def _job(job) -> dict:
        from services import jobs
        return {"ok": True, "id": job.id, "state": job.state, "progress": job.progress, "error": job.error,
                "title": job.title, "link": job.link, "ahead": jobs.ahead(job),
                "candidate_ids": list((job.result or {}).get("candidate_ids") or []),
                "note": str((job.result or {}).get("note") or "")}

    async def draw(self, project_id: str, npc_id: str, count: int = 2, prompt: str = "",
                   template_id: str = "", request_id: str = "") -> dict:
        """Start drawing `count` candidates of a saved NPC; poll `job`."""
        import main
        from services import jobs
        try:
            a = await self._access(project_id, "write")
            count = int(count)
            if not 1 <= count <= main.COUNT_MAX:
                return {"ok": False, "error": f"Draw 1 to {main.COUNT_MAX} at a time."}
            n = await main._db_raw(lambda: main._store().npc(project_id, npc_id))
            await main.template_for(project_id, template_id or None)
            await main.prune_candidates()
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
        me = self._me

        async def run(job):
            return await main.draw_portraits(job, a.project_id, npc_id, me, template_id or None,
                                             (prompt or "").strip() or None, count)
        # Queued behind whatever runs (BORDERS_AND_TASKS_PLAN.md D-7); the Tasks panel lists it.
        return _queued(lambda: jobs.start(project_id, me, "portrait", run, request_id=request_id or "",
                                          limit_s=jobs.LIMIT_S, queue=True,
                                          title=f"Portraits of {main.card_of(n).name} ({count})",
                                          link=f"#/create/{npc_id}"), self._job)

    async def make_style(self, project_id: str, description: str, look_for: str = "", name: str = "",
                         sources: list | None = None, passages: list | None = None, request_id: str = "") -> dict:
        """Write a portrait style with AI (STYLE_MAKER_PLAN.md S-2): a job; poll `style_job` for its draft."""
        import main
        from services import jobs, style_maker as sm
        try:
            a = await self._access(project_id, "write")
            if not " ".join((description or "").split()):
                return {"ok": False, "error": "Describe the look you want first."}
            if len(sources or []) > sm.SOURCES_MAX:
                return {"ok": False, "error": f"Up to {sm.SOURCES_MAX} documents at a time."}
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
        me = self._me

        async def run(job):
            return await main.make_style(job, a.project_id, description, look_for, name, sources, passages)
        title = "Style: " + (" ".join((name or "").split()) or " ".join((description or "").split())[:60])

        def start():
            job = jobs.start(project_id, me, "style", run, request_id=request_id or "", limit_s=jobs.LIMIT_S,
                             queue=True, title=title)
            job.link = job.link or f"#/portrait-style/job:{job.id}"    # Open brings its draft back (D-20)
            return job
        return _queued(start, self._job)

    async def style_job(self, project_id: str, job_id: str) -> dict:
        """A style job's state, and when it's done, its result: {"draft", "marks", "passages"} or {"error"}."""
        try:
            job = await self._my_job(project_id, job_id)
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
        if job is None:
            return {"ok": False, "error": "That job is gone.", "gone": True}
        return {**self._job(job), "result": job.result if job.state == "done" else None}

    async def draw_sample(self, project_id: str, npc_id: str, draft: dict, request_id: str = "") -> dict:
        """Try it (STYLE_MAKER_PLAN.md S-3): one picture of a saved NPC drawn with an unsaved style; poll `job`.
        It's kept as that NPC's candidate, marked as drawn with a draft (D-6)."""
        import main
        from services import jobs, portrait_templates
        try:
            a = await self._access(project_id, "write")
            draft = portrait_templates.check(draft)
            n = await main._db_raw(lambda: main._store().npc(project_id, npc_id))
            await main.prune_candidates()
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
        me = self._me

        async def run(job):
            return await main.draw_portraits(job, a.project_id, npc_id, me, count=1, draft=draft)
        return _queued(lambda: jobs.start(project_id, me, "portrait", run, request_id=request_id or "",
                                          limit_s=jobs.LIMIT_S, queue=True,
                                          title=f"Try it: {draft.get('name') or 'a style'} on {main.card_of(n).name}",
                                          link=f"#/create/{npc_id}"), self._job)

    async def _my_job(self, project_id: str, job_id: str):
        """The caller's job in this project, or None (gone, or someone else's)."""
        from services import jobs
        await self._access(project_id, "write")
        job = jobs.get(job_id)
        if job is None or (job.state != "lost" and (job.project_id != project_id or job.owner != self._me)):
            return None
        return job

    async def job(self, project_id: str, job_id: str) -> dict:
        try:
            job = await self._my_job(project_id, job_id)
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
        return self._job(job) if job else {"ok": False, "error": "That job is gone.", "gone": True}

    async def cancel(self, project_id: str, job_id: str) -> dict:
        from services import jobs
        try:
            job = await self._my_job(project_id, job_id)
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
        return self._job(await jobs.cancel(job)) if job else {"ok": False, "error": "That job is gone.", "gone": True}

    async def candidates(self, project_id: str, npc_id: str) -> dict:
        import main
        try:
            await self._access(project_id, "write")
            return {"ok": True, "candidates": await main.portrait_candidates(project_id, npc_id)}
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)

    async def approve(self, project_id: str, candidate_id: str) -> dict:
        """The candidate becomes the NPC's portrait."""
        import main
        try:
            await self._access(project_id, "write")
            n = await main.approve_candidate(project_id, candidate_id)
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
        return {"ok": True, "npc_id": n.id, "updated_at": n.updated_at, "has_portrait": n.has_portrait}

    async def discard(self, project_id: str, candidate_id: str) -> dict:
        import main
        try:
            await self._access(project_id, "write")
            await main._db_raw(lambda: main._store().delete_candidate(project_id, candidate_id))
        except Exception as exc:  # noqa: BLE001
            return _failed(exc)
        return {"ok": True}
