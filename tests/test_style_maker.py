"""AI-assisted portrait styles (STYLE_MAKER_PLAN.md): passages read from documents, a style written from them.

    .venv/bin/python -m pytest -q tests/test_style_maker.py
"""
from __future__ import annotations

import asyncio
import json

import pytest

from services import portrait_templates as pt, style_maker as sm
from services.creator import CreatorError

STORY = ("Random shuffled the deck. " + "Filler about the road and the weather. " * 200 + "\n\n"
         "The Trumps were painted on cards that were cold to the touch, each one a portrait so lifelike that the "
         "eyes seemed to follow you. Corwin's Trump showed him in black and silver, a silver rose at his collar.\n\n"
         + "More road, more rain. " * 400 + "\n\nNothing here about cards at all.")


class Model:
    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    async def generate_answer(self, prompt, params):
        self.prompts.append(prompt)
        a = self.answers.pop(0)
        return a if isinstance(a, str) else json.dumps(a)


def _run(coro):
    return asyncio.run(coro)


def test_what_to_look_for():
    assert sm.look_for_words("Amber characters in the style of the Trumps in the story") == ["Amber", "Trumps"]
    assert sm.look_for_words("whatever", "Trumps, Trump cards") == ["Trumps", "Trump cards"]


def test_only_parts_naming_it_are_read_and_passages_are_copied_not_written():
    real = ("The Trumps were painted on cards that were cold to the touch, each one a portrait so lifelike that "
            "the eyes seemed to follow you.")
    m = Model({"passages": [real, "The Trumps glowed with golden fire and sang softly."]})
    got = _run(sm.passages(m, STORY, ["Trumps"]))
    assert len(m.prompts) == 1 and "cold to the touch" in m.prompts[0]           # one part names them
    assert [p.text for p in got] == [real]                                         # the made-up one is dropped


def test_no_part_names_it():
    assert _run(sm.passages(Model(), "Only road and rain.", ["Trumps"])) == []


STYLE = {"name": "Trump card portraits",
         "style": {"medium": "painted card, oil on cold enamel", "aesthetic": ["lifelike portrait", "tarot card"],
                   "lighting": ["soft even light"], "detail": ["eyes that seem to follow you"],
                   "palette": ["black", "silver"], "default_setting": "plain dark card ground",
                   "default_clothing": "court dress in the subject's colours",
                   "camera": {"composition": "head-and-shoulders", "pose": "facing the viewer"},
                   "negative": "photo, blurry"},
         "from": {"medium": [1], "detail": [1], "palette": [2], "aesthetic": [], "lighting": [9]}}
FOUND = [sm.Passage("The Trumps were painted on cards that were cold to the touch, each one a portrait so lifelike "
                    "that the eyes seemed to follow you.", 2),
         sm.Passage("Corwin's Trump showed him in black and silver, a silver rose at his collar.", 2)]


def test_a_style_is_written_with_marks_and_the_projects_model_settings():
    base = pt.built_in()
    d = _run(sm.write_style(Model(STYLE), "Amber characters as the Trumps", FOUND, base))
    assert d.template == pt.check(d.template)
    assert d.template["model"] == base["model"] and d.template["name"] == "Trump card portraits"
    assert d.marks["style.medium"]["by"] == "source" and "cold to the touch" in d.marks["style.medium"]["quote"]
    assert d.marks["style.palette"]["by"] == "source"
    assert d.marks["style.aesthetic"]["by"] == "ai" and d.marks["style.lighting"]["by"] == "ai"   # no / bad number
    assert "model.negative" not in d.marks                                       # FLUX.2 reads none


def test_a_cited_field_whose_words_arent_in_the_passage_is_the_ais():
    s = json.loads(json.dumps(STYLE))
    s["style"]["default_setting"] = "a misty harbour at dawn"
    s["from"]["default_setting"] = [1]
    d = _run(sm.write_style(Model(s), "Trumps", FOUND, pt.built_in()))
    assert d.marks["style.default_setting"]["by"] == "ai"


