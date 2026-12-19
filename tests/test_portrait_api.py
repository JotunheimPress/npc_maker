"""The portrait routes another app needs to offer what the page does (PORTRAIT_API_PLAN.md S-1, S-3..S-6):
the style editor's pickers, the prompt of an unsaved edit, Make a style with AI, Try it and import, through /api/v1.

    .venv/bin/python -m pytest -q tests/test_portrait_api.py
"""
from __future__ import annotations

import asyncio
import base64
import json

import main
from services import portrait_templates as pt
from tests.test_api_v1 import _h, _problem, api, town  # noqa: F401 - fixtures
from tests.test_portrait_jobs import _draft, _url, _wait, comfy  # noqa: F401 - fixtures
from tests.test_style_maker import FOUND, STORY, kobold  # noqa: F401 - fixtures


def _run(coro):
    return asyncio.run(coro)


def _post(api, town, who, *path, **kw):
    return api.post(_url(town, *path), headers=_h(town["tokens"][who]), **kw)


# ---- S-1: the style editor's pickers ----------------------------------------------------------------
def test_the_pickers_are_the_pages(api, town):
    got = api.get("/api/v1/portrait-profiles", headers=_h(town["tokens"]["viewer"]))
    assert got.status_code == 200, got.text
    assert got.json() == {"profiles": json.loads(json.dumps(pt.PROFILES)), "samplers": list(pt.SAMPLERS),
                          "schedulers": list(pt.SCHEDULERS), "built_in_id": pt.BUILT_IN_ID}
    _problem(api.get("/api/v1/portrait-profiles"), 401, "unauthenticated")


# ---- S-3: the prompt of an unsaved edit -------------------------------------------------------------
def test_an_unsaved_edits_prompt_is_the_pages(api, town):
    from appcode.bff.studio import Studio
    fields = {"name": "Mara Vey", "pronouns": "she/her", "creator_notes": "Lamplighter of the harbour",
              "appearance": "tall, ink on her fingers", "personality": "Dry. Kind underneath."}
    look = {"hair": "salt-grey braid", "clothing": "an oilskin coat", "setting": "a lamp room at dusk"}
    page = _run(Studio(_user=town["gale"].claims).portrait_prompt(town["pid"], fields, look))
    assert page["ok"], page
    got = _post(api, town, "editor", "npcs", town["mara"], "portrait-prompt", json={"card": fields, "look": look})
    assert got.status_code == 200, got.text
    assert (got.json()["positive"], got.json()["negative"]) == (page["positive"], page["negative"])
    assert "Salt-grey braid" in got.json()["positive"] and "Mara Vey" in got.json()["positive"]
    saved = _post(api, town, "editor", "npcs", town["mara"], "portrait-prompt", json={}).json()
    assert "Salt-grey braid" not in saved["positive"]                                # nothing saved


def test_a_partial_edit_keeps_the_saved_fields(api, town):
    saved = _post(api, town, "editor", "npcs", town["mara"], "portrait-prompt", json={}).json()
    same = _post(api, town, "editor", "npcs", town["mara"], "portrait-prompt", json={"card": {}}).json()
    assert same["positive"] == saved["positive"]


# ---- S-4: Make a style with AI ----------------------------------------------------------------------
def _wait_job(api, town, job_id, who="editor"):
    return _wait(api, town, job_id, who, timeout=15.0)


def test_a_style_job_gives_an_unsaved_draft(api, town, kobold):
    before = _run(main.portrait_templates(town["pid"]))
    doc = {"name": "amber.txt", "data_b64": base64.b64encode(STORY.encode()).decode()}
    r = _post(api, town, "editor", "style-jobs",
              json={"description": "Amber characters in the style of the Trumps", "sources": [doc]})
    assert r.status_code == 202, r.text
    assert r.json()["kind"] == "style" and r.json()["title"].startswith("Style: Amber characters")
    got = _wait_job(api, town, r.json()["id"])
    assert got["state"] == "done", got
    res = got["result"]
    assert res["draft"]["name"] == "Trump card portraits" and pt.check(res["draft"])
    assert [p["text"] for p in res["passages"]] == [FOUND[0].text, FOUND[1].text]
    assert _run(main.portrait_templates(town["pid"])) == before                     # nothing saved


def test_a_retry_sends_the_passages_back_and_reads_nothing(api, town, kobold):
    passages = [{"text": FOUND[0].text, "source": "amber.txt"}]
    r = _post(api, town, "editor", "style-jobs", json={"description": "Trumps", "passages": passages})
    got = _wait_job(api, town, r.json()["id"])
    assert got["state"] == "done", got
    assert not any("Copy, word for word" in p for p in kobold["prompts"])


