"""The job queue (BORDERS_AND_TASKS_PLAN.md S-4): page jobs wait their turn, in order, up to QUEUE_MAX each.

    .venv/bin/python -m pytest -q tests/test_jobs.py
"""
from __future__ import annotations

import asyncio

import pytest

from services import jobs


@pytest.fixture(autouse=True)
def _clean():
    jobs._jobs.clear()
    yield
    jobs._jobs.clear()


def test_queued_jobs_run_in_order_one_at_a_time():
    ran, live = [], []

    async def go():
        def work(n):
            async def run(job):
                live.append(n)
                assert len(live) == 1                       # never two at once
                await asyncio.sleep(0.01)
                ran.append(n)
                live.remove(n)
                return {"n": n}
            return run
        made = [jobs.start("p", "gm", "portrait", work(n), queue=True, title=f"Portraits {n}") for n in range(3)]
        assert [jobs.ahead(j) for j in made] == [0, 1, 2] or made[0].state == "running"
        assert [j.title for j in jobs.listing("p")] == ["Portraits 0", "Portraits 1", "Portraits 2"]
        await jobs.settle()
        return made
    made = asyncio.run(go())
    assert ran == [0, 1, 2] and all(j.state == "done" for j in made)
    assert [j.title for j in jobs.listing("p")] == ["Portraits 2", "Portraits 1", "Portraits 0"]   # newest first


def test_the_cap_and_casts_outside_it():
    async def go():
        hold = asyncio.Event()

        async def wait(job):
            await hold.wait()
            return {}
        for _ in range(jobs.QUEUE_MAX):
            jobs.start("p", "gm", "portrait", wait, queue=True)
        with pytest.raises(jobs.QueueFull):
            jobs.start("p", "gm", "style", wait, queue=True)
        jobs.start("p", "gm", "cast-person", wait, queue=True, capped=False)      # a cast is never cut short
        jobs.start("p", "other gm", "portrait", wait, queue=True)                 # the cap is per caller
        # A caller's queued jobs don't make a from-brief job Busy; another such job does (D-7, review of D-6)
        first = jobs.start("p", "gm", "npc-from-brief", wait)
        with pytest.raises(jobs.Busy) as busy:
            jobs.start("p", "gm", "npc-from-brief", wait)
        assert busy.value.job_id == first.id
        hold.set()
        await jobs.settle()
    asyncio.run(go())


def test_cancelling_a_queued_job_leaves_the_others():
    async def go():
        hold = asyncio.Event()

        async def wait(job):
            await hold.wait()
            return {}
        a, b, c = (jobs.start("p", "gm", "portrait", wait, queue=True) for _ in range(3))
        await asyncio.sleep(0.01)
        await jobs.cancel(b)
        await asyncio.sleep(0.01)
        assert jobs.ahead(c) == 1
        hold.set()
        await jobs.settle()
        return a, b, c
    a, b, c = asyncio.run(go())
    assert (a.state, b.state, c.state) == ("done", "cancelled", "done")


def test_listing_is_one_project_only():
    async def go():
        async def quick(job):
            return {}
        jobs.start("p", "gm", "portrait", quick, queue=True, title="here")
        jobs.start("elsewhere", "gm", "portrait", quick, queue=True, title="there")
        await jobs.settle()
    asyncio.run(go())
    assert [j.title for j in jobs.listing("p")] == ["here"]
