"""Portrait presets (PRESETS_PLAN.md): the app-wide library, a project's default, the SDXL fallback, and
who may change presets.

    .venv/bin/python -m pytest -q tests/test_presets.py
"""
from __future__ import annotations

import main
from services import portrait_templates as pt
from services import portrait_prompt as pp
from tests.test_api_v1 import _h, _problem, api, run, town  # noqa: F401 - fixtures


def _url(town, *rest):
    return "/".join([f"/api/v1/projects/{town['pid']}/portrait-templates", *rest])


def _default(town) -> dict:
    return run(main.template_for(town["pid"]))


def test_a_project_with_no_default_draws_with_flux2(town):
    got = _default(town)
    assert got["id"] == pt.BUILT_IN_ID and got["preset"] and got["template"]["model"]["family"] == "flux2"


def test_a_chosen_preset_is_the_default_and_a_project_template_wins_over_it(api, town):
    owner = _h(town["tokens"]["owner"])
    r = api.put(f"/api/v1/projects/{town['pid']}/portrait-templates-default", headers=owner,
                json={"id": pt.SDXL_PRESET_ID})
    assert r.status_code == 200, r.text
    assert _default(town)["id"] == pt.SDXL_PRESET_ID
    mine = api.post(_url(town), headers=owner, json={**pt.built_in(), "name": "Ours"}).json()
    api.put(f"/api/v1/projects/{town['pid']}/portrait-templates-default", headers=owner, json={"id": mine["id"]})
    assert _default(town)["id"] == mine["id"]
    listed = api.get(_url(town), headers=owner).json()
    assert [t["id"] for t in listed["templates"] if t["is_default"]] == [mine["id"]]
    assert [t["preset"] for t in listed["templates"]] == [True, True, False]


def test_a_deleted_default_preset_leaves_the_project_on_flux2(town):
    pid = town["pid"]
    made = run(main.save_portrait_preset(None, {**pt.built_in(), "name": "Abbey"}, None))
    run(main.set_default_portrait_template(pid, made["id"]))
    assert _default(town)["id"] == made["id"]
    run(main.delete_portrait_preset(made["id"]))
    assert _default(town)["id"] == pt.BUILT_IN_ID


def test_with_every_preset_gone_the_code_s_built_in_is_used(town):
    for t in main._store().presets():
        main._store().delete_preset(t.id)
    got = _default(town)
    assert got["id"] == pt.BUILT_IN_ID and got["template"] == pt.built_in()
    listed = run(main.portrait_templates(town["pid"]))
    assert [t["id"] for t in listed["templates"]] == [pt.BUILT_IN_ID]


def test_a_project_can_t_change_a_preset(api, town):
    owner = _h(town["tokens"]["owner"])
    for pid in (pt.BUILT_IN_ID, pt.SDXL_PRESET_ID):
        _problem(api.put(_url(town, pid), headers=owner, json={"revision": 1, "template": pt.built_in()}),
                 400, "invalid-request")
        _problem(api.delete(_url(town, pid), headers=owner), 400, "invalid-request")


# --- S-2: the SDXL fallback (D-4) --------------------------------------------------------------------
import pytest  # noqa: E402

from tests import fake_comfy_server as fake  # noqa: E402
from tests.test_portrait_jobs import _start, _wait, comfy  # noqa: E402,F401 - fixture


@pytest.fixture
def no_flux(comfy, monkeypatch):
    """ComfyUI with room only for SDXL: no FLUX.2 or Z-Image."""
    monkeypatch.setitem(fake.INSTALLED, "UNETLoader", ("unet_name", []))
    return comfy


def test_without_flux2_the_default_draws_with_the_sdxl_preset(api, town, no_flux):
    job = _wait(api, town, _start(api, town, count=1).json()["id"])
    assert job["state"] == "done", job
    assert job["note"] == ("drawn with Cinematic Aristocratic Fantasy (SDXL): flux-2-klein-4b.safetensors "
                           "isn't installed")
    c = api.get(f"/api/v1/projects/{town['pid']}/npcs/{town['mara']}/portrait-candidates",
                headers=_h(town["tokens"]["editor"])).json()[0]
    assert (c["family"], c["template_id"]) == ("sdxl", pt.SDXL_PRESET_ID)
    assert no_flux.graphs[-1]["4"]["class_type"] == "EmptyLatentImage"