def test_what_a_style_job_needs(api, town, kobold, monkeypatch):
    from pantheon_web import api_v1
    _problem(_post(api, town, "editor", "style-jobs", json={"description": "  "}), 400, "invalid-request")
    four = [{"name": f"{i}.txt", "text": "x"} for i in range(4)]
    _problem(_post(api, town, "editor", "style-jobs", json={"description": "Trumps", "sources": four}),
             400, "invalid-request")
    monkeypatch.setattr(api_v1, "STYLE_ASK_MAX", 1000)
    big = [{"name": "big.txt", "data_b64": "A" * 2000}]
    got = _problem(_post(api, town, "editor", "style-jobs", json={"description": "Trumps", "sources": big}),
                   400, "invalid-request")
    assert "12 MB" in got["detail"]

    def chunks():                                    # no Content-Length: refused while it streams in (review)
        yield b'{"description": "Trumps", "sources": [{"name": "big.txt", "data_b64": "'
        for _ in range(10):
            yield b"A" * 500
        yield b'"}]}'
    got = _problem(_post(api, town, "editor", "style-jobs", content=chunks()), 400, "invalid-request")
    assert "12 MB" in got["detail"]
    long = _problem(_post(api, town, "editor", "style-jobs", json={"description": "Trumps", "name": "x" * 61}),
                    400, "invalid-request")
    assert long["field"] == "name" and long["detail"].startswith("name: ")      # which field, and why (review)
    _problem(_post(api, town, "tester", "style-jobs", json={"description": "Trumps"}), 403, "forbidden")


# ---- S-5: Try it ------------------------------------------------------------------------------------
def test_try_it_draws_one_picture_with_the_unsaved_style(api, town, comfy):
    before = _run(main.portrait_templates(town["pid"]))
    r = _post(api, town, "editor", "npcs", town["mara"], "portrait-sample", json={"template": _draft()})
    assert r.status_code == 202, r.text
    assert r.json()["title"] == "Try it: Trump card portraits on Mara Vell"
    got = _wait_job(api, town, r.json()["id"])
    assert got["state"] == "done" and len(got["candidate_ids"]) == 1, got
    cands = api.get(_url(town, "npcs", town["mara"], "portrait-candidates"), headers=_h(town["tokens"]["editor"])).json()
    c = next(c for c in cands if c["id"] == got["candidate_ids"][0])
    assert (c["template_id"], c["family"]) == ("draft", _draft()["model"]["family"])
    assert _run(main.portrait_templates(town["pid"])) == before


def test_a_bad_draft_names_its_field(api, town, comfy):
    bad = _draft()
    bad["style"]["palette"] = "not a list"
    got = _problem(_post(api, town, "editor", "npcs", town["mara"], "portrait-sample", json={"template": bad}),
                   400, "invalid-request")
    assert got["field"] == "style.palette"
    _problem(_post(api, town, "tester", "npcs", town["mara"], "portrait-sample", json={"template": _draft()}),
             403, "forbidden")


# ---- S-6: import a style file -----------------------------------------------------------------------
def _file(*docs):
    return {"schema": "npc_maker.portrait_styles", "version": 1, "styles": list(docs)}


def test_an_exported_file_imports_as_new_styles(api, town):
    one = _draft()
    two = {**_draft(), "name": "Second style"}
    r = _post(api, town, "editor", "portrait-templates", "import", content=json.dumps(_file(one, two)))
    assert r.status_code == 200, r.text
    assert [i["name"] for i in r.json()["imported"]] == ["Trump card portraits", "Second style"]
    again = _post(api, town, "editor", "portrait-templates", "import", content=json.dumps(one)).json()
    assert again["imported"][0]["name"] == "Trump card portraits (2)"                # nothing overwritten


def test_a_bad_file_imports_nothing(api, town):
    before = _run(main.portrait_templates(town["pid"]))
    bad = {**_draft(), "style": {**_draft()["style"], "palette": "not a list"}}
    named = _problem(_post(api, town, "editor", "portrait-templates", "import",
                           content=json.dumps(_file(_draft(), bad))), 400, "invalid-request")
    assert named["field"] == "styles[1].style.palette"                    # which style, which field (review)
    _problem(_post(api, town, "editor", "portrait-templates", "import", content="not json"), 400, "invalid-request")
    big = _problem(_post(api, town, "editor", "portrait-templates", "import", content="x" * (1024 * 1024 + 1)),
                   400, "invalid-request")
    assert "over 1 MB" in big["detail"]
    _problem(_post(api, town, "tester", "portrait-templates", "import", content=json.dumps(_draft())),
             403, "forbidden")
    assert _run(main.portrait_templates(town["pid"])) == before


def test_every_reference_in_the_published_document_resolves():
    """A raw-body route's schema is written in place (review: `StyleAsk` was referenced and never defined)."""
    from pathlib import Path
    doc = json.loads((Path(__file__).resolve().parents[1] / "openapi" / "v1.json").read_text())
    refs = []

    def walk(node):
        if isinstance(node, dict):
            if isinstance(node.get("$ref"), str):
                refs.append(node["$ref"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(doc)
    assert refs
    for ref in refs:
        if not ref.startswith("#/"):                   # a file beside it (openapi/portrait_template.v1.schema.json)
            assert (Path(__file__).resolve().parents[1] / "openapi" / ref.split("#")[0]).exists(), ref
            continue
        target = doc
        for part in ref.removeprefix("#/").split("/"):
            target = target[part]
