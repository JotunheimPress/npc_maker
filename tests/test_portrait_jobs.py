"""Portrait jobs, candidates and approval (N3_PLAN.md S-4, D-6, D-7), through /api/v1 on the fake ComfyUI.

    .venv/bin/python -m pytest -q tests/test_portrait_jobs.py
"""
from __future__ import annotations

import socket
import time

import httpx
import pytest

import main
from services import gpu
from services import portrait_templates as pt
from services.comfy import ComfyClient
from tests import fake_comfy_server as fake
from tests.test_api_v1 import _h, _problem, api, town  # noqa: F401 - fixtures
from tests.test_brief import EVERYTHING, _brief
from tests.test_creator import model  # noqa: F401 - fixture


@pytest.fixture
def comfy(monkeypatch):
    fake.STATE.reset()
    monkeypatch.setattr(main, "comfy_client",
                        lambda: ComfyClient("http://comfy.test", poll_s=0.01, transport=httpx.ASGITransport(app=fake.app)))
    return fake.STATE


def _url(town, *rest):
    return "/".join([f"/api/v1/projects/{town['pid']}", *rest])


def _start(api, town, who="editor", npc=None, **body):
    return api.post(_url(town, "npcs", npc or town["mara"], "portrait-jobs"), headers=_h(town["tokens"][who]),
                    json=body)


def _wait(api, town, job_id, who="editor", until=("done", "failed", "cancelled"), timeout=10.0) -> dict:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        got = api.get(_url(town, "jobs", job_id), headers=_h(town["tokens"][who])).json()
        if got["state"] in until:
            return got
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} still {got['state']}")


def test_a_job_keeps_candidates_and_approval_sets_the_portrait(api, town, comfy):
    t = town["tokens"]
    before = main._store().npc(town["pid"], town["mara"])
    r = _start(api, town, count=3, seed=77)
    assert r.status_code == 202, r.text
    job = _wait(api, town, r.json()["id"])
    assert job["state"] == "done" and job["kind"] == "portrait" and len(job["candidate_ids"]) == 3, job
    assert main._store().portrait(town["pid"], town["mara"]) is None                 # nothing until approved
    listed = api.get(_url(town, "npcs", town["mara"], "portrait-candidates"), headers=_h(t["editor"])).json()
    assert {c["id"] for c in listed} == set(job["candidate_ids"])
    c = listed[0]
    default = pt.built_in()["model"]                                  # FLUX.2 Klein since Q-1
    assert c["seed"] == 77 and c["checkpoint"] == default["checkpoint"] and c["family"] == default["family"]
    assert c["template_id"] == pt.BUILT_IN_ID and c["template_revision"] == 1 and c["prompt"].startswith("Cinematic")
    assert c["negative"] == default["negative"] and c["approved_at"] is None
    graph = comfy.graphs[-1]
    seeds = [n["inputs"].get("seed", n["inputs"].get("noise_seed")) for n in graph.values()
             if {"seed", "noise_seed"} & set(n["inputs"])]
    assert seeds == [77] and graph["4"]["inputs"]["batch_size"] == 3
    pic = api.get(_url(town, "portrait-candidates", c["id"]), headers=_h(t["editor"]))
    assert pic.status_code == 200 and pic.headers["content-type"] == "image/png" and pic.content.startswith(b"\x89PNG")

    npc = api.post(_url(town, "portrait-candidates", c["id"], "approve"), headers=_h(t["editor"])).json()
    assert npc["has_portrait"] and npc["revision"] == before.revision
    assert main._store().portrait(town["pid"], town["mara"])[0] == pic.content
    second = _wait(api, town, _start(api, town, count=1).json()["id"])                # a second job
    assert second["state"] == "done"
    assert main._store().portrait(town["pid"], town["mara"])[0] == pic.content         # didn't replace it
    assert api.delete(_url(town, "portrait-candidates", second["candidate_ids"][0]),
                      headers=_h(t["owner"])).status_code == 204
    _problem(api.get(_url(town, "portrait-candidates", second["candidate_ids"][0]), headers=_h(t["owner"])),
             404, "not-found")