def test_with_flux2_there_no_fallback_is_used(api, town, comfy):
    job = _wait(api, town, _start(api, town, count=1).json()["id"])
    assert job["state"] == "done" and job["note"] == "", job


def test_a_missing_fallback_fails_naming_both(api, town, no_flux, monkeypatch):
    monkeypatch.setitem(fake.INSTALLED, "CheckpointLoaderSimple", ("ckpt_name", []))
    job = _wait(api, town, _start(api, town, count=1).json()["id"])
    assert job["state"] == "failed", job
    assert "flux-2-klein-4b.safetensors isn't installed" in job["error"]
    assert "juggernautXL_ragnarokBy.safetensors isn't installed" in job["error"]


def test_a_deleted_fallback_fails_plainly(api, town, no_flux):
    run(main.delete_portrait_preset(pt.SDXL_PRESET_ID))
    job = _wait(api, town, _start(api, town, count=1).json()["id"])
    assert job["state"] == "failed" and "its fallback preset is gone" in job["error"], job


def test_a_fallback_must_be_another_preset(api, town):
    owner = _h(town["tokens"]["owner"])
    bad = _problem(api.post(_url(town), headers=owner, json={**pt.built_in(), "fallback": "preset.nope"}),
                   400, "invalid-request")
    assert bad.get("field") == "fallback"
    _problem(api.post(_url(town), headers=owner, json={**pt.built_in(), "fallback": "some-template"}),
             400, "invalid-request")
    ok = api.post(_url(town), headers=owner, json={**pt.built_in(), "name": "Ours", "fallback": pt.SDXL_PRESET_ID})
    assert ok.status_code == 201 and ok.json()["template"]["fallback"] == pt.SDXL_PRESET_ID
    with pytest.raises(pt.TemplateError):
        run(main.save_portrait_preset(pt.SDXL_PRESET_ID, {**pt.presets()[pt.SDXL_PRESET_ID],
                                                          "fallback": pt.SDXL_PRESET_ID}, 1))


# --- S-4: admins manage the library (D-1, D-7) -------------------------------------------------------
from pantheon_web import auth  # noqa: E402
from tests.fake_auth import signed_in  # noqa: E402

PRESETS = "/api/v1/portrait-presets"


@pytest.fixture
def admin(town):
    """An admin's token (no project), and a GM's for comparison."""
    ada = signed_in(town["jp"], "Ada Admin", admin=True)
    return {"admin": _h(run(auth.access_token(ada.session))), "gm": _h(town["tokens"]["owner"])}


def test_admins_make_edit_and_delete_presets(api, town, admin):
    listed = api.get(PRESETS, headers=admin["gm"]).json()
    assert [p["id"] for p in listed] == [pt.BUILT_IN_ID, pt.SDXL_PRESET_ID] and all(p["preset"] for p in listed)
    made = api.post(PRESETS, headers=admin["admin"], json={**pt.built_in(), "name": "Abbey"})
    assert made.status_code == 201, made.text
    pid = made.json()["id"]
    assert pid.startswith("preset.") and made.json()["revision"] == 1
    edited = api.put(f"{PRESETS}/{pid}", headers=admin["admin"],
                     json={"revision": 1, "template": {**pt.built_in(), "name": "Abbey at dusk"}})
    assert edited.status_code == 200 and edited.json()["revision"] == 2
    stale = _problem(api.put(f"{PRESETS}/{pid}", headers=admin["admin"],
                             json={"revision": 1, "template": pt.built_in()}), 409, "conflict")
    assert stale["revision"] == 2
    bad = _problem(api.post(PRESETS, headers=admin["admin"], json={**pt.built_in(), "name": ""}), 400,
                   "invalid-request")
    assert bad["field"] == "name"
    # every project sees it, and may make it its default
    seen = api.get(f"/api/v1/projects/{town['pid']}/portrait-templates", headers=admin["gm"]).json()
    assert pid in [t["id"] for t in seen["templates"]]
    assert api.delete(f"{PRESETS}/{pid}", headers=admin["admin"]).status_code == 204
    _problem(api.get(f"{PRESETS}/{pid}", headers=admin["gm"]), 404, "not-found")


