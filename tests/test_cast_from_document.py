"""A whole cast from one document (N3_PLAN.md S-5, D-8), through /api/v1 with the model stubbed.

    .venv/bin/python -m pytest -q tests/test_cast_from_document.py
"""
from __future__ import annotations

import base64
import json

import pytest

import main
from services import creator, creator_kinds
from tests.test_api_v1 import _h, _problem, api, town  # noqa: F401 - fixtures
from tests.test_brief import EVERYTHING
from tests.test_creator import model  # noqa: F401 - fixture
from tests.test_portrait_jobs import _wait

DOC = """The Salt Road, a harbour town

Captain Orla Rusk runs the ferry and owes money to everyone. Rusk drinks at the Gull.
Ada Fenn, about forty, keeps the lighthouse and knows the tides better than anyone.
Brother Kell, a quiet monk, copies charts for the harbour master, Jory Vane.
The town council meets on Thursdays.
"""
FOUR = [{"name": "Captain Orla Rusk", "line": "runs the ferry, in debt", "sure": True},
        {"name": "Rusk", "line": "", "sure": True},
        {"name": "Ada Fenn", "line": "keeps the lighthouse", "sure": True},
        {"name": "Brother Kell", "line": "a monk who copies charts", "sure": True},
        {"name": "Jory Vane", "line": "the harbour master", "sure": False}]


@pytest.fixture
def people(model, monkeypatch):
    """The stub also answers the people list, and decides each NPC from EVERYTHING but its own name."""
    model["people"] = FOUR
    model["decide"] = {k: v for k, v in EVERYTHING.items() if k != "name"}
    stub = main.kobold.generate_answer

    async def answer(prompt, params):
        if "List the people" in prompt:
            model["prompts"].append(prompt)
            return json.dumps({"people": model["people"]})
        return await stub(prompt, params)
    monkeypatch.setattr(main.kobold, "generate_answer", answer)
    return model


def _url(town, *rest):
    return "/".join([f"/api/v1/projects/{town['pid']}", *rest])


def _start_list(api, town, who="editor", text=DOC, name="salt-road.md"):
    return api.post(_url(town, "cast-from-document", "people"), headers=_h(town["tokens"][who]),
                    json={"name": name, "data_b64": base64.b64encode(text.encode()).decode()})


def _list(api, town, who="editor", **kw) -> dict:
    """The listing job, started and followed to its end (D-21)."""
    r = _start_list(api, town, who, **kw)
    assert r.status_code == 202 and r.json()["kind"] == "cast-people", r.text
    return _wait(api, town, r.json()["id"], who=who)


def test_a_document_lists_its_people_once_each(api, town, people):
    job = _list(api, town)
    assert job["state"] == "done", job
    got = job["cast"]
    assert [p["name"] for p in got["people"]] == ["Captain Orla Rusk", "Ada Fenn", "Brother Kell", "Jory Vane"]
    assert got["people"][3]["sure"] is False and got["name"] == "salt-road.md" and got["source_id"]
    assert any("keeps the lighthouse" in p for p in people["prompts"])


def test_two_picked_make_two_waiting_interviews_and_nothing_else(api, town, people):
    before = len(main._store().npcs(town["pid"]))
    sid = _list(api, town)["cast"]["source_id"]
    r = api.post(_url(town, "cast-from-document"), headers=_h(town["tokens"]["editor"]),
                 json={"source_id": sid, "names": ["Ada Fenn", "Brother Kell", "Ada Fenn"], "mode": "detailed"})
    assert r.status_code == 202, r.text
    jobs = r.json()["jobs"]
    assert len(jobs) == 2 and all(j["kind"] == "cast-person" for j in jobs)
    ivs = []
    for j, who in zip(jobs, ("Ada Fenn", "Brother Kell")):
        done = _wait(api, town, j["id"])
        assert done["state"] == "done", done
        iv = api.get(_url(town, "interviews", done["interview_id"]), headers=_h(town["tokens"]["editor"])).json()
        assert iv["status"] == "asking" and iv["aspects"]["name"]["value"] == who       # waits for the GM
        assert iv["sources"][0]["name"] == "salt-road.md"
        ivs.append(iv)
    assert ivs[0]["id"] != ivs[1]["id"]
    digests = [p for p in people["prompts"] if "gave you a source document" in p]
    assert any("about one person in the sources: Ada Fenn (keeps the lighthouse)" in p for p in digests)
    assert any("about one person in the sources: Brother Kell" in p for p in digests)
    assert len(main._store().npcs(town["pid"])) == before                     # nothing joins the cast yet


def test_a_document_with_no_one_says_so(api, town, people):
    people["people"] = []
    got = _list(api, town, text="Tide tables for the spring months.")["cast"]
    assert got["people"] == []
    _problem(api.post(_url(town, "cast-from-document"), headers=_h(town["tokens"]["editor"]),
                      json={"source_id": got["source_id"], "names": [""]}), 400, "invalid-request")


