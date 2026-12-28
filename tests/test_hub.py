"""Content hubs (jp-parent docs/spec-content-hub.md S-6): styles and characters added, a style published.

    .venv/bin/python -m pytest -q tests/test_hub.py
"""
from __future__ import annotations

import asyncio
import json

import pytest
from bifrost.hub import Folder, Hub, Item, Manifest, read, write

import main
from pantheon_web import auth
from services import hub
from services import portrait_templates as pt
from services.cast_store import MemoryStore
from tests.fake_auth import signed_in
from tests.test_api_v1 import _h, _problem, api, town  # noqa: F401 - fixtures
from tests.test_portraits import _png

ABOUT = {"by": "Someone", "basis": "original", "licence": "CC BY 4.0", "rating": "teen"}
TAM = "tam-00000001"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def halo(tmp_path, monkeypatch):
    h = Hub([Folder("Halo", tmp_path)])
    monkeypatch.setattr(hub, "_HUB", h)
    return h.sources[0]


@pytest.fixture
def admin(jp_auth, town):  # noqa: F811
    who = signed_in(jp_auth, "Root", admin=True)
    jp_auth.store.set_member(town["gale"].user.id, town["pid"], who.user.id, "editor")
    town["tokens"]["admin"] = run(auth.access_token(who.session, town["pid"]))
    return who


def item(kind, hub_id, content, version=1, picture=None):
    return write(Item(Manifest(kind=kind, id=hub_id, version=version, name=content["name"], **ABOUT), content, picture))


def style(name="Harbour noir", **kw):
    return {**pt.built_in(), "name": name, **kw}


def tam(**kw):
    return {"name": "Tam", "description": "A deckhand.", "pronouns": "they/them", "tags": ["dock"],
            "extensions": {"whimsy": {"role": "deckhand", "secret_ids": ["l2"], "import_source": "a whole file"},
                           "narrative_engine": {"v": 1, "template": {}}, "hub": {"id": "x", "version": 9}},
            "character_book": {"entries": [{"id": "own1", "keys": [], "content": "SECRET-a1", "visibility": "restricted",
                                            "access": ["wren-00000002"], "extensions": {"evil": 1}},
                                           {"id": "own2", "content": "SECRET-b2", "visibility": "narrator"}]},
            "unknown_field": "theirs", **kw}


def post(api, town, path, who="editor", **kw):  # noqa: F811
    return api.post(f"/api/v1/projects/{town['pid']}{path}", headers=_h(town["tokens"][who]), **kw)


def add(api, town, status=200, **body):  # noqa: F811
    r = post(api, town, "/hub/add", json=body)
    assert r.status_code == status, r.text
    return r.json()


def styles(api, town):  # noqa: F811
    r = api.get(f"/api/v1/projects/{town['pid']}/portrait-templates", headers=_h(town["tokens"]["editor"])).json()
    return r["default"], [t for t in r["templates"] if not t["preset"]]


def npcs(api, town):  # noqa: F811
    r = api.get(f"/api/v1/projects/{town['pid']}/npcs", headers=_h(town["tokens"]["editor"]))
    return {n["id"]: n for n in r.json()}