def test_the_gm_s_prompt_and_a_template_are_used(api, town, comfy):
    t = town["tokens"]
    made = api.post(_url(town, "portrait-templates"), headers=_h(t["owner"]),
                    json={**pt.built_in(), "name": "Quick", "model": pt.PROFILES["flux2"]}).json()
    job = _wait(api, town, _start(api, town, template_id=made["id"], prompt="  A  keeper\nat dusk ", count=1).json()["id"])
    assert job["state"] == "done", job
    c = api.get(_url(town, "npcs", town["mara"], "portrait-candidates"), headers=_h(t["editor"])).json()[0]
    assert c["prompt"] == "A keeper at dusk" and c["family"] == "flux2" and c["negative"] == ""
    assert c["template_id"] == made["id"]
    assert comfy.graphs[-1]["2"]["inputs"]["text"] == "A keeper at dusk"
    assert "A keeper" not in str(main._store().npc(town["pid"], town["mara"]).doc)   # never on the card


def test_the_same_request_id_is_the_same_job(api, town, comfy):
    a = _start(api, town, request_id="click-1", count=1).json()
    b = _start(api, town, request_id="click-1", count=1).json()
    assert a["id"] == b["id"]
    _wait(api, town, a["id"])
    assert _start(api, town, request_id="click-1", count=1).json()["id"] == a["id"]     # finished: still the same
    assert len(comfy.graphs) == 1


def test_cancel_while_queued_and_while_drawing(api, town, comfy):
    comfy.hold = True
    drawing = _start(api, town, who="owner", count=1).json()
    _wait(api, town, drawing["id"], who="owner", until=("running",))
    queued = _start(api, town, who="editor", count=1).json()
    assert api.get(_url(town, "jobs", queued["id"]), headers=_h(town["tokens"]["editor"])).json()["state"] == "queued"
    api.post(_url(town, "jobs", queued["id"], "cancel"), headers=_h(town["tokens"]["editor"]))
    assert _wait(api, town, queued["id"])["state"] == "cancelled"
    end = time.monotonic() + 5
    while not comfy.graphs and time.monotonic() < end:
        time.sleep(0.02)
    api.post(_url(town, "jobs", drawing["id"], "cancel"), headers=_h(town["tokens"]["owner"]))
    done = _wait(api, town, drawing["id"], who="owner")
    assert done["state"] == "cancelled" and done["candidate_ids"] == []
    assert len(comfy.graphs) == 1                                                       # the queued one never drew
    assert main._store().candidates(town["pid"], town["mara"]) == []
    _problem(api.post(_url(town, "jobs", drawing["id"], "cancel"), headers=_h(town["tokens"]["editor"])),
             404, "not-found")                                                          # someone else's job


def test_comfyui_down_fails_the_job_and_leaves_the_card(api, town, monkeypatch):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    monkeypatch.setattr(main, "comfy_client", lambda: ComfyClient(f"http://127.0.0.1:{port}", timeout=2))
    before = main._store().npc(town["pid"], town["mara"])
    done = _wait(api, town, _start(api, town).json()["id"])
    assert done["state"] == "failed" and "ComfyUI can't be reached right now" in done["error"]
    after = main._store().npc(town["pid"], town["mara"])
    assert after.revision == before.revision and not after.has_portrait


def test_a_missing_checkpoint_fails_before_drawing(api, town, comfy):
    made = api.post(_url(town, "portrait-templates"), headers=_h(town["tokens"]["owner"]),
                    json={**pt.built_in(), "name": "Gone", "model": {**pt.PROFILES["sdxl"],
                                                                     "checkpoint": "realvisxl.safetensors"}}).json()
    done = _wait(api, town, _start(api, town, template_id=made["id"]).json()["id"])
    assert done["state"] == "failed" and done["error"] == "realvisxl.safetensors isn't installed in ComfyUI"
    assert comfy.graphs == []


def test_comfyui_failing_says_why(api, town, comfy):
    comfy.fail = "CUDA out of memory"
    done = _wait(api, town, _start(api, town).json()["id"])
    assert done["state"] == "failed" and "CUDA out of memory" in done["error"]
    assert main._store().candidates(town["pid"], town["mara"]) == []