def test_sdxl_gets_a_negative_and_names_and_limits_are_kept():
    base = pt.built_in()
    base["model"]["family"] = "sdxl"
    s = json.loads(json.dumps(STYLE))
    s["style"]["medium"] = "oil painting in the style of Alphonse Mucha, " + "gilded " * 80
    s["style"]["aesthetic"] = [f"look {i}" for i in range(30)]
    d = _run(sm.write_style(Model(s), "Trumps", FOUND, base, name="Trumps of Amber"))
    assert "Mucha" not in d.template["style"]["medium"] and len(d.template["style"]["medium"]) <= pt.TEXT_MAX
    assert len(d.template["style"]["aesthetic"]) == pt.LIST_MAX
    assert d.template["model"]["negative"] == "photo, blurry" and d.template["name"] == "Trumps of Amber"
    kept = _run(sm.write_style(Model(s), "Trumps painted in the style of Alphonse Mucha", FOUND, base))
    assert "Alphonse Mucha" in kept.template["style"]["medium"]                   # the GM asked for it


@pytest.mark.parametrize("answer", ["not json", {"style": "a string"}, {"style": {}}])
def test_an_unusable_answer_is_an_error_not_half_a_style(answer):
    with pytest.raises(CreatorError):
        _run(sm.write_style(Model(answer), "Trumps", FOUND, pt.built_in()))


def test_a_description_is_needed():
    with pytest.raises(CreatorError):
        _run(sm.write_style(Model(STYLE), "  ", FOUND, pt.built_in()))


# --- S-2: the style job, from the page --------------------------------------------------------------------------
import base64  # noqa: E402

import main  # noqa: E402
from tests.test_api_v1 import api, town  # noqa: E402,F401 - fixtures


@pytest.fixture
def kobold(monkeypatch):
    state = {"passages": [FOUND[0].text, FOUND[1].text], "style": STYLE, "prompts": []}

    async def answer(prompt, params):
        state["prompts"].append(prompt)
        if "Copy, word for word" in prompt:
            return json.dumps({"passages": state["passages"]})
        return state["style"] if isinstance(state["style"], str) else json.dumps(state["style"])
    monkeypatch.setattr(main.kobold, "generate_answer", answer)
    return state


def _wait_style(gm, pid, job_id, timeout=10.0):
    import time
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        r = _run(gm.style_job(pid, job_id))
        if r.get("state") in ("done", "failed", "cancelled"):
            return r
        time.sleep(0.02)
    raise AssertionError("style job didn't finish")


def _gm(town):
    from appcode.bff.portraits import Portraits
    return Portraits(_user=town["gale"].claims)


def test_a_style_job_reads_the_documents_and_returns_an_unsaved_draft(town, kobold):
    gm, pid = _gm(town), town["pid"]
    before = _run(main.portrait_templates(pid))
    doc = {"name": "amber.txt", "data_b64": base64.b64encode(STORY.encode()).decode()}

    async def go():
        r = await gm.make_style(pid, "Amber characters in the style of the Trumps", "", "", [doc])
        assert r["ok"], r
        import asyncio
        for _ in range(500):
            got = await gm.style_job(pid, r["id"])
            if got["state"] in ("done", "failed"):
                return got
            await asyncio.sleep(0.01)
    got = _run(go())
    assert got["state"] == "done", got
    res = got["result"]
    assert res["draft"]["name"] == "Trump card portraits" and res["marks"]["style.medium"]["by"] == "source"
    assert [p["text"] for p in res["passages"]] == [FOUND[0].text, FOUND[1].text]
    assert res["look_for"] == ["Amber", "Trumps"]
    assert sum("Copy, word for word" in p for p in kobold["prompts"]) == 1       # only the part naming them
    assert _run(main.portrait_templates(pid)) == before                          # nothing saved


