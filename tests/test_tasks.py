"""The Tasks panel's BFF (BORDERS_AND_TASKS_PLAN.md S-5): a project's jobs, yours cancellable, lost ones named.

    .venv/bin/python -m pytest -q tests/test_tasks.py
"""
from __future__ import annotations

import asyncio

import pytest

from services import jobs
from tests.fake_auth import signed_in
from tests.test_api_v1 import run, town  # noqa: F401 - fixtures


@pytest.fixture(autouse=True)
def _clean():
    jobs._jobs.clear()
    yield
    jobs._jobs.clear()


def _member(town, name, role):
    who = signed_in(town["jp"], name, can_create=False)
    town["jp"].store.set_member(town["gale"].user.id, town["pid"], who.user.id, role)
    return who


def test_the_list_mine_others_and_lost(town):
    from appcode.bff.tasks import Tasks
    pid, gale = town["pid"], town["gale"]
    ed = _member(town, "Edna", "editor")
    viewer = _member(town, "Vera", "viewer")

    async def go():
        hold = asyncio.Event()

        async def wait(job):
            await hold.wait()
            return {"npc_id": "n1"}
        mine = jobs.start(pid, gale.user.id, "portrait", wait, queue=True, title="Portraits of Mara (2)",
                          link="#/create/m1")
        theirs = jobs.start(pid, ed.user.id, "style", wait, queue=True, title="Style: Trumps", link="#/portrait-style")
        jobs.start("elsewhere", gale.user.id, "portrait", wait, queue=True, title="not here")
        lost = "deadbeef." + "0" * 16
        if jobs.BOOT == "deadbeef":
            lost = "feedface." + "0" * 16
        got = await Tasks(_user=gale.claims).list(pid, [mine.id, lost, "nonsense"])
        seen = await Tasks(_user=viewer.claims).list(pid, [])
        refused = await Tasks(_user=gale.claims).cancel(pid, theirs.id)
        cancelled = await Tasks(_user=gale.claims).cancel(pid, mine.id)
        hold.set()
        await jobs.settle()
        after = await Tasks(_user=gale.claims).list(pid, [])
        return got, seen, refused, cancelled, after, lost
    got, seen, refused, cancelled, after, lost = run(go())

    assert got["ok"] and [t["title"] for t in got["tasks"]] == ["Portraits of Mara (2)", "Style: Trumps"]
    a, b = got["tasks"]
    assert a["mine"] and a["link"] == "#/create/m1" and a["ahead"] == 0
    assert not b["mine"] and b["link"] == "" and b["state"] == "queued" and b["ahead"] == 1
    assert got["lost"] == [lost] and got["active"] == 2 and got["mine_active"] == 1
    assert seen["ok"] and len(seen["tasks"]) == 2 and seen["mine_active"] == 0       # a viewer sees, owns none
    assert refused["ok"] is False and "your own" in refused["error"]
    assert cancelled["ok"]
    states = {t["title"]: t["state"] for t in after["tasks"]}
    assert states == {"Portraits of Mara (2)": "cancelled", "Style: Trumps": "done"}


def test_a_finished_cast_links_to_the_npc_it_made(town):
    from appcode.bff.tasks import Tasks
    pid, gale = town["pid"], town["gale"]

    async def go():
        async def made(job):
            return {"npc_id": "n9"}
        jobs.start(pid, gale.user.id, "cast-person", made, queue=True, capped=False, title="Cast: Fiona",
                   link="#/create-ai")
        await jobs.settle()
        return await Tasks(_user=gale.claims).list(pid, [])
    got = run(go())
    assert got["tasks"][0]["link"] == "#/create/n9" and got["tasks"][0]["state"] == "done"


def test_signed_out_is_said():
    from appcode.bff.tasks import Tasks
    got = run(Tasks(_user={}).list("p", []))
    assert got["ok"] is False and got["signed_out"]
