"""BFF: Create with AI (#62), for ui/creator.py.

Thin calls into ``main``'s Create with AI handlers, for the project the page shows (N2_PLAN.md S-7: an
interview belongs to a project, and anyone who can change the project sees its interviews). The steps that wait on the model
(add a source, the next question, an answer, generate) are ``@bff_stream`` relays of their
SSE: ``{"progress"}`` lines, then ``{"done", "interview"}`` or ``{"error"}``. The step runs
on the server on its own and saves itself: a cut stream or a closed page doesn't lose it
(``main._creator_stream``), and the page checks back while ``working`` is set.

Holds nothing between calls (pytincture re-executes this module per call).
"""
from __future__ import annotations

from pytincture.dataclass import backend_for_frontend, bff_stream


def _err(exc) -> dict:
    return {"ok": False, "error": str(getattr(exc, "detail", exc))}


@backend_for_frontend
class Creator:
    def __init__(self, _user: dict = None) -> None:
        self._user = _user or {}

    async def _cur(self):
        from pantheon_web.auth import ctx_for

        return await ctx_for(self._user)

    async def _call(self, fn, *args):
        from fastapi import HTTPException

        cur = await self._cur()
        if cur is None:
            return {"ok": False, "error": "not signed in", "signed_out": True}
        try:
            return {"ok": True, "data": await fn(*args, cur=cur)}
        except HTTPException as exc:
            return _err(exc)

    async def _relay(self, make):
        """A handler's SSE as items. `make(cur)` returns the StreamingResponse."""
        import json

        from fastapi import HTTPException

        cur = await self._cur()
        if cur is None:
            yield {"error": "not signed in"}
            return
        try:
            resp = await make(cur)
        except HTTPException as exc:
            yield {"error": str(exc.detail)}
            return
        body = resp.body_iterator
        buf = ""
        try:
            async for chunk in body:
                buf += chunk if isinstance(chunk, str) else chunk.decode()
                while "\n\n" in buf:
                    event, buf = buf.split("\n\n", 1)
                    for line in event.splitlines():
                        if line.startswith("data: "):
                            yield json.loads(line[6:])
        finally:
            await body.aclose()

    # --- the list -------------------------------------------------------------------
    async def overview(self, project_id: str) -> dict:
        """What can be made, and the project's interviews so far."""
        import main

        kinds = await self._call(main.creator_kinds)
        if not kinds.get("ok"):
            return kinds
        mine = await self._call(main.list_interviews, project_id or "")
        if not mine.get("ok"):
            return mine
        return {"ok": True, "kinds": kinds["data"], "interviews": mine.get("data") or []}

    async def start(self, project_id: str, kind: str, title: str = "") -> dict:
        import main
        from models.schema import InterviewStart

        return await self._call(main.start_interview, project_id or "",
                                InterviewStart(kind=kind or "", title=title or ""))

    async def get(self, project_id: str, iid: str) -> dict:
        import main

        return await self._call(main.get_interview, project_id or "", iid or "")

    async def delete(self, project_id: str, iid: str) -> dict:
        import main

        return await self._call(main.delete_interview, project_id or "", iid or "")

    # --- the interview --------------------------------------------------------------
    @bff_stream()
    async def begin(self, project_id: str, iid: str):
        import main

        async for ev in self._relay(lambda cur: main.begin_interview(project_id or "", iid or "", cur=cur)):
            yield ev

    @bff_stream()
    async def answer(self, project_id: str, iid: str, text: str = "", action: str = "answer"):
        import main
        from models.schema import InterviewAnswer

        req = InterviewAnswer(text=text or "", action=action or "answer")
        async for ev in self._relay(lambda cur: main.answer_interview(project_id or "", iid or "", req, cur=cur)):
            yield ev

    @bff_stream()
    async def add_source(self, project_id: str, iid: str, name: str, data_b64: str):
        import main
        from models.schema import InterviewSourceUpload

        req = InterviewSourceUpload(name=name or "source.txt", data_b64=data_b64 or "")
        async for ev in self._relay(lambda cur: main.add_interview_source(project_id or "", iid or "", req, cur=cur)):
            yield ev

    @bff_stream()
    async def generate(self, project_id: str, iid: str):
        import main

        async for ev in self._relay(lambda cur: main.generate_interview(project_id or "", iid or "", cur=cur)):
            yield ev

    async def edit(self, project_id: str, iid: str, key: str, value: str | list | None = None) -> dict:
        import main
        from models.schema import InterviewEdit

        return await self._call(main.edit_interview_aspect, project_id or "", iid or "", key or "",
                                InterviewEdit(value=value))

    async def basis(self, project_id: str, iid: str, basis: str, work: str = "", moment: str = "",
                    changes: str = "") -> dict:
        """What the character is based on, until it is generated (CHARACTER_BASIS_PLAN.md S-4)."""
        import main
        from models.schema import BasisIn

        try:
            req = BasisIn(basis=basis, work=work or "", moment=moment or "", changes=changes or "")
        except ValueError:
            return {"ok": False, "error": "that is too long, or not one of the choices"}
        return await self._call(main.set_interview_basis, project_id or "", iid or "", req)

    async def do_import(self, project_id: str, iid: str) -> dict:
        """Into the interview's project, the one the page shows."""
        import main

        return await self._call(main.import_interview, project_id or "", iid or "")

    async def files(self, project_id: str, iid: str) -> dict:
        import main

        return await self._call(main.interview_files, project_id or "", iid or "")

    # --- a whole cast from one document (N3_PLAN.md S-5, D-8) -----------------------
    async def _cast_access(self, project_id: str):
        import main
        cur = await self._cur()
        if cur is None:
            return None
        await main._project_access(project_id or "", cur, "write")
        return cur

    async def cast_people(self, project_id: str, name: str, data_b64: str) -> dict:
        """Start listing the people a document describes (a job; follow it with `cast_jobs`)."""
        import main
        from fastapi import HTTPException
        from services import creator
        try:
            cur = await self._cast_access(project_id)
            if cur is None:
                return {"ok": False, "error": "not signed in", "signed_out": True}
            job = await main.start_cast_listing(project_id, cur.user.id, name, data_b64)
            return {"ok": True, "job": job.id}
        except (HTTPException, creator.CreatorError) as exc:
            return _err(exc)

    async def cast_make(self, project_id: str, source_id: str, names: list, mode: str) -> dict:
        """One job per picked person, `fast` or `detailed` (FAST_OR_DETAILED_PLAN.md S-2); each ends with an
        interview in this list, generated (fast) or waiting for the GM's answers (detailed)."""
        import main
        from fastapi import HTTPException
        from services import creator
        try:
            cur = await self._cast_access(project_id)
            if cur is None:
                return {"ok": False, "error": "not signed in", "signed_out": True}
            made = main.start_cast_jobs(main.Where(project_id, cur.user.id), source_id, names, mode)
        except (HTTPException, creator.CreatorError) as exc:
            return _err(exc)
        return {"ok": True, "jobs": [j.id for j in made]}

    async def cast_jobs(self, project_id: str, job_ids: list) -> dict:
        """Where this account's cast jobs stand: [{id, state, progress, error}]."""
        from services import jobs
        cur = await self._cur()
        if cur is None:
            return {"ok": False, "error": "not signed in", "signed_out": True}
        out = []
        for jid in (job_ids or [])[:30]:
            j = jobs.get(str(jid))
            if j is None or (j.state != "lost" and (j.owner != cur.user.id or j.project_id != project_id)):
                out.append({"id": jid, "state": "lost", "progress": "", "error": "gone"})
            else:
                out.append({"id": j.id, "state": j.state, "progress": j.progress, "error": j.error,
                            **({"cast": j.result} if j.kind == "cast-people" and j.state == "done" else {})})
        return {"ok": True, "jobs": out}