def test_bad_picks_are_refused(api, town, people):
    t = _h(town["tokens"]["editor"])
    _problem(api.post(_url(town, "cast-from-document"), headers=t, json={"source_id": "nope", "names": ["Ada"]}),
             400, "invalid-request")
    sid = _list(api, town)["cast"]["source_id"]
    _problem(api.post(_url(town, "cast-from-document"), headers=t, json={"source_id": sid, "names": ["x" * 61]}),
             400, "invalid-request")
    _problem(api.post(_url(town, "cast-from-document"), headers=t,
                      json={"source_id": sid, "names": [f"P{i}" for i in range(31)]}), 400, "invalid-request")
    other = _h(town["tokens"]["owner"])                                       # the document is the editor's
    _problem(api.post(_url(town, "cast-from-document"), headers=other, json={"source_id": sid, "names": ["Ada"]}),
             400, "invalid-request")


def test_a_tester_and_a_viewer_cant(api, town, people):
    for who in ("tester", "viewer"):
        _problem(_start_list(api, town, who=who), 403, "forbidden")
        _problem(api.post(_url(town, "cast-from-document"), headers=_h(town["tokens"][who]),
                          json={"source_id": "x", "names": ["Ada"]}), 403, "forbidden")
    _problem(_start_list(api, town, who="nobody"), 404, "not-found")


def test_the_model_down_says_so(api, town, monkeypatch):
    from services.kobold import ModelUnreachable

    async def down(prompt, params):
        raise ModelUnreachable("ConnectError")
    monkeypatch.setattr(main.kobold, "generate_answer", down)
    job = _list(api, town)
    assert job["state"] == "failed" and "can't be reached" in job["error"], job


def test_a_file_that_cant_be_read_is_refused_at_once(api, town, people):
    _problem(_start_list(api, town, text="   \n "), 400, "invalid-request")
    assert not any("List the people" in p for p in people["prompts"])


def test_merge_keeps_two_people_who_share_a_surname():
    got = creator_kinds.merge_people([{"name": "Ada Vell"}, {"name": "Mara Vell"}, {"name": "Vell"},
                                      {"name": "Mara", "line": "the elder"}, {"name": "  "}, "junk",
                                      {"name": "Old Tom", "sure": False}, {"name": "Tom"}])
    assert [(p["name"], p["line"], p["sure"]) for p in got] == [
        ("Ada Vell", "", True), ("Mara Vell", "the elder", True), ("Vell", "", True), ("Old Tom", "", True)]
    assert len(creator_kinds.merge_people([{"name": f"P{i}"} for i in range(40)])) == 30


def test_the_subject_reaches_every_prompt_of_its_interview():
    iv = creator.start("character", "x")
    iv.context = {"subject": {"name": "Ada Fenn", "line": "keeps the lighthouse"}}
    assert "only what is about Ada Fenn" in creator._about(iv)


def test_a_queued_person_still_has_the_document_after_the_hour(api, town, people, monkeypatch):
    """Review fix: each job holds the text from when it was queued, so a long batch doesn't lose it."""
    import asyncio
    from types import SimpleNamespace

    from services import jobs
    sid = _list(api, town, who="owner")["cast"]["source_id"]
    queued = []
    monkeypatch.setattr(jobs, "start", lambda *a, **k: queued.append(a[3]) or SimpleNamespace(id=str(len(queued))))
    main.start_cast_jobs(main.Where(town["pid"], town["gale"].user.id), sid, ["Ada Fenn"])

    def gone(*_):
        raise main.creator.CreatorError("that document is no longer here (kept an hour); send it again")
    monkeypatch.setattr(main, "_cast_source", gone)                       # the hour passes before it runs
    out = asyncio.run(queued[0](SimpleNamespace(progress="")))
    assert out["name"] == "Ada Fenn"


def test_a_model_that_runs_out_of_room_still_decides_the_rest(api, town, people, monkeypatch):
    """S-8 on the real model: asked for every field at once, its answer was cut off and filled nothing. Generate
    asks in small groups, required first; here a model that cuts off any answer for more than four fields."""
    from services import creator
    stub = main.kobold.generate_answer

    async def short(prompt, params):
        if "left these to you" in prompt and prompt.count('\n- "') > creator.DECIDE_GROUP:
            return '{"set": {"role": "a lamp'                     # cut off mid-answer
        return await stub(prompt, params)
    monkeypatch.setattr(main.kobold, "generate_answer", short)
    sid = _list(api, town)["cast"]["source_id"]
    r = api.post(_url(town, "cast-from-document"), headers=_h(town["tokens"]["editor"]),
                 json={"source_id": sid, "names": ["Ada Fenn"]})
    done = _wait(api, town, r.json()["jobs"][0]["id"])
    assert done["state"] == "done", done
    iv = _generate(api, town, done["interview_id"])                      # the GM's Generate now
    assert iv["status"] == "generated", iv["status"]