# ---- publishing ---------------------------------------------------------------------------------------
def test_a_style_goes_out_and_into_a_second_project(api, town, halo, admin, jp_auth):  # noqa: F811
    made = post(api, town, "/portrait-templates", json=style()).json()
    url = f"/portrait-templates/{made['id']}/hub-item"
    seen = post(api, town, url + "?preview=true", json=ABOUT).json()
    assert {"where": "style › medium", "text": made["template"]["style"]["medium"]} in seen["texts"]
    assert styles(api, town)[1] == [made]                                        # looking saves nothing
    data = post(api, town, url, json=ABOUT).content
    m = read(data).manifest
    assert (m.kind, m.version, m.name, m.by) == ("style", 1, "Harbour noir", "Someone")
    assert town["pid"].encode() not in data and made["id"].encode() not in data
    assert read(data).content == made["template"]

    put = {"content": data, "headers": _h(town["tokens"]["owner"])}
    _problem(api.post("/api/v1/hub/items", **put), 403, "forbidden")             # an owner isn't an admin
    assert not halo.list().items
    put["headers"] = _h(town["tokens"]["admin"])
    r = api.post("/api/v1/hub/items", **put)
    assert r.status_code == 201 and r.json()["id"] == m.id and r.json()["source"] == "Halo"
    assert _problem(api.post("/api/v1/hub/items", **put), 409, "conflict")["reason"] == "already-there"

    listed = api.get("/api/v1/hub/items", headers=_h(town["tokens"]["viewer"])).json()
    assert [(i["id"], i["source"]) for i in listed["items"]] == [(m.id, "Halo")] and not listed["problems"]
    assert not api.get("/api/v1/hub/items?kind=era", headers=_h(town["tokens"]["viewer"])).json()["items"]

    second = jp_auth.store.create_project(town["gale"].user.id, "Second")
    there = {"pid": second.id, "tokens": {"editor": run(auth.access_token(town["gale"].session, second.id))}}
    before = styles(api, there)[0]
    got = add(api, there, styles=[{"id": m.id}])
    default, own = styles(api, there)
    assert default == before == pt.BUILT_IN_ID
    assert [(t["id"], t["template"], t["is_default"]) for t in own] == [
        (got["styles"][0]["template_id"], made["template"], False)]
    assert own[0]["hub"] == {"id": m.id, "version": 1, "source": "Halo"}
    # A copy published from there is an item of its own, naming where it came from (D-6).
    theirs = read(post(api, there, f"/portrait-templates/{own[0]['id']}/hub-item", json=ABOUT).content).manifest
    assert theirs.id != m.id and m.id in theirs.notes


def test_the_id_stays_through_edits_and_not_through_copies(api, town, halo):  # noqa: F811
    t = post(api, town, "/portrait-templates", json=style()).json()
    url = f"/portrait-templates/{t['id']}"
    first = read(post(api, town, url + "/hub-item", json=ABOUT).content).manifest
    now = styles(api, town)[1][0]
    r = api.put(f"/api/v1/projects/{town['pid']}{url}", headers=_h(town["tokens"]["editor"]),
                json={"revision": now["revision"], "template": {**now["template"], "name": "Harbour noir II"}})
    assert r.status_code == 200, r.text
    second = read(post(api, town, url + "/hub-item", json=ABOUT).content).manifest
    assert (second.id, second.version, second.name) == (first.id, 2, "Harbour noir II")
    _problem(post(api, town, "/portrait-templates", json={**now["template"], "hub": now["hub"]}), 400, "invalid-request")


def test_a_duplicate_doesn_t_pass_for_the_published_one(town):  # noqa: F811
    st, pid = main._store(), town["pid"]
    st.put_template(pid, "a", style(), None)
    first = hub.make_style(st, pid, "a", ABOUT)[1]
    twin = st.put_template(pid, "b", st.template(pid, "a").doc, None)
    assert hub.published(twin) == {}
    assert hub.make_style(st, pid, "b", ABOUT)[1].id != first.id


def test_what_a_style_can_t_take_along(api, town, halo):  # noqa: F811
    st = main._store()
    st.put_preset("preset.mine", style("Mine"), None)
    for fallback, kept in (("preset.mine", None), (pt.SDXL_PRESET_ID, pt.SDXL_PRESET_ID)):
        t = post(api, town, "/portrait-templates", json=style(fallback=fallback)).json()
        got = read(post(api, town, f"/portrait-templates/{t['id']}/hub-item", json=ABOUT).content)
        assert got.content.get("fallback") == kept
    _problem(post(api, town, f"/portrait-templates/{pt.BUILT_IN_ID}/hub-item", json=ABOUT), 400, "invalid-request")
    _problem(post(api, town, f"/portrait-templates/{t['id']}/hub-item", json={**ABOUT, "by": ""}), 400, "invalid-request")
    _problem(post(api, town, "/portrait-templates/nope/hub-item", json=ABOUT), 404, "not-found")


