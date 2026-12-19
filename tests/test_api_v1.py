"""`/api/v1` (N2_PLAN.md S-5): every route as owner, editor, tester, viewer, no role, a token for another
project and an expired token, through the real app (service.py), with tokens from the fake jp-auth.

    .venv/bin/python -m pytest -q tests/test_api_v1.py
"""
from __future__ import annotations

import asyncio
import io
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import main
from bifrost.auth.tokens import Claims, sign
from pantheon_web import api_v1, auth
from tests.fake_auth import signed_in
from tests.test_export_secrets import NARRATOR, SECRETS, UNDISCOVERED, _everything, _mara

ROOT = Path(__file__).resolve().parents[1]
PEOPLE = ("owner", "editor", "tester", "viewer", "nobody")


def run(coro):
    return asyncio.run(coro)


def _png(colour=(10, 120, 200)) -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (6, 6), colour).save(out, "PNG")
    return out.getvalue()


@pytest.fixture
def api(jp_auth):
    import service
    with TestClient(service.app, base_url="http://127.0.0.1:7865") as c:
        yield c


@pytest.fixture
def town(jp_auth):
    """Gale owns a project with Mara in it (secrets and all); Ed, Tess and Vi have the other roles in it,
    Sam none. Each person's token is a real one for the project, from the fake jp-auth."""
    gale = signed_in(jp_auth, "Gale")
    project = run(main.current_project(gale))
    pid = project["id"]
    mara, ids = _mara(gale, project)
    people = {"owner": gale}
    for role, name in (("editor", "Ed"), ("tester", "Tess"), ("viewer", "Vi")):
        people[role] = signed_in(jp_auth, name, can_create=False)
        jp_auth.store.set_member(gale.user.id, pid, people[role].user.id, role)
    people["nobody"] = signed_in(jp_auth, "Sam", can_create=False)
    other = jp_auth.store.create_project(gale.user.id, "Elsewhere")
    tokens = {k: run(auth.access_token(v.session, pid)) for k, v in people.items()}
    tokens["other project"] = run(auth.access_token(gale.session, other.id))
    key, kid = jp_auth.keys.current()
    tokens["expired"] = sign(Claims.new(gale.user.id, project_id=pid, role="owner", now=1_000_000), key, kid)
    return {"pid": pid, "mara": mara, "ids": ids, "tokens": tokens, "jp": jp_auth, "gale": gale}


def _h(token: str, **more) -> dict:
    return {"Authorization": f"Bearer {token}", **more}


def _secret_free(text: str, ids) -> None:
    for s in (*SECRETS, NARRATOR, UNDISCOVERED, *ids):
        assert s not in text, f"a secret reached them: {s[:30]}"


def _problem(r, status: int, code: str) -> dict:
    assert r.status_code == status, (r.status_code, r.text)
    assert r.headers["content-type"].startswith("application/problem+json"), r.headers["content-type"]
    body = r.json()
    assert body["type"] == "urn:jotunheim:problem:" + code and body["status"] == status, body
    return body


def _calls(pid: str, mara: str, card_png: bytes):
    """Every project route once: (name, method, path, kwargs, what it needs)."""
    base = f"/api/v1/projects/{pid}/npcs"
    return [
        ("list", "GET", base, {}, "read"),
        ("list archived", "GET", base + "?archived=true", {}, "read"),
        ("get", "GET", f"{base}/{mara}", {}, "read"),
        ("card", "GET", f"{base}/{mara}/card?version=3", {}, "read"),
        ("card+secrets", "GET", f"{base}/{mara}/card?secrets=1", {}, "read_secrets"),
        ("portrait", "GET", f"{base}/{mara}/portrait", {}, "read"),
        ("create", "POST", base, {"json": {"card": {"name": "New One", "tags": ["dock"]}}}, "write"),
        ("import", "POST", base + "/import", {"content": card_png, "headers": {"Content-Type": "image/png"}}, "write"),
        ("from-profile", "POST", base + "/from-profile", {"json": {"name": "Profiled", "description": "x"}}, "write"),
        ("duplicate", "POST", f"{base}/{mara}/duplicate", {}, "write"),
        ("save", "PUT", f"{base}/{mara}", {"json": {"card": {"name": "Mara Vell"}, "revision": 999}}, "write"),
        ("drop portrait", "DELETE", f"{base}/{mara}/portrait", {}, "write"),
        ("set portrait", "PUT", f"{base}/{mara}/portrait", {"content": _png(), "headers": {"Content-Type": "image/png"}},
         "write"),                                                    # back again for the next person
        ("archive", "POST", f"{base}/{mara}/archive", {}, "write"),
        ("restore", "POST", f"{base}/{mara}/restore", {}, "write"),
    ]