def _generate(api, town, iid):
    from tests.test_interviews import _done
    return _done(api.post(_url(town, "interviews", iid, "generate"), headers=_h(town["tokens"]["editor"])))


def test_a_described_person_keeps_their_look_in_the_card_and_the_prompt(api, town, people):
    """2026-12-03: "a nervous boy of fifteen with big ears" reached neither the card's appearance nor its
    look, so the portrait drew the style's default clothes and room."""
    look = {"age": "fifteen", "hair": "unruly brown curls", "eyes": "wide grey eyes", "build": "thin and gangly",
            "face": "big ears, freckles", "clothing": "patched canvas apron over a too-large shirt",
            "setting": "a cluttered lamp shop"}
    people["digest"] = [{"appearance": ["a thin boy with big ears"], **{k: [v] for k, v in look.items()}}]
    people["fill"] = {"appearance": "A thin, nervous boy with big ears and unruly brown curls.", **look}
    said = ("Ada Fenn is fifteen: a thin, nervous boy with big ears, unruly brown curls and wide grey eyes, thin "
            "and gangly, with freckles. He wears a patched canvas apron over a too-large shirt in a cluttered lamp shop.")
    sid = _list(api, town, text=said)["cast"]["source_id"]
    job = api.post(_url(town, "cast-from-document"), headers=_h(town["tokens"]["editor"]),
                   json={"source_id": sid, "names": ["Ada Fenn"]}).json()["jobs"][0]
    done = _wait(api, town, job["id"])
    assert done["state"] == "done", done
    _generate(api, town, done["interview_id"])                           # the GM's Generate now
    made = api.post(_url(town, "interviews", done["interview_id"], "import"), headers=_h(town["tokens"]["editor"]),
                    json={})
    assert made.status_code < 300, made.text
    body = made.json()
    nid = (body.get("imported") or {}).get("card_id")
    assert nid, body.get("imported")
    card = api.get(_url(town, "npcs", nid), headers=_h(town["tokens"]["editor"])).json()["card"]
    assert card["appearance"] == "A thin, nervous boy with big ears and unruly brown curls."
    assert card["extensions"]["whimsy"]["look"] == look
    prompt = api.post(_url(town, "npcs", nid, "portrait-prompt"), headers=_h(town["tokens"]["editor"]),
                      json={}).json()["positive"]
    for part in ("big ears", "unruly brown curls", "wide grey eyes", "patched canvas apron", "a cluttered lamp shop"):
        assert part.lower() in prompt.lower(), part
    assert "manor library" not in prompt and "historical tailoring" not in prompt     # the style's defaults


def test_a_document_that_says_nothing_of_looks_invents_none(api, town, people):
    sid = _list(api, town)["cast"]["source_id"]
    job = api.post(_url(town, "cast-from-document"), headers=_h(town["tokens"]["editor"]),
                   json={"source_id": sid, "names": ["Ada Fenn"]}).json()["jobs"][0]
    iv = api.get(_url(town, "interviews", _wait(api, town, job["id"])["interview_id"]),
                 headers=_h(town["tokens"]["editor"])).json()
    assert all(iv["aspects"][k]["status"] == "open" for k in ("hair", "eyes", "build", "face", "clothing", "setting"))


def test_filling_from_a_document_asks_in_groups(api, town, people):
    """Review: 20+ fields in one answer can run out of room; each fill prompt carries at most FILL_GROUP."""
    every = {a.key: ["noted"] for a in creator_kinds.CHARACTER.aspects if a.shape == "text"}
    people["digest"] = [every]
    sid = _list(api, town, text=DOC + "\nEverything about Ada Fenn is noted.")["cast"]["source_id"]
    job = api.post(_url(town, "cast-from-document"), headers=_h(town["tokens"]["editor"]),
                   json={"source_id": sid, "names": ["Ada Fenn"]}).json()["jobs"][0]
    assert _wait(api, town, job["id"])["state"] == "done"
    fills = [p for p in people["prompts"] if "from their source documents" in p]
    assert len(fills) >= 2 and all(p.count("\n  Notes: ") <= creator.FILL_GROUP for p in fills)



# --- READ_THEN_ASK_PLAN.md S-1: read, then wait for the GM -------------------------------------------
def _make_one(api, town, people, mode="detailed", text=DOC):
    sid = _list(api, town, text=text)["cast"]["source_id"]
    job = api.post(_url(town, "cast-from-document"), headers=_h(town["tokens"]["editor"]),
                   json={"source_id": sid, "names": ["Ada Fenn"], "mode": mode}).json()["jobs"][0]
    done = _wait(api, town, job["id"])
    assert done["state"] == "done", done                 # open required fields don't fail it (D-7)
    return api.get(_url(town, "interviews", done["interview_id"]), headers=_h(town["tokens"]["editor"])).json()