def test_only_what_can_be_read_is_published(api, town, halo, admin):  # noqa: F811
    h = _h(town["tokens"]["admin"])
    bad = [b"x", item("style", "s-00000001", {"name": "Bad", "nope": 1}),
           item("character", "c-00000001", {"name": "Bad", "tags": [{"a": 1}]})]
    for data in bad:
        _problem(api.post("/api/v1/hub/items", content=data, headers=h), 400, "invalid-request")
    assert not halo.list().items
    era = item("era", "e-00000001", {"name": "Harbour", "lore": []})
    assert api.post("/api/v1/hub/items", content=era, headers=h).status_code == 201


def test_nowhere_to_publish_to(api, town, monkeypatch, admin):  # noqa: F811
    monkeypatch.setattr(hub, "_HUB", Hub([]))
    h = _h(town["tokens"]["admin"])
    _problem(api.post("/api/v1/hub/items", content=item("style", "s-00000001", style()), headers=h), 503, "unavailable")
    assert api.get("/api/v1/hub/items", headers=h).json() == {"items": [], "problems": []}


# ---- styles ---------------------------------------------------------------------------------------------
def test_the_21st_style_is_refused_before_anything_is_added(api, town, halo):  # noqa: F811
    for n in (1, 2):
        halo.add(item("style", f"s-0000000{n}", style(f"Style {n}")))
    halo.add(item("character", TAM, tam()))
    for n in range(19):
        main._store().put_template(town["pid"], f"t{n}", style(f"Own {n}"), None)
    before = npcs(api, town)
    got = _problem(post(api, town, "/hub/add", json={"styles": [{"id": "s-00000001"}, {"id": "s-00000002"}],
                                                     "characters": [{"id": TAM}]}), 400, "invalid-request")
    assert "room for 1 more" in got["detail"]
    assert len(styles(api, town)[1]) == 19 and npcs(api, town) == before
    add(api, town, styles=[{"id": "s-00000001"}])
    assert len(styles(api, town)[1]) == 20


def test_what_a_style_will_be_drawn_with(api, town, halo, monkeypatch):  # noqa: F811
    from services.comfy import ComfyUnreachable, NotInstalled

    class Comfy:
        have = {"flux"}

        async def installed(self, kind):
            return []

        async def check(self, needs):
            if self.have is None:
                raise ComfyUnreachable()
            for name in needs.values():
                if not any(name.startswith(h) for h in self.have):
                    raise NotInstalled(name)
    monkeypatch.setattr(main, "comfy_client", Comfy)
    monkeypatch.setattr("services.comfy.graphs.needs", lambda profile, installed=None: {"m": profile["checkpoint"]})
    sdxl = dict(pt.PROFILES["sdxl"])
    halo.add(item("style", "a-00000001", style("With one", model=sdxl, fallback=pt.BUILT_IN_ID)))
    halo.add(item("style", "b-00000001", style("Without", model=sdxl)))
    halo.add(item("style", "c-00000001", style("Here", fallback="preset.theirs")))
    main._store().put_preset(pt.BUILT_IN_ID, pt.built_in(), None) if pt.BUILT_IN_ID not in {
        t.id for t in main._store().presets()} else None
    notes = add(api, town, styles=[{"id": i + "-00000001"} for i in "abc"])["notes"]
    assert len(notes) == 3, notes
    assert notes[0].startswith("Here: its fallback preset isn't")
    assert notes[1] == f"With one: {sdxl['checkpoint']} isn't installed, so it will be drawn with {pt.built_in()['name']}"
    assert notes[2].startswith("Without: ") and "nothing to draw with" in notes[2]
    Comfy.have = None                                                            # it can't say: added all the same
    assert add(api, town, styles=[{"id": "b-00000001", "name_taken": "beside"}])["notes"] == []


