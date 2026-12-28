"""An NPC from a one-line brief, as a job (N2_PLAN.md S-8, D-12, D-13), through /api/v1 with the model stubbed.

    .venv/bin/python -m pytest -q tests/test_brief.py
"""
from __future__ import annotations

import asyncio
import time

import pytest

import main
from services import creator, creator_kinds, jobs  # noqa: F401 - the character kind registers on import
from tests.test_api_v1 import _h, _problem, api, town  # noqa: F401 - fixtures
from tests.test_creator import model  # noqa: F401 - fixture
from tests.test_interviews import ANSWERED

EVERYTHING = {**ANSWERED, "pronouns": "he/him", "age": "Sixty-odd", "background": "Born on the river",
              "secrets": ["He sank his brother's boat"], "people": ["Ada Vell - niece - fond"],
              "agency": next(iter(creator_kinds.AGENCY)), "example_lines": ["Tide waits for no one."],
              "tags": ["river"]}


def _wait(api, pid, job_id, token, until=("done", "failed"), timeout=10.0) -> dict:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        got = api.get(f"/api/v1/projects/{pid}/jobs/{job_id}", headers=_h(token)).json()
        if got["state"] in until:
            return got
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} still {got['state']}")


def _brief(api, pid, token, text="A ferryman who knows every secret of the river", **more):
    return api.post(f"/api/v1/projects/{pid}/npcs/from-brief", headers=_h(token), json={"brief": text, **more})


def test_a_brief_is_read_then_waits_and_nothing_joins_the_project(api, town, model):
    """READ_THEN_ASK_PLAN.md S-2, D-2: the brief fills what it says; the rest is the GM's to answer."""
    pid, t = town["pid"], town["tokens"]["editor"]
    before = len(main._store().npcs(pid))
    model["digest"] = [{"role": ["ferryman on the river"]}]
    model["fill"] = {"role": "ferryman on the river"}
    r = _brief(api, pid, t, tags=["act-1", "a tag that is longer than thirty characters"], mode="detailed")
    assert r.status_code == 202
    done = _wait(api, pid, r.json()["id"], t)
    assert done["state"] == "done" and done["npc"] is None and done["interview_id"], done
    assert not any("left these to you" in p for p in model["prompts"])            # no decide call
    assert len(main._store().npcs(pid)) == before                                  # nothing imported
    iv = api.get(f"/api/v1/projects/{pid}/interviews/{done['interview_id']}", headers=_h(t)).json()
    assert iv["status"] == "asking" and iv["deeper"] is False and iv["sources"][0]["name"] == "brief.txt"
    states = {k: v["status"] for k, v in iv["aspects"].items()}
    assert states["role"] == "source" and "ai" not in states.values()
    assert iv["turns"][-1]["options"] == [creator.ASK_REST, creator.GENERATE_NOW]
    assert any("A ferryman who knows every secret" in p for p in model["prompts"])  # read as its source


def test_a_brief_s_tags_and_the_client_s_go_on_the_npc_at_import(api, town, model):
    import json as _json
    pid, t = town["pid"], town["tokens"]["owner"]
    api.put(f"/api/v1/projects/{pid}/manifests/mythwarden", headers=_h(t), content=_json.dumps(
        {"schema": "npc_maker.manifest", "version": 1, "tags": ["ferry"], "allow": ["read", "create"]}))
    mw = {"Jotunheim-Client": "mythwarden"}
    long_tag = "a tag that is longer than thirty characters"
    r = api.post(f"/api/v1/projects/{pid}/npcs/from-brief", headers=_h(t, **mw),
                 json={"brief": "A ferryman", "tags": ["act-1", long_tag], "mode": "detailed"})
    done = _wait(api, pid, r.json()["id"], t)
    iid = done["interview_id"]
    for key, value in ANSWERED.items():                                            # the GM answers the rest
        api.put(f"/api/v1/projects/{pid}/interviews/{iid}/aspects/{key}", headers=_h(t, **mw), json={"value": value})
    from tests.test_interviews import _done
    _done(api.post(f"/api/v1/projects/{pid}/interviews/{iid}/generate", headers=_h(t, **mw)))
    out = api.post(f"/api/v1/projects/{pid}/interviews/{iid}/import", headers=_h(t, **mw)).json()
    npc = api.get(f"/api/v1/projects/{pid}/npcs/{out['imported']['card_id']}", headers=_h(t)).json()
    assert {"act-1", long_tag, "ferry"} <= set(npc["tags"])