def test_a_cast_person_is_read_then_waits_with_nothing_invented(api, town, people):
    people["digest"] = [{"role": ["keeps the lighthouse"], "age": ["about forty"]}]
    people["fill"] = {"role": "keeps the lighthouse", "age": "about forty"}
    iv = _make_one(api, town, people)
    assert not any("left these to you" in p for p in people["prompts"])            # no decide call
    assert iv["status"] == "asking" and iv["deeper"] is False
    states = {k: v["status"] for k, v in iv["aspects"].items()}
    assert states["role"] == states["age"] == "source" and "ai" not in states.values()
    last = iv["turns"][-1]
    assert last["options"] == [creator.ASK_REST, creator.GENERATE_NOW]
    assert "I read salt-road.md. It settles role in the story, age." in last["text"]
    assert "Still needed: appearance, personality" in last["text"]


def test_a_document_that_settles_every_required_field_ends_with_the_offer(api, town, people):
    req = [a.key for a in creator_kinds.CHARACTER.aspects if a.required and a.key != "name"]
    vals = {k: (["one goal"] if creator_kinds.CHARACTER.named(k).shape == "list" else f"the {k}") for k in req}
    people["digest"] = [{k: [f"the {k}"] for k in req}]
    people["fill"] = vals
    said = " ".join(["Ada Fenn:", "one goal", *(f"the {k}" for k in req)])     # what the document says
    iv = _make_one(api, town, people, text=said)
    assert iv["status"] == "offered" and not any("left these to you" in p for p in people["prompts"])
    assert all(iv["aspects"][k]["status"] == "source" for k in req)


# --- fast or detailed (FAST_OR_DETAILED_PLAN.md S-1) ----------------------------------------------------
def test_a_cast_person_with_no_mode_is_fast_and_ends_generated(api, town, people):
    people["digest"] = [{"role": ["keeps the lighthouse"], "age": ["about forty"]}]
    people["fill"] = {"role": "keeps the lighthouse", "age": "about forty"}
    sid = _list(api, town)["cast"]["source_id"]
    job = api.post(_url(town, "cast-from-document"), headers=_h(town["tokens"]["editor"]),
                   json={"source_id": sid, "names": ["Ada Fenn"]}).json()["jobs"][0]
    done = _wait(api, town, job["id"])
    assert done["state"] == "done" and done["npc"] is None, done
    iv = api.get(_url(town, "interviews", done["interview_id"]), headers=_h(town["tokens"]["editor"])).json()
    states = {k: v["status"] for k, v in iv["aspects"].items()}
    assert iv["status"] == "generated" and iv["deeper"] is True
    assert states["role"] == states["age"] == "source" and states["appearance"] == "ai"


def test_fast_and_detailed_read_the_same_document_the_same_way(api, town, people):
    read = {}
    for mode in ("fast", "detailed"):
        people["digest"] = [{"role": ["keeps the lighthouse"], "age": ["about forty"]}]   # the stub uses them up
        people["fill"] = {"role": "keeps the lighthouse", "age": "about forty"}
        iv = _make_one(api, town, people, mode)
        read[mode] = {k: v["value"] for k, v in iv["aspects"].items() if v["status"] == "source"}
    assert read["fast"] == read["detailed"] == {"role": "keeps the lighthouse", "age": "about forty"}


def test_an_unknown_cast_mode_is_refused(api, town, people):
    sid = _list(api, town)["cast"]["source_id"]
    body = _problem(api.post(_url(town, "cast-from-document"), headers=_h(town["tokens"]["editor"]),
                             json={"source_id": sid, "names": ["Ada Fenn"], "mode": "quick"}), 400, "invalid-request")
    assert body["detail"].startswith("mode"), body


def test_the_page_starts_the_mode_the_gm_picked_and_refuses_another(town, monkeypatch):
    """S-2: the cast panel's two buttons reach start_cast_jobs with their mode."""
    import asyncio

    from appcode.bff.creator import Creator
    page = Creator(_user=town["gale"].claims)
    bad = asyncio.run(page.cast_make(town["pid"], "s", ["Ada Fenn"], "quick"))      # the real start refuses it
    assert not bad["ok"] and "mode" in bad["error"], bad
    seen = []

    def start(w, source_id, names, mode="fast"):
        seen.append(mode)
        return []
    monkeypatch.setattr(main, "start_cast_jobs", start)
    for mode in ("detailed", "fast"):
        assert asyncio.run(page.cast_make(town["pid"], "s", ["Ada Fenn"], mode))["ok"]
    assert seen == ["detailed", "fast"]
