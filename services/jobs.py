"""Background jobs for the API (N2_PLAN.md S-8, D-12): an NPC from a one-line brief, and portraits (N3 D-6, D-7).

Kept in memory. A job's id starts with this process's boot token, so after a restart an id from before
answers ``lost`` (the client asks again), while an id that never existed is unknown. Jobs run one after
another, and every model call or drawing inside one also waits on the GPU turn (services/gpu.py), which the
page's Create with AI shares. One unfinished job per caller at a time. Finished jobs are kept for an hour.

A caller's `request_id` makes starting a job safe to retry: the same id within the hour answers the same job.
`cancel` takes a queued job off the queue; a running one is asked to stop through its `on_cancel` (a drawing
interrupts ComfyUI) or, without one, cancelled where it waits. Either way it ends `cancelled`.
"""
from __future__ import annotations

import asyncio
import logging
import re
import secrets
import time
import weakref
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Awaitable, Callable, Dict, Optional

log = logging.getLogger("pantheon.jobs")

BOOT = secrets.token_hex(4)
KEEP_S = 3600.0
_ID = re.compile(r"^([0-9a-f]{8})\.[0-9a-f]{16}$")
STATES = ("queued", "running", "done", "failed", "cancelled", "lost")
LIMIT_S = 600.0                  # a portrait job's time limit, from when it starts running (N3_PLAN.md S-4)
QUEUE_MAX = 20                   # unfinished jobs a caller may have queued from the page (BORDERS_AND_TASKS_PLAN.md D-7)
TITLE_MAX = 120


class QueueFull(Exception):
    """This caller has QUEUE_MAX jobs unfinished already."""

    def __init__(self):
        super().__init__(f"you have {QUEUE_MAX} jobs waiting; wait for some to finish")


class Busy(Exception):
    """This caller already has a job that hasn't finished."""

    def __init__(self, job_id: str):
        super().__init__(f"you already have a job running ({job_id}); wait for it")
        self.job_id = job_id


@dataclass
class Job:
    id: str
    project_id: str
    owner: str
    kind: str
    state: str = "queued"
    created_at: str = ""
    started_at: str = ""
    finished_at: str = ""
    error: str = ""
    result: Dict = field(default_factory=dict)      # e.g. {"npc_id", "interview_id"}
    progress: str = ""
    done_at: float = 0.0
    request_id: str = ""
    title: str = ""                  # "Portraits of Corwin (2)" (D-9)
    link: str = ""                   # the page route for its result: "#/create/<npc>"
    seq: int = 0                     # start order: the queue's order (D-8)
    exclusive: bool = False          # started without `queue`: a second such job is Busy (D-7)
    cancel_requested: bool = False
    on_cancel: Optional[Callable[[], Awaitable[None]]] = field(default=None, repr=False)
    task: Optional[asyncio.Future] = field(default=None, repr=False)

    @property
    def finished(self) -> bool:
        return self.state not in ("queued", "running")


_jobs: Dict[str, Job] = {}
_seq = 0
_tasks: set = set()
_serial: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()     # event loop -> lock


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _prune() -> None:
    cut = time.monotonic() - KEEP_S
    for jid in [j.id for j in _jobs.values() if j.done_at and j.done_at < cut]:
        del _jobs[jid]


def get(job_id: str) -> Optional[Job]:
    """The job; a `lost` one for an id from before a restart; None for one that never was."""
    job = _jobs.get(job_id)
    if job is not None:
        return job
    m = _ID.match(job_id or "")
    if m and m.group(1) != BOOT:
        return Job(job_id, "", "", "", state="lost", error="npc_maker restarted while it ran; ask again")
    return None