def test_every_project_route_declares_its_rule():
    routes = [(m, r.path) for r in api_v1.router.routes if r.path.startswith("/api/v1/projects/") for m in r.methods]
    assert routes and set(routes) == set(api_v1.RULES), set(routes) ^ set(api_v1.RULES)
    assert set(api_v1.ACTS) == set(api_v1.RULES)
    unnarrowed = {k for k, act in api_v1.ACTS.items() if act is None}
    # Manifests set the narrowing; a job is only its starter's, narrowed when it started (N3_PLAN.md D-15).
    assert all("/manifests/" in path or "/jobs/" in path for _, path in unnarrowed), unnarrowed


def test_each_route_by_role(api, town):
    from services import access
    pid, mara, ids, tokens = town["pid"], town["mara"], town["ids"], town["tokens"]
    run(main.save_card(pid, mara, main.card_of(main._store().npc(pid, mara)), main._store().npc(pid, mara).revision,
                       _png((200, 30, 30)), cur=town["gale"]))
    card_png = api.get(f"/api/v1/projects/{pid}/npcs/{mara}/card", headers=_h(tokens["owner"])).content
    for who in (*PEOPLE, "other project", "expired"):
        for name, method, path, kw, need in _calls(pid, mara, card_png):
            kw = {**kw, "headers": _h(tokens[who], **kw.get("headers", {}))}
            r = api.request(method, path, **kw)
            label = f"{who}: {name}"
            if who == "expired":
                _problem(r, 401, "unauthenticated")
            elif who in ("nobody", "other project"):
                _problem(r, 404, "not-found")
            elif not access.can(who, need):
                _problem(r, 403, "forbidden")
            elif name == "save":
                assert _problem(r, 409, "conflict")["revision"] >= 1, label          # stale revision
            else:
                assert r.status_code in (200, 201), (label, r.status_code, r.text)
            if who in ("tester", "viewer") and r.status_code == 200:
                _secret_free(_everything(r.content) if path.endswith(("card", "card?version=3")) else r.text, ids)
        if who in ("owner", "editor"):
            got = api.get(f"/api/v1/projects/{pid}/npcs/{mara}", headers=_h(tokens[who])).json()
            assert SECRETS[0] in json.dumps(got["card"])
    assert api.get(f"/api/v1/projects/{pid}/npcs/{mara}", headers={}).status_code == 401


def test_an_npc_is_its_card_whole_and_saves_need_the_revision(api, town):
    pid, mara, t = town["pid"], town["mara"], town["tokens"]["editor"]
    got = api.get(f"/api/v1/projects/{pid}/npcs/{mara}", headers=_h(t)).json()
    assert set(got) == {"id", "project_id", "revision", "name", "tags", "has_portrait", "archived", "created_at",
                        "updated_at", "card"}
    assert got["project_id"] == pid and got["archived"] is None and got["card"]["name"] == "Mara Vell"
    card = {**got["card"], "description": "Keeps the lamps, and a grudge."}
    saved = api.put(f"/api/v1/projects/{pid}/npcs/{mara}", headers=_h(t), json={"card": card, "revision": got["revision"]})
    assert saved.status_code == 200 and saved.json()["revision"] == got["revision"] + 1
    stale = api.put(f"/api/v1/projects/{pid}/npcs/{mara}", headers=_h(t), json={"card": card, "revision": got["revision"]})
    assert _problem(stale, 409, "conflict")["revision"] == got["revision"] + 1
    bad = api.put(f"/api/v1/projects/{pid}/npcs/{mara}", headers=_h(t), json={"card": card})
    assert "revision" in _problem(bad, 400, "invalid-request")["detail"]
    nameless = api.post(f"/api/v1/projects/{pid}/npcs", headers=_h(t), json={"card": {"name": ["not", "text"]}})
    assert "card.name" in _problem(nameless, 400, "invalid-request")["detail"]

    # Archived: out of the list, read-only, back with restore.
    assert api.post(f"/api/v1/projects/{pid}/npcs/{mara}/archive", headers=_h(t)).json()["archived"]
    assert api.get(f"/api/v1/projects/{pid}/npcs", headers=_h(t)).json() == []
    assert [n["id"] for n in api.get(f"/api/v1/projects/{pid}/npcs?archived=true", headers=_h(t)).json()] == [mara]
    now = api.get(f"/api/v1/projects/{pid}/npcs/{mara}", headers=_h(t)).json()
    _problem(api.put(f"/api/v1/projects/{pid}/npcs/{mara}", headers=_h(t), json={"card": card, "revision": now["revision"]}),
             409, "conflict")
    api.post(f"/api/v1/projects/{pid}/npcs/{mara}/restore", headers=_h(t))
    assert [n["id"] for n in api.get(f"/api/v1/projects/{pid}/npcs?tags=x", headers=_h(t)).json()] == []
    assert len(api.get(f"/api/v1/projects/{pid}/npcs?search=mara", headers=_h(t)).json()) == 1


