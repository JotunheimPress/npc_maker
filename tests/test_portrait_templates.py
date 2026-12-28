"""Portrait templates per project (N3_PLAN.md S-1, D-3), on the checker, the committed schema and /api/v1.

    .venv/bin/python -m pytest -q tests/test_portrait_templates.py
"""
from __future__ import annotations

import copy
import json

import pytest

import main
from services import portrait_templates as pt
from tests.test_api_v1 import ROOT, _h, _problem, api, run, town  # noqa: F401 - fixtures


def _base(**model):
    doc = pt.built_in()
    doc["name"] = "Harbour noir"
    doc["model"].update(model)
    return doc


def test_the_built_in_and_every_shipped_profile_check():
    assert pt.check(pt.built_in()) == pt.built_in()
    for profile in pt.PROFILES.values():
        assert pt.check({**pt.built_in(), "model": dict(profile)})["model"] == profile


@pytest.mark.parametrize("change, field", [
    (lambda d: d.update(schema="x"), "schema"),
    (lambda d: d.update(name="  "), "name"),
    (lambda d: d.update(name="x" * 61), "name"),
    (lambda d: d.update(colour="red"), "colour"),
    (lambda d: d["style"].update(palette="gold"), "style.palette"),
    (lambda d: d["style"].update(palette=["x"] * 13), "style.palette"),
    (lambda d: d["style"]["camera"].update(iso=100), "style.camera.iso"),
    (lambda d: d["model"].update(family="sd15"), "model.family"),
    (lambda d: d["model"].update(checkpoint="../../etc/passwd"), "model.checkpoint"),
    (lambda d: d["model"].update(width=900), "model.width"),
    (lambda d: d["model"].update(height=2048), "model.height"),
    (lambda d: d["model"].update(steps=0), "model.steps"),
    (lambda d: d["model"].update(steps=True), "model.steps"),
    (lambda d: d["model"].update(sampler="ddim_magic"), "model.sampler"),
    (lambda d: d["model"].update(cfg=0), "model.cfg"),
    (lambda d: d.pop("model"), "model"),
])
def test_a_bad_field_names_itself(change, field):
    doc = pt.built_in()
    change(doc)
    with pytest.raises(pt.TemplateError) as e:
        pt.check(doc)
    assert e.value.field == field


def test_check_tidies_without_changing_meaning():
    doc = pt.built_in()
    doc["name"] = "  Harbour   noir "
    doc["style"]["palette"] = ["gold", " Gold ", "", "navy"]
    got = pt.check(doc)
    assert got["name"] == "Harbour noir" and got["style"]["palette"] == ["gold", "navy"]


def test_the_committed_schema_matches_the_checker():
    committed = json.loads((ROOT / "openapi" / "portrait_template.v1.schema.json").read_text())
    assert committed == pt.json_schema()
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(pt.built_in(), committed)
    for profile in pt.PROFILES.values():
        jsonschema.validate({**pt.built_in(), "model": profile}, committed)
    bad = pt.built_in()
    bad["model"]["width"] = 900
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(bad, committed)


def _url(town, *rest):
    return "/".join([f"/api/v1/projects/{town['pid']}/portrait-templates", *rest])


def test_a_project_starts_with_the_built_in_as_its_default(api, town):
    got = api.get(_url(town), headers=_h(town["tokens"]["viewer"])).json()
    assert got["default"] == pt.BUILT_IN_ID
    assert [(t["id"], t["built_in"], t["is_default"]) for t in got["templates"]] == [
        (pt.BUILT_IN_ID, True, True), (pt.SDXL_PRESET_ID, True, False)]           # the two shipped presets
    _problem(api.put(_url(town, pt.BUILT_IN_ID), headers=_h(town["tokens"]["owner"]),
                     json={"revision": 1, "template": pt.built_in()}), 400, "invalid-request")
    _problem(api.delete(_url(town, pt.BUILT_IN_ID), headers=_h(town["tokens"]["owner"])), 400, "invalid-request")


def test_make_edit_default_and_delete(api, town):
    t = town["tokens"]
    made = api.post(_url(town), headers=_h(t["editor"]), json=_base())
    assert made.status_code == 201, made.text
    tid = made.json()["id"]
    assert made.json()["revision"] == 1 and made.json()["template"]["name"] == "Harbour noir"
    edited = api.put(_url(town, tid), headers=_h(t["owner"]),
                     json={"revision": 1, "template": _base(steps=40)}).json()
    assert edited["revision"] == 2 and edited["template"]["model"]["steps"] == 40
    stale = _problem(api.put(_url(town, tid), headers=_h(t["owner"]), json={"revision": 1, "template": _base()}),
                     409, "conflict")
    assert stale["revision"] == 2
    bad = _problem(api.post(_url(town), headers=_h(t["owner"]), json=_base(width=900)), 400, "invalid-request")
    assert bad["field"] == "model.width"

    listed = api.put(f"/api/v1/projects/{town['pid']}/portrait-templates-default", headers=_h(t["editor"]),
                     json={"id": tid}).json()
    assert listed["default"] == tid
    assert [x["is_default"] for x in listed["templates"]] == [False, False, True]
    assert run(main.default_template(town["pid"]))["model"]["steps"] == 40

    assert api.delete(_url(town, tid), headers=_h(t["owner"])).status_code == 204
    assert api.get(_url(town), headers=_h(t["owner"])).json()["default"] == pt.BUILT_IN_ID   # back to built-in
    assert run(main.default_template(town["pid"])) == pt.check(pt.presets()[pt.BUILT_IN_ID])   # the FLUX.2 preset
    _problem(api.get(_url(town, tid), headers=_h(t["owner"])), 404, "not-found")