def start(project_id: str, owner: str, kind: str, run: Callable[[Job], Awaitable[Dict]],
          request_id: str = "", limit_s: Optional[float] = None, queue: bool = False,
          title: str = "", link: str = "", capped: bool = True) -> Job:
    """Queue `run(job)`; what it returns becomes `job.result`. An exception's message becomes `job.error`.
    The same `request_id` from the same caller in the same project answers the job it started before.
    `queue` lets a caller have several unfinished, up to QUEUE_MAX (the page, a cast from a document);
    without it a second one is Busy (/api/v1's contract, D-7). `capped=False`: a cast from a document,
    whose people are queued together however many (D-19)."""
    global _seq
    _prune()
    if request_id:
        again = next((j for j in _jobs.values() if j.request_id == request_id and j.owner == owner
                      and j.project_id == project_id), None)
        if again is not None:
            return again
    # Only another job started without `queue` makes this one Busy: a caller's queued portraits don't stop
    # an NPC from a brief (review of PORTRAIT_API_PLAN.md D-6). All still run one at a time.
    mine = next((j for j in _jobs.values() if j.owner == owner and j.exclusive
                 and j.state in ("queued", "running")), None)
    if mine is not None and not queue:
        raise Busy(mine.id)
    if queue and capped and sum(1 for j in _jobs.values() if j.owner == owner and not j.finished) >= QUEUE_MAX:
        raise QueueFull()
    _seq += 1
    job = Job(f"{BOOT}.{secrets.token_hex(8)}", project_id, owner, kind, created_at=_now(), request_id=request_id,
              title=" ".join(str(title or "").split())[:TITLE_MAX], link=str(link or "")[:200], seq=_seq,
              exclusive=not queue)
    _jobs[job.id] = job

    async def go():
        loop = asyncio.get_running_loop()
        lock = _serial.get(loop)
        if lock is None:
            lock = _serial[loop] = asyncio.Lock()
        try:
            async with lock:
                job.state, job.started_at = "running", _now()
                limit = asyncio.timeout(limit_s)        # None: no limit
                try:
                    async with limit:
                        job.result = dict(await run(job) or {})
                    job.state = "done"
                except TimeoutError as exc:
                    job.state = "failed"
                    job.error = (f"it took longer than {int(limit_s // 60)} minutes" if limit.expired()
                                 else str(exc) or "timed out")
                except Exception as exc:  # noqa: BLE001 - every failure is the job's answer
                    if job.cancel_requested:
                        job.state = "cancelled"
                    else:
                        job.state, job.error = "failed", str(getattr(exc, "detail", None) or exc) or type(exc).__name__
                        log.info("job %s failed: %s", job.id, type(exc).__name__)
        except asyncio.CancelledError:
            job.state = "cancelled"
        finally:
            job.finished_at, job.done_at, job.progress, job.on_cancel = _now(), time.monotonic(), "", None

    task = asyncio.ensure_future(go())
    job.task = task
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return job


def ahead(job: Job) -> int:
    """How many unfinished jobs, anyone's, run before this one: they all share one queue (D-8)."""
    if job.state != "queued":
        return 0
    return sum(1 for j in _jobs.values() if not j.finished and j.seq < job.seq)


def listing(project_id: str) -> list:
    """The project's jobs: unfinished first in queue order, then finished, newest first."""
    _prune()
    mine = [j for j in _jobs.values() if j.project_id == project_id]
    return (sorted((j for j in mine if not j.finished), key=lambda j: j.seq)
            + sorted((j for j in mine if j.finished), key=lambda j: -j.seq))


async def cancel(job: Job) -> Job:
    """Stop `job`, if it hasn't finished. Returns it; poll it to see it end `cancelled`."""
    if job.finished or job.cancel_requested:
        return job
    job.cancel_requested = True
    if job.state == "running" and job.on_cancel is not None:
        try:
            await job.on_cancel()
            return job
        except Exception:  # noqa: BLE001 - couldn't ask nicely: cancel it where it waits
            log.info("job %s: on_cancel failed; cancelling the task", job.id)
    if job.task is not None:
        job.task.cancel()
    return job


async def settle() -> None:
    """Wait for every job running now (tests, and a clean shutdown)."""
    while _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)