def test_imports_profiles_and_portraits(api, town):
    pid, t = town["pid"], town["tokens"]["owner"]
    base = f"/api/v1/projects/{pid}/npcs"
    spec = {"spec": "chara_card_v2", "spec_version": "2.0", "data": {"name": "Jo Tarn", "description": "A ferryman."}}
    made = api.post(base + "/import", headers=_h(t, **{"Content-Type": "application/json"}), content=json.dumps(spec))
    assert made.status_code == 201 and made.json()["name"] == "Jo Tarn"
    _problem(api.post(base + "/import", headers=_h(t, **{"Content-Type": "text/plain"}), content=b"hi"), 400,
             "invalid-request")
    _problem(api.post(base + "/import", headers=_h(t, **{"Content-Type": "image/png"}), content=b"not a png"), 400,
             "invalid-request")
    prof = api.post(base + "/from-profile", headers=_h(t), json={"name": "Ana", "personality": "Bright",
                                                                  "extensions": {"narrative_engine": {"x": 1}}})
    assert prof.status_code == 201 and prof.json()["card"]["extensions"]["narrative_engine"] == {"x": 1}
    _problem(api.post(base + "/from-profile", headers=_h(t), json={"description": "no name"}), 400, "invalid-request")
    for odd in ({"data": "x"}, {"data": [1]}):
        _problem(api.post(base + "/from-profile", headers=_h(t), json=odd), 400, "invalid-request")

    jo = made.json()["id"]
    _problem(api.get(f"{base}/{jo}/portrait", headers=_h(t)), 404, "not-found")
    put = api.put(f"{base}/{jo}/portrait", headers=_h(t, **{"Content-Type": "image/png"}), content=_png())
    assert put.status_code == 200 and put.json()["has_portrait"]
    pic = api.get(f"{base}/{jo}/portrait", headers=_h(t))
    assert pic.status_code == 200 and pic.headers["content-type"] == "image/png" and pic.content[:8] == b"\x89PNG\r\n\x1a\n"
    _problem(api.put(f"{base}/{jo}/portrait", headers=_h(t, **{"Content-Type": "image/png"}), content=b"nope"), 400,
             "invalid-request")
    assert not api.delete(f"{base}/{jo}/portrait", headers=_h(t)).json()["has_portrait"]
    _problem(api.get(f"{base}/nope", headers=_h(t)), 404, "not-found")


def test_a_deleted_project_is_gone_even_with_a_valid_token(api, town):
    pid, t = town["pid"], town["tokens"]["editor"]
    assert api.get(f"/api/v1/projects/{pid}/npcs", headers=_h(t)).status_code == 200
    run(main.delete_project(pid, cur=town["gale"]))
    _problem(api.get(f"/api/v1/projects/{pid}/npcs", headers=_h(t)), 404, "not-found")
    _problem(api.post(f"/api/v1/projects/{pid}/npcs", headers=_h(t), json={"card": {"name": "Z"}}), 404, "not-found")


def test_the_database_down_is_a_503_problem(api, town, monkeypatch):
    from services.cast_store import Unavailable
    st = main._store()

    def down(*a, **k):
        raise Unavailable("down")
    monkeypatch.setattr(st, "npcs", down)
    r = api.get(f"/api/v1/projects/{town['pid']}/npcs", headers=_h(town["tokens"]["owner"]))
    assert _problem(r, 503, "unavailable") and r.headers["retry-after"] == "5"


def test_health_needs_no_token(api):
    assert api.get("/api/v1/health").json() == {"ok": True, "api": "v1"}


def test_the_committed_openapi_document_is_current():
    committed = json.loads((ROOT / "openapi" / "v1.json").read_text())
    assert committed == json.loads(json.dumps(api_v1.openapi_document())), \
        "regenerate: .venv/bin/python -m pantheon_web.api_v1 > openapi/v1.json"
    for path, ops in committed["paths"].items():
        if path.startswith("/api/v1/projects/"):
            for op in ops.values():
                assert any(s for s in op.get("security", []) if "HTTPBearer" in s), path
    assert re.search(r"Bearer", json.dumps(committed["components"]["securitySchemes"]))
