"""Client manifests (N2_PLAN.md S-6, D-7): what one client may do in one project, narrowing the role.

    .venv/bin/python -m pytest -q tests/test_manifests.py
"""
from __future__ import annotations

import json

import pytest

from services import manifests
from tests.test_api_v1 import ROOT, _h, _problem, api, town  # noqa: F401 - fixtures

BASE = "/api/v1/projects/{pid}"
READ_ONLY = {"schema": "npc_maker.manifest", "version": 1, "world_id": None, "tags": [], "allow": ["read"]}


def _put(api, pid, client, doc, token):
    return api.put(f"/api/v1/projects/{pid}/manifests/{client}", headers=_h(token), content=json.dumps(doc))


def test_a_read_only_manifest_makes_an_editors_client_read_only(api, town):
    pid, mara, t = town["pid"], town["mara"], town["tokens"]
    assert _put(api, pid, "mythwarden", READ_ONLY, t["owner"]).json() == READ_ONLY
    as_mw = {"Jotunheim-Client": "mythwarden"}
    npcs = f"/api/v1/projects/{pid}/npcs"
    assert api.get(npcs, headers=_h(t["editor"], **as_mw)).status_code == 200
    for method, path, kw in (("POST", npcs, {"json": {"card": {"name": "X"}}}),
                             ("POST", f"{npcs}/{mara}/archive", {}),
                             ("POST", f"{npcs}/{mara}/duplicate", {}),
                             ("GET", f"{npcs}/{mara}/card", {})):
        detail = _problem(api.request(method, path, headers=_h(t["editor"], **as_mw), **kw), 403, "forbidden")["detail"]
        assert "mythwarden" in detail
    # Without the header, or as another client, the editor's role alone decides.
    assert api.post(npcs, headers=_h(t["editor"]), json={"card": {"name": "Mine"}}).status_code == 201
    assert api.post(npcs, headers=_h(t["editor"], **{"Jotunheim-Client": "script"}),
                    json={"card": {"name": "Also mine"}}).status_code == 201


def test_a_manifest_never_lets_a_viewer_write(api, town):
    pid, t = town["pid"], town["tokens"]
    everything = {**READ_ONLY, "allow": list(manifests.ALLOW)}
    assert _put(api, pid, "tool", everything, t["owner"]).status_code == 200
    _problem(api.post(f"/api/v1/projects/{pid}/npcs", headers=_h(t["viewer"], **{"Jotunheim-Client": "tool"}),
                      json={"card": {"name": "X"}}), 403, "forbidden")


def test_tags_land_on_what_the_client_creates(api, town):
    pid, mara, t = town["pid"], town["mara"], town["tokens"]["editor"]
    doc = {**READ_ONLY, "tags": ["harbour", " act-1 ", "harbour"], "allow": ["read", "create", "import"]}
    kept = _put(api, pid, "mythwarden", doc, town["tokens"]["owner"]).json()
    assert kept["tags"] == ["harbour", "act-1"]
    mw = {"Jotunheim-Client": "mythwarden"}
    npcs = f"/api/v1/projects/{pid}/npcs"
    made = api.post(npcs, headers=_h(t, **mw), json={"card": {"name": "Pell", "tags": ["dock"]}}).json()
    assert made["tags"] == ["dock", "harbour", "act-1"]
    prof = api.post(f"{npcs}/from-profile", headers=_h(t, **mw), json={"name": "Ana"}).json()
    assert prof["tags"] == ["harbour", "act-1"]
    dup = api.post(f"{npcs}/{mara}/duplicate", headers=_h(t, **mw))
    assert dup.status_code == 201 and {"harbour", "act-1"} <= set(dup.json()["tags"])
    plain = api.post(npcs, headers=_h(t), json={"card": {"name": "Untagged"}}).json()
    assert plain["tags"] == []
    _problem(api.put(f"{npcs}/{made['id']}", headers=_h(t, **mw), json={"card": {"name": "P"}, "revision": 1}),
             403, "forbidden")                                   # "write" isn't in its allow


@pytest.mark.parametrize("doc, field", [
    ({**READ_ONLY, "allow": ["read", "fly"]}, "allow[1]"),
    ({**READ_ONLY, "schema": "other"}, "schema"),
    ({**READ_ONLY, "version": 2}, "version"),
    ({**READ_ONLY, "tags": ["ok", ""]}, "tags[1]"),
    ({**READ_ONLY, "extra": 1}, "extra"),
    ({k: v for k, v in READ_ONLY.items() if k != "allow"}, "allow"),
    ([], "(document)"),
])
def test_an_invalid_manifest_is_a_400_naming_the_field(api, town, doc, field):
    r = _put(api, town["pid"], "tool", doc, town["tokens"]["owner"])
    body = _problem(r, 400, "invalid-request")
    assert body["detail"].startswith(field + ":") and body["field"] == field


def test_only_an_owner_writes_one_and_names_are_checked(api, town):
    pid, t = town["pid"], town["tokens"]
    for who in ("editor", "tester", "viewer"):
        _problem(_put(api, pid, "tool", READ_ONLY, t[who]), 403, "forbidden")
    _problem(_put(api, pid, "tool", READ_ONLY, t["nobody"]), 404, "not-found")
    _problem(api.get(f"/api/v1/projects/{pid}/manifests/tool", headers=_h(t["viewer"])), 404, "not-found")
    _put(api, pid, "tool", READ_ONLY, t["owner"])
    assert api.get(f"/api/v1/projects/{pid}/manifests/tool", headers=_h(t["viewer"])).json() == READ_ONLY
    _problem(_put(api, pid, "Bad Name", READ_ONLY, t["owner"]), 400, "invalid-request")
    _problem(api.get(f"/api/v1/projects/{pid}/npcs", headers=_h(t["owner"], **{"Jotunheim-Client": "no spaces!"})),
             400, "invalid-request")


def test_the_committed_schema_matches_the_checker():
    committed = json.loads((ROOT / "openapi" / "manifest.v1.schema.json").read_text())
    assert committed == manifests.json_schema()
    props = committed["properties"]
    assert set(props) == set(manifests.FIELDS) and props["allow"]["items"]["enum"] == list(manifests.ALLOW)
    assert set(committed["required"]) <= set(manifests.FIELDS)