def test_a_brief_job_waits_for_a_drawing(api, town, comfy, model):
    """A brief job (the model) and a portrait job (ComfyUI) never hold the GPU at once (D-6)."""
    model["decide"] = EVERYTHING
    comfy.hold = True
    drawing = _start(api, town, who="owner", count=1).json()
    end = time.monotonic() + 5
    while not comfy.graphs and time.monotonic() < end:
        time.sleep(0.02)
    brief = _brief(api, town["pid"], town["tokens"]["editor"]).json()
    time.sleep(0.2)
    assert api.get(_url(town, "jobs", brief["id"]), headers=_h(town["tokens"]["editor"])).json()["state"] == "queued"
    assert model["prompts"] == []                                                       # the model wasn't asked
    comfy.hold = False
    assert _wait(api, town, drawing["id"], who="owner")["state"] == "done"
    assert _wait(api, town, brief["id"])["state"] == "done"
    assert not gpu.busy()


def test_who_may_draw_and_see_candidates(api, town, comfy):
    for who in ("tester", "viewer"):
        _problem(_start(api, town, who=who), 403, "forbidden")
        _problem(api.get(_url(town, "npcs", town["mara"], "portrait-candidates"), headers=_h(town["tokens"][who])),
                 403, "forbidden")
    _problem(_start(api, town, who="nobody"), 404, "not-found")
    _problem(_start(api, town, npc="nope"), 404, "not-found")
    _problem(_start(api, town, template_id="gone"), 404, "not-found")
    for bad in ({"count": 0}, {"count": 5}, {"seed": -1}):
        _problem(_start(api, town, **bad), 400, "invalid-request")
    assert comfy.graphs == []


def test_a_second_job_queues_behind_the_first(api, town, comfy):
    """As the page's (PORTRAIT_API_PLAN.md D-2): no 409 for a second unfinished job; it waits, saying so."""
    comfy.hold = True
    first = _start(api, town, count=1)
    second = _start(api, town, count=2)
    assert (first.status_code, second.status_code) == (202, 202), second.text
    first, second = first.json(), second.json()
    assert second["id"] != first["id"] and second["state"] == "queued" and second["ahead"] >= 1
    assert second["title"] == "Portraits of Mara Vell (2)" and second["result"] is None
    assert _start(api, town, count=1, request_id="r1").json()["id"] == \
        _start(api, town, count=1, request_id="r1").json()["id"]                  # the same request, the same job
    for jid in [first["id"], second["id"]]:
        api.post(_url(town, "jobs", jid, "cancel"), headers=_h(town["tokens"]["editor"]))
    comfy.hold = False
    assert _wait(api, town, first["id"])["state"] == "cancelled"


def test_too_many_unfinished_is_a_409(api, town, comfy, monkeypatch):
    from services import jobs
    comfy.hold = True
    monkeypatch.setattr(jobs, "QUEUE_MAX", 1)
    first = _start(api, town, count=1).json()
    _problem(_start(api, town, count=1), 409, "conflict")
    api.post(_url(town, "jobs", first["id"], "cancel"), headers=_h(town["tokens"]["editor"]))
    comfy.hold = False


def test_old_unapproved_candidates_are_pruned(api, town, comfy, monkeypatch):
    done = _wait(api, town, _start(api, town, count=2).json()["id"])
    keep = done["candidate_ids"][0]
    api.post(_url(town, "portrait-candidates", keep, "approve"), headers=_h(town["tokens"]["editor"]))
    monkeypatch.setattr(main, "CANDIDATE_DAYS", -1)                                      # everything is "old"
    _wait(api, town, _start(api, town, count=1).json()["id"])
    ids = [c.id for c in main._store().candidates(town["pid"], town["mara"])]
    assert keep in ids and done["candidate_ids"][1] not in ids


def test_flux2_uses_the_encoder_and_vae_comfyui_has(api, town, comfy, monkeypatch):
    """Review fix: FLUX.2's text encoder and VAE are picked from what is installed, not only the first choice."""
    monkeypatch.setitem(fake.INSTALLED, "VAELoader", ("vae_name", ["full_encoder_small_decoder.safetensors"]))
    made = api.post(_url(town, "portrait-templates"), headers=_h(town["tokens"]["owner"]),
                    json={**pt.built_in(), "name": "Klein", "model": pt.PROFILES["flux2"]}).json()
    job = _wait(api, town, _start(api, town, template_id=made["id"], count=1).json()["id"])
    assert job["state"] == "done", job
    assert "full_encoder_small_decoder.safetensors" in str(comfy.graphs[-1])