def test_only_an_admin_changes_presets(api, town, admin):
    for who in ("owner", "editor", "viewer"):
        h = _h(town["tokens"][who])
        _problem(api.post(PRESETS, headers=h, json=pt.built_in()), 403, "forbidden")
        _problem(api.put(f"{PRESETS}/{pt.SDXL_PRESET_ID}", headers=h, json={"revision": 1, "template": pt.built_in()}),
                 403, "forbidden")
        _problem(api.delete(f"{PRESETS}/{pt.SDXL_PRESET_ID}", headers=h), 403, "forbidden")
        assert api.get(PRESETS, headers=h).status_code == 200
    for route in ((("GET", PRESETS)), ("POST", PRESETS), ("DELETE", f"{PRESETS}/{pt.SDXL_PRESET_ID}")):
        _problem(api.request(*route, headers={}), 401, "unauthenticated")
    assert len(main._store().presets()) == 2


def test_the_page_lets_only_admins_change_the_library(town):
    from appcode.bff.portraits import Portraits
    ada = signed_in(town["jp"], "Ada Page Admin", admin=True)
    gm = Portraits(_user=town["gale"].claims)
    got = run(gm.presets())
    assert got["ok"] and not got["can_write"] and [t["id"] for t in got["templates"]][:2] == \
        [pt.BUILT_IN_ID, pt.SDXL_PRESET_ID]
    assert not run(gm.save_preset(None, pt.built_in(), None))["ok"]
    assert not run(gm.delete_preset(pt.SDXL_PRESET_ID))["ok"]
    assert len(main._store().presets()) == 2
    admin = Portraits(_user=ada.claims)
    assert run(admin.presets())["can_write"]
    made = run(admin.save_preset(None, {**pt.built_in(), "name": "Abbey"}, None))
    assert made["ok"] and made["preset"]
    assert run(gm.templates(town["pid"]))["templates"][2]["id"] == made["id"]    # every project sees it
    assert run(admin.delete_preset(made["id"]))["ok"]


# --- review fixes -------------------------------------------------------------------------------------
def test_flux2_can_be_chosen_again_after_its_preset_is_deleted(api, town):
    owner = _h(town["tokens"]["owner"])
    made = api.post(_url(town), headers=owner, json={**pt.built_in(), "name": "Ours"}).json()
    run(main.set_default_portrait_template(town["pid"], made["id"]))
    run(main.delete_portrait_preset(pt.BUILT_IN_ID))
    r = api.put(f"/api/v1/projects/{town['pid']}/portrait-templates-default", headers=owner,
                json={"id": pt.BUILT_IN_ID})
    assert r.status_code == 200 and r.json()["default"] == pt.BUILT_IN_ID, r.text
    assert run(main.default_template(town["pid"])) == pt.built_in()


def test_a_token_jp_auth_refuses_is_401_on_admin_routes(api, town, admin, monkeypatch):
    from services import jp_auth

    async def refused(self, access):
        raise jp_auth.AuthRefused("unauthenticated", "revoked", 401)
    monkeypatch.setattr(type(auth.client()), "me", refused)
    _problem(api.post(PRESETS, headers=admin["admin"], json=pt.built_in()), 401, "unauthenticated")


def test_sdxl_keeps_the_role_and_what_did_not_fit(town):
    from models.schema import CharacterCard
    card = CharacterCard(name="Gull", creator_notes="harbour pilot with an eyepatch",
                         appearance="missing left ear",
                         extensions={"pantheon": {"look": {"build": " ".join(["wiry"] * 30),
                                                           "face": " ".join(["weathered"] * 30)}}})
    text = pp.compile(card, pt.presets()[pt.SDXL_PRESET_ID]).positive
    head, second = text.split("\n\n")[:2]
    assert "eyepatch" in head and pp.estimate_tokens(head) <= pp.SDXL_FIRST_TOKENS
    assert "missing left ear" in second                    # what didn't fit comes next, not dropped