def test_a_style_that_is_here(api, town, halo):  # noqa: F811
    halo.add(item("style", "s-00000001", style()))
    first = add(api, town, styles=[{"id": "s-00000001"}])["styles"][0]
    again = add(api, town, styles=[{"id": "s-00000001"}])["styles"][0]
    assert (again["how"], again["template_id"]) == ("kept", first["template_id"])
    halo.add(item("style", "s-00000001", style(), version=2))
    newer = add(api, town, styles=[{"id": "s-00000001"}])["styles"][0]
    assert (newer["how"], newer["added_as"]) == ("added", "Harbour noir (2)")    # the old one stays as it is
    assert {t["hub"]["version"] for t in styles(api, town)[1]} == {1, 2}
    add(api, town, 400, styles=[{"id": "s-00000001", "name_taken": "replace"}])


# ---- characters -------------------------------------------------------------------------------------------
def test_a_character(api, town, halo):  # noqa: F811
    halo.add(item("character", TAM, tam(), picture=_png()))
    assert add(api, town, characters=[{"id": TAM}], dry_run=True)["characters"][0]["npc_id"] == ""
    assert "Tam" not in {n["name"] for n in npcs(api, town).values()}
    got = add(api, town, characters=[{"id": TAM}])["characters"][0]
    n = npcs(api, town)[got["npc_id"]]
    card = n["card"]
    assert card["extensions"] == {"whimsy": {"role": "deckhand", "secret_ids": ["l2"]},
                                  "hub": {"id": TAM, "version": 1, "source": "Halo"}}
    e = card["character_book"]["entries"][0]
    assert (e["id"], e["visibility"], e["access"], e["extensions"]) == ("own1", "restricted", ["wren-00000002"], {})
    assert n["has_portrait"] and n["tags"] == ["dock"] and "theirs" not in json.dumps(card)
    assert "SECRET" not in json.dumps(got)
    seen = api.get(f"/api/v1/projects/{town['pid']}/npcs/{n['id']}", headers=_h(town["tokens"]["tester"])).text
    assert "SECRET-b2" not in seen


def test_a_character_who_is_here(api, town, halo):  # noqa: F811
    halo.add(item("character", TAM, tam()))
    mine = main._store().create(town["pid"], {"name": " tam ", "description": "Mine.", "extensions": {
        "narrative_engine": {"v": 1, "template": {"name": "Tam"}}, "other": 1}}, (_png(), "image/png"))
    kept = add(api, town, characters=[{"id": TAM}])["characters"][0]
    assert (kept["how"], kept["npc_id"], kept["here"]["by"]) == ("kept", mine.id, "name")
    assert npcs(api, town)[mine.id]["card"]["description"] == "Mine."
    beside = add(api, town, characters=[{"id": TAM, "name_taken": "beside"}])["characters"][0]
    assert beside["npc_id"] != mine.id
    main._store().delete(town["pid"], beside["npc_id"])
    out = add(api, town, characters=[{"id": TAM, "name_taken": "replace"}])["characters"][0]
    n = npcs(api, town)[mine.id]
    assert (out["how"], out["npc_id"], n["card"]["description"], n["has_portrait"]) == (
        "replaced", mine.id, "A deckhand.", True)
    assert set(n["card"]["extensions"]) == {"whimsy", "hub", "narrative_engine"}
    assert add(api, town, characters=[{"id": TAM}])["characters"][0]["here"]["by"] == "id"


def test_who_counts_as_here(town, halo):  # noqa: F811
    st = main._store()
    halo.add(item("character", TAM, tam()))
    x = halo.list().items[0]

    def npc(name, extra):
        return st.create(town["pid"], {"name": name, "extensions": {"narrative_engine": {"template": {"extra": extra}}}})
    gm = npc("Tam", {"mythwarden": {"owner": "ann"}, "hub": {"id": TAM, "version": 1}})
    assert hub.here(x, [gm], []) is None                                         # one GM's own (D-18)
    assert hub.here(x, [npc("Tamsin", {"hub": {"id": TAM, "version": 1}})], [])["by"] == "id"
    assert hub.here(x, [npc("Tamsin", {"hub": {"published": {"id": TAM, "version": 1, "of": "t"}}})], [])["by"] == "id"
    assert hub.here(x, [st.create(town["pid"], {"name": "Odd", "extensions": {"hub": "x", "narrative_engine": 5}})], []) is None