def test_a_job_past_its_limit_stops_comfyui_too(api, town, comfy, monkeypatch):
    """Review fix: a timed-out drawing is interrupted before the GPU turn is given back."""
    from services import jobs
    monkeypatch.setattr(jobs, "LIMIT_S", 0.3)
    comfy.hold = True
    job = _wait(api, town, _start(api, town, count=1).json()["id"])
    assert job["state"] == "failed" and "longer than" in job["error"], job
    assert [j["state"] for j in comfy.jobs.values()] == ["interrupted"]


def test_only_portrait_jobs_have_a_time_limit():
    """Review fix: brief and cast jobs run as long as they need; a time-out inside a job keeps its message."""
    import asyncio

    from services import jobs

    async def slow(job):
        await asyncio.sleep(0.05)
        return {"ok": 1}

    async def own_timeout(job):
        raise TimeoutError("ComfyUI didn't finish in time")

    async def go():
        a = jobs.start("p", "u-slow", "cast-person", slow)
        b = jobs.start("p", "u-own", "portrait", own_timeout, limit_s=5)
        while a.state in ("queued", "running") or b.state in ("queued", "running"):
            await asyncio.sleep(0.01)
        return a, b
    a, b = asyncio.run(go())
    assert a.state == "done" and b.state == "failed" and b.error == "ComfyUI didn't finish in time"


# --- Try it: a sample drawn with an unsaved style (STYLE_MAKER_PLAN.md S-3) --------------------------------------
def _draft(**style):
    d = pt.built_in()
    d["name"] = "Trump card portraits"
    d["style"] = {**d["style"], "medium": "painted tarot card, oil on enamel", **style}
    return d


def test_a_sample_is_drawn_with_the_unsaved_style_and_kept_as_a_draft_candidate(api, town, comfy):
    import asyncio
    from types import SimpleNamespace
    saved = asyncio.run(main.portrait_templates(town["pid"]))
    job = SimpleNamespace(progress="", on_cancel=None)
    out = asyncio.run(main.draw_portraits(job, town["pid"], town["mara"], "editor", count=1, draft=_draft()))
    c = main._store().candidates(town["pid"], town["mara"])
    c = next(x for x in c if x.id == out["candidate_ids"][0])
    assert c.prompt.startswith("Painted tarot card, oil on enamel") or "painted tarot card" in c.prompt.lower()
    assert (c.template_id, c.template_revision) == ("draft", 0)
    assert asyncio.run(main.portrait_templates(town["pid"])) == saved             # nothing saved


def test_an_invalid_draft_names_its_field(town):
    import asyncio
    from appcode.bff.portraits import Portraits
    bad = _draft()
    bad["style"]["palette"] = "not a list"
    r = asyncio.run(Portraits(_user=town["gale"].claims).draw_sample(town["pid"], town["mara"], bad))
    assert r["ok"] is False and r["field"] == "style.palette"


# --- Borders: the name lettered on the drawn picture (BORDERS_AND_TASKS_PLAN.md S-2) -------------------------------
def test_a_bordered_style_letters_the_name_only_when_asked(api, town, comfy):
    import asyncio
    import io
    from types import SimpleNamespace
    from PIL import Image, ImageChops

    def draw(border):
        d = _draft()
        if border is not None:
            d["border"] = border
        job = SimpleNamespace(progress="", on_cancel=None)
        out = asyncio.run(main.draw_portraits(job, town["pid"], town["mara"], "editor", count=1, seed=5, draft=d))
        c = next(x for x in main._store().candidates(town["pid"], town["mara"]) if x.id == out["candidate_ids"][0])
        pic = main._store().candidate_image(town["pid"], c.id)[0]
        return c, pic, comfy.graphs[-1]

    plain, plain_pic, _ = draw(None)
    framed, framed_pic, graph = draw({"description": "a gilt-edged tarot card", "name": True, "lettering": "roman"})
    assert "framed by a gilt-edged tarot card" in framed.prompt and "no borders" in plain.prompt
    unnamed, unnamed_pic, _ = draw({"description": "a gilt-edged tarot card", "name": False})
    a, b, c = (Image.open(io.BytesIO(x)).convert("RGB") for x in (plain_pic, framed_pic, unnamed_pic))
    box = ImageChops.difference(a, b).getbbox()
    assert box is not None and box[1] >= a.height * 0.88                   # lettered at the foot only
    assert ImageChops.difference(a, c).getbbox() is None                    # no name: as drawn