def test_who_may_change_templates(api, town):
    t = town["tokens"]
    for who in ("tester", "viewer"):
        _problem(api.post(_url(town), headers=_h(t[who]), json=_base()), 403, "forbidden")
        assert api.get(_url(town), headers=_h(t[who])).status_code == 200          # but may read them
    _problem(api.get(_url(town), headers=_h(t["nobody"])), 404, "not-found")
    tid = api.post(_url(town), headers=_h(t["owner"]), json=_base()).json()["id"]
    _problem(api.put(_url(town, tid), headers=_h(t["viewer"]), json={"revision": 1, "template": _base()}),
             403, "forbidden")
    _problem(api.get(_url(town, tid), headers=_h(t["other project"])), 404, "not-found")


def test_at_most_twenty_and_they_go_with_the_project(api, town):
    t = town["tokens"]["owner"]
    for i in range(pt.MAX_PER_PROJECT):
        assert api.post(_url(town), headers=_h(t), json={**_base(), "name": f"Style {i}"}).status_code == 201
    over = _problem(api.post(_url(town), headers=_h(t), json=_base()), 400, "invalid-request")
    assert "at most 20" in over["detail"]
    run(main.delete_project(town["pid"], cur=town["gale"]))
    assert main._store().templates(town["pid"]) == []


def test_a_template_kept_is_a_copy(api, town):
    doc = _base()
    sent = copy.deepcopy(doc)
    api.post(_url(town), headers=_h(town["tokens"]["owner"]), json=doc)
    assert doc == sent


def test_the_page_lists_copies_and_saves(town):
    from appcode.bff.portraits import Portraits
    owner = Portraits(_user=town["gale"].claims)
    got = run(owner.templates(town["pid"]))
    assert got["ok"] and got["can_write"] and set(got["profiles"]) == set(pt.FAMILIES)
    made = run(owner.save(town["pid"], None, {**pt.built_in(), "name": "Copy"}, None))
    assert made["ok"] and made["revision"] == 1
    stale = run(owner.save(town["pid"], made["id"], made["template"], 5))
    assert not stale["ok"] and stale["stale"]
    bad = run(owner.save(town["pid"], made["id"], {**made["template"], "name": ""}, 1))
    assert bad["field"] == "name"
    assert run(owner.set_default(town["pid"], made["id"]))["default"] == made["id"]
    assert run(owner.delete(town["pid"], made["id"]))["ok"]


def test_generate_queues_behind_a_running_job(town):
    """BORDERS_AND_TASKS_PLAN.md S-4 (was: refused with "you already have … running"): the drawing waits its
    turn, titled and linked, and says how many are ahead; the same request id is still the same job."""
    import asyncio

    from appcode.bff.portraits import Portraits
    from services import jobs
    owner, pid, mara = Portraits(_user=town["gale"].claims), town["pid"], town["mara"]

    async def go():
        hold = asyncio.Event()

        async def wait(job):
            await hold.wait()
            return {}
        cast = jobs.start(pid, town["gale"].user.id, "cast-person", wait, queue=True)
        await asyncio.sleep(0.01)
        queued = await owner.draw(pid, mara, 1, "", "", f"{mara}.2")
        again = await owner.draw(pid, mara, 1, "", "", f"{mara}.2")
        await owner.cancel(pid, queued["id"])
        hold.set()
        while cast.state in ("queued", "running"):
            await asyncio.sleep(0.01)
        return cast, queued, again
    cast, queued, again = run(go())
    assert queued["ok"] and queued["state"] == "queued" and queued["ahead"] == 1, queued
    assert queued["title"] == "Portraits of Mara Vell (1)" and queued["link"] == f"#/create/{mara}"
    assert again["id"] == queued["id"] and cast.state == "done"


def test_the_style_picker_starts_on_the_default_and_lists_the_rest():
    from appcode.ui.style_pick import still_there, style_name, style_options
    listed = {"default": "p1", "templates": [
        {"id": "p1", "preset": True, "template": {"name": "Oil"}}, {"id": "p2", "preset": True, "template": {"name": "Ink"}},
        {"id": "own", "preset": False, "template": {"name": "Trumps <b>"}}]}
    html = style_options(listed, "own")
    assert html.startswith('<option value="">Oil (the default)</option><optgroup label="This project">')
    assert '<option value="own" selected>Trumps &lt;b&gt;</option>' in html and html.count("<option") == 3
    assert html.index("This project") < html.index("Presets") < html.index("Ink")
    assert style_options({}) == '<option value="">The project&#x27;s default</option>'     # not read yet, or npc_maker is down
    assert [still_there(listed, x) for x in ("own", "gone", "p1", "")] == ["own", "", "", ""]
    assert [style_name(listed, x) for x in ("p2", "gone", "draft")] == ["Ink", "", "A style being tried"]