def test_an_add_that_fails_takes_all_of_it_back(town, halo, monkeypatch):  # noqa: F811
    halo.add(item("style", "s-00000001", style()))
    halo.add(item("character", TAM, tam()))
    halo.add(item("character", "wren-00000002", {"name": "Wren", "description": "New."}, picture=_png()))
    st, pid = main._store(), town["pid"]
    st.create(pid, {"name": "Wren", "description": "Mine."})
    before = {n.id: (n.doc, n.has_portrait) for n in st.npcs(pid)}
    real = MemoryStore.create

    def fails(self, project_id, doc, portrait=None):
        if doc["name"] == "Tam":
            raise RuntimeError("down")
        return real(self, project_id, doc, portrait)
    monkeypatch.setattr(MemoryStore, "create", fails)
    with pytest.raises(RuntimeError):
        run(main.hub_add(pid, [{"id": "s-00000001"}], [{"id": "wren-00000002", "name_taken": "replace"}, {"id": TAM}]))
    assert {n.id: (n.doc, n.has_portrait) for n in st.npcs(pid)} == before and st.templates(pid) == []


def test_what_can_t_be_added(api, town, halo):  # noqa: F811
    halo.add(item("character", "bad-00000001", {"name": "Bad", "tags": [{"a": 1}]}))
    halo.add(item("character", TAM, tam()))
    before = npcs(api, town)
    add(api, town, 400)
    add(api, town, 404, characters=[{"id": "gone-00000001"}])
    add(api, town, 404, styles=[{"id": TAM}])
    add(api, town, 400, characters=[{"id": TAM}, {"id": TAM}])
    add(api, town, 400, characters=[{"id": TAM}, {"id": "bad-00000001"}])
    _problem(post(api, town, "/hub/add", "tester", json={"characters": [{"id": TAM}]}), 403, "forbidden")
    assert npcs(api, town) == before


def test_a_mistake_in_the_setting_is_said(monkeypatch):
    from bifrost.hub import HubError
    monkeypatch.setattr(hub, "_HUB", None)
    monkeypatch.setenv("HUB_SOURCES", '[{"name": "Halo"}]')
    with pytest.raises(HubError):
        hub.hub()


# ---- the page ----------------------------------------------------------------------------------------------
def test_the_page_publishes_for_admins_only(town, halo, admin):  # noqa: F811
    from appcode.bff.hub import HubPage
    pid = town["pid"]
    t = run(main.save_portrait_template(pid, None, style(), None))
    gale, root = HubPage(_user=town["gale"].claims), HubPage(_user=admin.claims)
    page = run(gale.items(pid))
    assert page["ok"] and page["can_write"] and not page["can_publish"] and page["shelf"] == "Halo"
    for ask in (gale.publish, gale.preview):
        assert "admin" in run(ask(pid, t["id"], ABOUT))["error"]
    assert main._store().template(pid, t["id"]).revision == t["revision"]        # and no version used up
    assert run(root.items(pid))["can_publish"]
    assert not run(root.preview(pid, t["id"], {**ABOUT, "basis": "x"}))["ok"]
    assert any(x["text"] == "Someone" for x in run(root.preview(pid, t["id"], ABOUT))["texts"])
    assert run(root.publish(pid, t["id"], ABOUT))["item"]["version"] == 1
    page = run(gale.items(pid))
    assert page["styles"] == [{"id": t["id"], "name": "Harbour noir", "published": 1}]
    i = page["items"][0]
    got = run(gale.add(pid, "style", i["id"], i["version"], i["source"]))
    assert got["added"]["added_as"] == "Harbour noir (2)"
    assert run(gale.items(pid))["items"][0]["here"]["by"] == "id"
    assert not run(gale.add(pid, "era", "x", 1, "Halo"))["ok"]