def test_a_tester_cant_and_a_viewer_cant(api, town, model):
    for who in ("tester", "viewer"):
        _problem(_brief(api, town["pid"], town["tokens"][who]), 403, "forbidden")
    _problem(_brief(api, town["pid"], town["tokens"]["nobody"]), 404, "not-found")


def test_the_model_down_fails_the_job_and_makes_nothing(api, town, monkeypatch):
    from services.kobold import ModelUnreachable
    pid, t = town["pid"], town["tokens"]["owner"]

    async def down(prompt, params):
        raise ModelUnreachable("ConnectError")
    monkeypatch.setattr(main.kobold, "generate_answer", down)
    before = len(main._store().npcs(pid))
    done = _wait(api, pid, _brief(api, pid, t).json()["id"], t)
    assert done["state"] == "failed" and "the model can't be reached" in done["error"] and done["npc"] is None
    assert len(main._store().npcs(pid)) == before


def test_a_brief_that_settles_nothing_still_waits_for_the_gm(api, town, model):
    """D-7: open fields are the questions now, not a failure."""
    pid, t = town["pid"], town["tokens"]["owner"]
    done = _wait(api, pid, _brief(api, pid, t, mode="detailed").json()["id"], t)
    assert done["state"] == "done", done
    iv = api.get(f"/api/v1/projects/{pid}/interviews/{done['interview_id']}", headers=_h(t)).json()
    assert iv["status"] == "asking" and "doesn't settle anything" in iv["turns"][-1]["text"]


def test_two_jobs_run_one_after_the_other_and_one_per_caller(api, town, model, monkeypatch):
    pid, tokens = town["pid"], town["tokens"]
    model["decide"] = EVERYTHING
    inner = main.kobold.generate_answer
    seen = {"active": 0, "most": 0}

    async def slow(prompt, params):
        seen["active"] += 1
        seen["most"] = max(seen["most"], seen["active"])
        await asyncio.sleep(0.01)
        seen["active"] -= 1
        return await inner(prompt, params)
    monkeypatch.setattr(main.kobold, "generate_answer", slow)
    first = _brief(api, pid, tokens["owner"], "A ferryman").json()
    busy = _brief(api, pid, tokens["owner"], "Another one")
    assert _problem(busy, 409, "conflict")["job"] == first["id"]
    second = _brief(api, pid, tokens["editor"], "A lamplighter").json()
    a = _wait(api, pid, first["id"], tokens["owner"])
    b = _wait(api, pid, second["id"], tokens["editor"])
    assert a["state"] == b["state"] == "done" and seen["most"] == 1
    ja, jb = jobs.get(first["id"]), jobs.get(second["id"])
    assert jb.started_at >= ja.finished_at                      # the second began when the first ended
    again = _brief(api, pid, tokens["owner"], "Now another")                       # free again
    assert again.status_code == 202 and _wait(api, pid, again.json()["id"], tokens["owner"])["state"] == "done"


@pytest.mark.parametrize("body", [{"brief": ""}, {"brief": "x" * 2001}, {}, {"brief": "ok", "tags": ["y" * 65]}])
def test_a_brief_is_1_to_2000_characters(api, town, body):
    r = api.post(f"/api/v1/projects/{town['pid']}/npcs/from-brief", headers=_h(town["tokens"]["owner"]), json=body)
    _problem(r, 400, "invalid-request")


def test_a_job_from_before_a_restart_is_lost_and_an_unknown_one_is_not_found(api, town):
    pid, t = town["pid"], town["tokens"]["owner"]
    old = ("0" * 8 if jobs.BOOT != "0" * 8 else "1" * 8) + "." + "ab" * 8
    got = api.get(f"/api/v1/projects/{pid}/jobs/{old}", headers=_h(t)).json()
    assert got["state"] == "lost" and "restarted" in got["error"]
    _problem(api.get(f"/api/v1/projects/{pid}/jobs/{jobs.BOOT}.{'cd' * 8}", headers=_h(t)), 404, "not-found")
    _problem(api.get(f"/api/v1/projects/{pid}/jobs/whatever", headers=_h(t)), 404, "not-found")