def test_an_unusable_style_keeps_the_passages_for_a_retry(town, kobold):
    gm, pid = _gm(town), town["pid"]
    kobold["style"] = "not json"

    async def go(**kw):
        import asyncio
        r = await gm.make_style(pid, "Trumps", **kw)
        for _ in range(500):
            got = await gm.style_job(pid, r["id"])
            if got["state"] in ("done", "failed"):
                return got
            await asyncio.sleep(0.01)
    first = _run(go(sources=[{"name": "pasted", "text": STORY}]))["result"]
    assert first["error"] and len(first["passages"]) == 2
    kobold["style"], kobold["prompts"] = STYLE, []
    again = _run(go(passages=first["passages"]))["result"]
    assert again["draft"] and not any("Copy, word for word" in p for p in kobold["prompts"])   # not read again


def test_who_may_write_a_style_and_what_it_needs(town, kobold):
    from appcode.bff.portraits import Portraits
    from tests.fake_auth import signed_in
    pid, jp = town["pid"], town["jp"]
    viewer = signed_in(jp, "Vera", can_create=False)
    jp.store.set_member(town["gale"].user.id, pid, viewer.user.id, "viewer")
    refused = _run(Portraits(_user=viewer.claims).make_style(pid, "Trumps"))
    assert refused["ok"] is False and not kobold["prompts"]
    gm = _gm(town)
    assert "Describe the look" in _run(gm.make_style(pid, "   "))["error"]
    assert "Up to 3" in _run(gm.make_style(pid, "Trumps", sources=[{"name": "x", "text": "y"}] * 4))["error"]


def test_a_running_style_can_be_cancelled_and_a_second_queues(town, monkeypatch):
    import asyncio
    gm, pid = _gm(town), town["pid"]

    async def go():
        hold = asyncio.Event()

        async def slow(prompt, params):
            await hold.wait()
            return "{}"
        monkeypatch.setattr(main.kobold, "generate_answer", slow)
        r = await gm.make_style(pid, "Trumps", sources=[{"name": "pasted", "text": STORY}])
        await asyncio.sleep(0.05)
        second = await gm.make_style(pid, "Trumps again")
        assert second["ok"] and second["state"] == "queued" and second["ahead"] == 1, second
        assert second["title"] == "Style: Trumps again" and second["link"] == f"#/portrait-style/job:{second['id']}"
        await gm.cancel(pid, second["id"])
        await gm.cancel(pid, r["id"])
        for _ in range(200):
            got = await gm.style_job(pid, r["id"])
            if got["state"] in ("cancelled", "failed", "done"):
                return got
            await asyncio.sleep(0.01)
    assert _run(go())["state"] == "cancelled"


# --- Borders (BORDERS_AND_TASKS_PLAN.md S-3) -----------------------------------------------------------------------
def test_a_border_is_written_and_marked():
    s = json.loads(json.dumps(STYLE))
    s["style"]["border"] = "painted cards cold to the touch, a thin gilt edge"
    s["style"]["lettering"] = "Blackletter"
    s["from"]["border"] = [1]
    d = _run(sm.write_style(Model(s), "Trumps", FOUND, pt.built_in()))
    assert d.template["border"] == {"description": "painted cards cold to the touch, a thin gilt edge", "name": True,
                                    "lettering": "blackletter"}
    assert d.marks["border.description"]["by"] == "source"
    s["from"]["border"], s["style"]["border"], s["style"]["lettering"] = [], "a carved oak frame", "comic sans"
    d = _run(sm.write_style(Model(s), "Trumps", FOUND, pt.built_in()))
    assert d.marks["border.description"]["by"] == "ai" and d.template["border"]["lettering"] == "roman"


def test_no_border_written_is_none_even_if_the_base_had_one():
    base = pt.check({**pt.built_in(), "border": {"description": "an old frame", "name": True}})
    d = _run(sm.write_style(Model(STYLE), "Trumps", FOUND, base))
    assert "border" not in d.template and "border.description" not in d.marks