def test_a_job_is_only_its_callers(api, town, model):
    pid, t = town["pid"], town["tokens"]
    model["decide"] = EVERYTHING
    job = _brief(api, pid, t["editor"]).json()
    _problem(api.get(f"/api/v1/projects/{pid}/jobs/{job['id']}", headers=_h(t["owner"])), 404, "not-found")
    assert _wait(api, pid, job["id"], t["editor"])["state"] == "done"


# --- review fixes -------------------------------------------------------------------------------------
def test_a_client_s_tags_reach_the_npc_even_when_the_page_imports_it(api, town, model):
    import json as _json
    pid, t, gale = town["pid"], town["tokens"]["owner"], town["gale"]
    api.put(f"/api/v1/projects/{pid}/manifests/mythwarden", headers=_h(t), content=_json.dumps(
        {"schema": "npc_maker.manifest", "version": 1, "tags": ["ferry"], "allow": ["read", "create"]}))
    r = api.post(f"/api/v1/projects/{pid}/npcs/from-brief", headers=_h(t, **{"Jotunheim-Client": "mythwarden"}),
                 json={"brief": "A ferryman", "tags": ["act-1"], "mode": "detailed"})
    iid = _wait(api, pid, r.json()["id"], t)["interview_id"]
    iv = api.get(f"/api/v1/projects/{pid}/interviews/{iid}", headers=_h(t)).json()
    assert "These tags go on the NPC: act-1, ferry." in iv["turns"][-1]["text"]
    for key, value in ANSWERED.items():
        api.put(f"/api/v1/projects/{pid}/interviews/{iid}/aspects/{key}", headers=_h(t), json={"value": value})
    from tests.test_interviews import _done
    _done(api.post(f"/api/v1/projects/{pid}/interviews/{iid}/generate", headers=_h(t)))
    w = main.Where(pid, gale.user.id)
    out = asyncio.run(main.iv_import(w, iid))                                # the page's import: no client header
    npc = api.get(f"/api/v1/projects/{pid}/npcs/{out['imported']['card_id']}", headers=_h(t)).json()
    assert {"act-1", "ferry"} <= set(npc["tags"])


def test_a_read_that_fails_leaves_no_empty_interview(api, town, monkeypatch):
    from services.kobold import ModelUnreachable
    pid, t = town["pid"], town["tokens"]["owner"]

    async def down(prompt, params):
        raise ModelUnreachable("ConnectError")
    monkeypatch.setattr(main.kobold, "generate_answer", down)
    before = len(api.get(f"/api/v1/projects/{pid}/interviews", headers=_h(t)).json())
    done = _wait(api, pid, _brief(api, pid, t).json()["id"], t)
    assert done["state"] == "failed" and "can't be reached" in done["error"]
    assert len(api.get(f"/api/v1/projects/{pid}/interviews", headers=_h(t)).json()) == before


# --- fast or detailed (FAST_OR_DETAILED_PLAN.md S-1) ----------------------------------------------------
def test_a_brief_with_no_mode_is_fast_and_joins_the_project_with_its_tags(api, town, model):
    import json as _json
    pid, t = town["pid"], town["tokens"]["owner"]
    api.put(f"/api/v1/projects/{pid}/manifests/mythwarden", headers=_h(t), content=_json.dumps(
        {"schema": "npc_maker.manifest", "version": 1, "tags": ["ferry"], "allow": ["read", "create"]}))
    model["digest"] = [{"role": ["ferryman on the river"]}]
    model["fill"] = {"role": "ferryman on the river"}
    model["decide"] = {k: v for k, v in EVERYTHING.items() if k != "role"}
    r = api.post(f"/api/v1/projects/{pid}/npcs/from-brief", headers=_h(t, **{"Jotunheim-Client": "mythwarden"}),
                 json={"brief": "A ferryman who knows every secret of the river", "tags": ["act-1"]})
    done = _wait(api, pid, r.json()["id"], t)
    assert done["state"] == "done" and done["npc"], done
    assert {"act-1", "ferry"} <= set(done["npc"]["tags"]) and done["npc"]["card"]["first_mes"]
    iv = api.get(f"/api/v1/projects/{pid}/interviews/{done['interview_id']}", headers=_h(t)).json()
    states = {k: v["status"] for k, v in iv["aspects"].items()}
    assert iv["status"] == "imported" and iv["deeper"] is True
    assert states["role"] == "source" and states["appearance"] == "ai" and states["secrets"] == "ai"


def test_a_fast_brief_the_model_leaves_open_fails_and_nothing_joins(api, town, model):
    pid, t = town["pid"], town["tokens"]["owner"]
    before = len(main._store().npcs(pid))
    model["decide"] = {}
    done = _wait(api, pid, _brief(api, pid, t).json()["id"], t)
    assert done["state"] == "failed" and "undecided" in done["error"] and "waits in Create" in done["error"]
    assert len(main._store().npcs(pid)) == before


@pytest.mark.parametrize("mode", ["quick", "", "FAST"])
def test_an_unknown_mode_is_refused(api, town, mode):
    body = _problem(_brief(api, town["pid"], town["tokens"]["owner"], mode=mode), 400, "invalid-request")
    assert body["detail"].startswith("mode"), body


# --- review fixes (FAST_OR_DETAILED_PLAN.md) ----------------------------------------------------------
def test_a_fast_brief_that_can_t_finish_waits_asking_for_the_gm(api, town, model):
    """Review: it was left `generated`, which can't be edited, with a card missing what the error said."""
    pid, t = town["pid"], town["tokens"]["owner"]
    model["digest"] = [{"role": ["ferryman"]}]
    model["fill"] = {"role": "ferryman"}
    model["decide"] = {}
    done = _wait(api, pid, _brief(api, pid, t, text="A ferryman").json()["id"], t)
    assert done["state"] == "failed" and "waits in Create" in done["error"]
    iid = [i for i in api.get(f"/api/v1/projects/{pid}/interviews", headers=_h(t)).json()
           if i["title"] == "From a brief: A ferryman"][0]["id"]
    iv = api.get(f"/api/v1/projects/{pid}/interviews/{iid}", headers=_h(t)).json()
    assert iv["status"] == "asking" and iv["aspects"]["role"]["status"] == "source"
    assert "Still needed:" in iv["turns"][-1]["text"] and "appearance" in iv["turns"][-1]["text"]
    assert iv["turns"][-1]["options"] == [creator.ASK_REST, creator.GENERATE_NOW]
    r = api.put(f"/api/v1/projects/{pid}/interviews/{iid}/aspects/appearance", headers=_h(t), json={"value": "Tall"})
    assert r.status_code == 200, r.text                                       # the GM can carry on


def test_a_fast_brief_whose_model_goes_away_while_deciding_waits_asking(api, town, model, monkeypatch):
    from services.kobold import ModelUnreachable
    pid, t = town["pid"], town["tokens"]["owner"]
    model["digest"] = [{"role": ["ferryman"]}]
    model["fill"] = {"role": "ferryman"}
    inner = main.kobold.generate_answer

    async def gone_when_deciding(prompt, params):
        if "left these to you" in prompt:
            raise ModelUnreachable("ConnectError")
        return await inner(prompt, params)
    monkeypatch.setattr(main.kobold, "generate_answer", gone_when_deciding)
    done = _wait(api, pid, _brief(api, pid, t, text="A ferryman").json()["id"], t)
    assert done["state"] == "failed", done
    iv = [i for i in api.get(f"/api/v1/projects/{pid}/interviews", headers=_h(t)).json()
          if i["title"] == "From a brief: A ferryman"]
    assert len(iv) == 1, iv                                    # what was read is kept, not lost or left empty
    full = api.get(f"/api/v1/projects/{pid}/interviews/{iv[0]['id']}", headers=_h(t)).json()
    assert full["status"] == "asking" and full["aspects"]["role"]["status"] == "source"


def test_an_unknown_mode_is_refused_inside_too(town):
    w = main.Where(town["pid"], town["gale"].user.id)
    with pytest.raises(creator.CreatorError, match="mode"):
        asyncio.run(main.npc_from_brief(w, "A ferryman", mode="Fast"))


def test_a_brief_may_say_what_the_character_is_based_on(api, town, model):
    """CHARACTER_BASIS_PLAN.md S-2: kept with its interview; one that names no work starts no job."""
    pid, t = town["pid"], town["tokens"]["editor"]
    r = _brief(api, pid, t, mode="detailed", basis="established", work="The Chronicles of Amber")
    done = _wait(api, pid, r.json()["id"], t)
    iv = api.get(f"/api/v1/projects/{pid}/interviews/{done['interview_id']}", headers=_h(t)).json()
    assert (iv["basis"], iv["work"]) == ("established", "The Chronicles of Amber")
    r = _brief(api, pid, t, mode="detailed", basis="altered")
    assert r.status_code == 400 and "which work" in r.text
