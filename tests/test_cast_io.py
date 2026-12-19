"""Cast export and import (N3_PLAN.md S-6, D-9), through /api/v1.

    .venv/bin/python -m pytest -q tests/test_cast_io.py
"""
from __future__ import annotations

import base64
import io
import json
import stat
import zipfile

import pytest
from PIL import Image

import main
from services import cast_io
from tests.test_api_v1 import _h, _png, _problem, api, run, town  # noqa: F401 - fixtures
from tests.test_export_secrets import NARRATOR, SECRETS, UNDISCOVERED

LOOK = {"age": "about forty", "hair": "salt-grey braid", "clothing": "an oilskin coat"}


def _url(pid, *rest):
    return "/".join([f"/api/v1/projects/{pid}", *rest])


def _dress(town):
    """Mara gets a portrait, looks and People; Gull, with no portrait, joins her."""
    pid, st = town["pid"], main._store()
    n = st.npc(pid, town["mara"])
    card = main.card_of(n)
    card.extensions = {**card.extensions, "pantheon": {**(card.extensions.get("pantheon") or {}), "look": LOOK,
                                                       "people": [{"name": "Tarn", "relation": "brother", "about": ""}]}}
    run(main.save_card(pid, n.id, card, n.revision, _png((200, 30, 30)), cur=town["gale"]))
    gull = st.create(pid, {"name": "Gull", "description": "A harbour bird with opinions.", "tags": ["bird"]})
    return gull.id


def _export(api, town, who="owner", **q):
    return api.get(_url(town["pid"], "export"), headers=_h(town["tokens"][who]), params=q)


def _import(api, token, pid, data: bytes, part=None) -> dict:
    h = _h(token)
    started = api.post(_url(pid, "imports"), headers=h)
    assert started.status_code == 201, started.text
    iid, size = started.json()["import_id"], part or started.json()["part_max"]
    for off in range(0, len(data), size):
        r = api.put(_url(pid, "imports", iid), headers={**h, "content-type": "application/octet-stream"},
                    params={"offset": off}, content=data[off:off + size])
        assert r.status_code == 200, r.text
    return api.post(_url(pid, "imports", iid, "finish"), headers=h)


def _cards(data: bytes) -> dict:
    """name -> the card spec embedded in each PNG of a cast zip."""
    out = {}
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for name in zf.namelist():
            if name.endswith(".png"):
                text = Image.open(io.BytesIO(zf.read(name))).text
                spec = json.loads(base64.b64decode(text["ccv3"]))
                out[spec["data"]["name"]] = spec
    return out


def _pixels(raw: bytes):
    return Image.open(io.BytesIO(raw)).convert("RGB").tobytes()


NEW_ON_IMPORT = {"image", "id", "created_at", "updated_at"}   # a new NPC: new id, new now


def _same(a, b) -> None:
    da, db = (main.card_of(a).model_dump(exclude=NEW_ON_IMPORT), main.card_of(b).model_dump(exclude=NEW_ON_IMPORT))
    for key in sorted(set(da) | set(db)):
        assert da.get(key) == db.get(key), key


def test_a_cast_goes_to_another_project_whole(api, town):
    gull = _dress(town)
    r = _export(api, town, secrets="true")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
    assert manifest["format"] == "npc_maker_cast" and manifest["secrets"] is True
    assert "project" not in json.dumps(manifest) and town["gale"].user.id not in json.dumps(manifest)
    assert [x["portrait"] for x in manifest["npcs"]] == [False, True]          # Gull, then Mara (by name)

    done = _import(api, town["tokens"]["other project"], _other(town), r.content, part=4096)
    assert done.status_code == 200, done.text
    out = done.json()
    assert sorted(a["name"] for a in out["added"]) == ["Gull", "Mara Vell"] and out["renamed"] == []
    st = main._store()
    for src_id in (town["mara"], gull):
        src = st.npc(town["pid"], src_id)
        new = next(st.npc(_other(town), a["id"]) for a in out["added"] if a["name"] == src.name)
        assert new.id != src.id and new.revision == 1
        _same(src, new)
        if src.has_portrait:
            assert _pixels(st.portrait(_other(town), new.id)[0]) == _pixels(st.portrait(town["pid"], src.id)[0])
        else:
            assert not new.has_portrait
    assert main.card_of(st.npc(_other(town), next(a["id"] for a in out["added"] if a["name"] == "Mara Vell"))) \
        .extensions["pantheon"]["look"] == LOOK


def _other(town) -> str:
    """The "other project" token's project id, read from the token's payload (a test may peek)."""
    body = town["tokens"]["other project"].split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    return claims.get("project_id") or claims.get("pid")


def test_an_import_never_changes_what_is_there(api, town):
    _dress(town)
    before = {n.id: (n.revision, n.doc) for n in main._store().npcs(town["pid"])}
    data = _export(api, town).content
    out = _import(api, town["tokens"]["owner"], town["pid"], data).json()
    assert sorted(r["to"] for r in out["renamed"]) == ["Gull (2)", "Mara Vell (2)"]
    again = _import(api, town["tokens"]["owner"], town["pid"], data).json()
    assert sorted(r["to"] for r in again["renamed"]) == ["Gull (3)", "Mara Vell (3)"]
    for n in main._store().npcs(town["pid"]):
        if n.id in before:
            assert (n.revision, n.doc) == before[n.id]


def test_without_secrets_no_secret_is_in_the_file(api, town):
    _dress(town)
    for who in ("owner", "viewer", "tester"):
        r = _export(api, town, who=who)
        assert r.status_code == 200, (who, r.text)
        text = json.dumps(_cards(r.content))
        for secret in (*SECRETS, NARRATOR, UNDISCOVERED):
            assert secret not in text, (who, secret)
    assert SECRETS[0] in json.dumps(_cards(_export(api, town, secrets="true").content))


def test_choosing_npcs(api, town):
    gull = _dress(town)
    r = _export(api, town, ids=gull)
    assert list(_cards(r.content)) == ["Gull"]
    _problem(_export(api, town, ids="nope"), 404, "not-found")


def _zip(entries: dict, manifest=None, link: str = "") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        if manifest is not False:
            zf.writestr("manifest.json", json.dumps(manifest or {
                "format": "npc_maker_cast", "version": 1, "secrets": False,
                "npcs": [{"file": n, "portrait": False} for n in entries]}))
        for name, data in entries.items():
            zf.writestr(name, data)
        if link:
            info = zipfile.ZipInfo(link)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/etc/passwd")
    return buf.getvalue()


def _good_card() -> bytes:
    from models.schema import CharacterCard
    from services import card_io
    return card_io.export_card_png(CharacterCard(name="Fine"), version=3)


@pytest.mark.parametrize("data, says", [
    (b"not a zip", "isn't a zip"),
    (_zip({"cards/1-x.png": b"x"}, manifest=False), "no manifest.json"),
    (_zip({"../cards/1-x.png": b"x"}), "not a cast file"),
    (_zip({"cards/1-a/../../x.png": b"x"}), "not a cast file"),
    (_zip({"notes.txt": b"hello"}), "not a cast file"),
    (_zip({"cards/1-ok.png": b"\0" * (4 * 1024 ** 2)}), "suspicious compression"),
    (_zip({"cards/1-ok.png": b"just text"}), "not a character card"),
    (_zip({"cards/1-ok.png": b"x"}, manifest={"format": "whimsy_cast", "version": 1, "npcs": []}), "not an npc_maker"),
    (_zip({"cards/1-ok.png": b"x"}, manifest={"format": "npc_maker_cast", "version": 9, "npcs": []}), "newer"),
    (_zip({"cards/1-ok.png": b"x"}, manifest={"format": "npc_maker_cast", "version": 1, "npcs": []}), "don't match"),
])
def test_a_bad_file_is_refused_before_anything_is_written(api, town, data, says):
    before = len(main._store().npcs(town["pid"]))
    bad = _problem(_import(api, town["tokens"]["owner"], town["pid"], data), 400, "invalid-request")
    assert says in bad["detail"], bad
    assert len(main._store().npcs(town["pid"])) == before


def test_a_link_and_a_card_beside_a_bad_one_add_nothing(api, town):
    before = len(main._store().npcs(town["pid"]))
    linked = _zip({"cards/1-fine.png": _good_card()}, link="cards/2-link.png")
    _problem(_import(api, town["tokens"]["owner"], town["pid"], linked), 400, "invalid-request")
    mixed = _zip({"cards/1-fine.png": _good_card(), "cards/2-bad.png": b"nope"})
    _problem(_import(api, town["tokens"]["owner"], town["pid"], mixed), 400, "invalid-request")
    assert len(main._store().npcs(town["pid"])) == before


def test_parts_come_in_order(api, town):
    h = _h(town["tokens"]["owner"])
    iid = api.post(_url(town["pid"], "imports"), headers=h).json()["import_id"]
    put = lambda off, data: api.put(_url(town["pid"], "imports", iid), headers=h, params={"offset": off},  # noqa: E731
                                    content=data)
    assert put(0, b"abcd").json() == {"received": 4}
    late = _problem(put(10, b"efgh"), 409, "conflict")
    assert late["received"] == 4
    _problem(put(4, b"x" * (8 * 1024 ** 2 + 1)), 400, "invalid-request")
    _problem(api.put(_url(town["pid"], "imports", iid), headers=_h(town["tokens"]["editor"]),
                     params={"offset": 4}, content=b"x"), 404, "not-found")           # another person's upload
    _problem(api.put(_url(town["pid"], "imports", "0" * 32), headers=h, params={"offset": 0}, content=b"x"),
             404, "not-found")


def test_who_may_export_and_import(api, town):
    _problem(_export(api, town, who="viewer", secrets="true"), 403, "forbidden")
    _problem(_export(api, town, who="tester", secrets="true"), 403, "forbidden")
    assert _export(api, town, who="editor", secrets="true").status_code == 200
    for who in ("viewer", "tester"):
        _problem(api.post(_url(town["pid"], "imports"), headers=_h(town["tokens"][who])), 403, "forbidden")
    _problem(_export(api, town, who="nobody"), 404, "not-found")


def test_free_names():
    assert cast_io.free_name("Mara", set()) == "Mara"
    assert cast_io.free_name("Mara", {"mara", "mara (2)"}) == "Mara (3)"


def test_free_names_fit_what_the_store_keeps():
    """Review fix: names are compared as stored (spaces joined, cut to NAME_MAX), and the number always fits."""
    from services.cast_store import NAME_MAX, name_key
    long = "N" * NAME_MAX
    got = cast_io.free_name(long, {name_key(long)})
    assert got.endswith(" (2)") and len(got) == NAME_MAX
    assert cast_io.free_name("Mara  Vell", {name_key("Mara Vell")}) == "Mara Vell (2)"


def test_an_import_failing_partway_takes_back_what_it_added(api, town, monkeypatch):
    """Review fix: all or nothing, and with the database down the upload stays to finish again."""
    from services import cast_store
    gull = _dress(town)
    data = _export(api, town).content
    pid, h = _other(town), _h(town["tokens"]["other project"])
    st, made = main._store(), []
    real = type(st).create

    def flaky(self, project_id, doc, portrait=None):
        if made:
            raise cast_store.Unavailable("the database went away")
        n = real(self, project_id, doc, portrait)
        made.append(n.id)
        return n
    monkeypatch.setattr(type(st), "create", flaky)
    iid = api.post(_url(pid, "imports"), headers=h).json()["import_id"]
    api.put(_url(pid, "imports", iid), headers=h, params={"offset": 0}, content=data)
    _problem(api.post(_url(pid, "imports", iid, "finish"), headers=h), 503, "unavailable")
    assert made and st.npcs(pid) == []                                     # the first one taken back
    monkeypatch.setattr(type(st), "create", real)
    again = api.post(_url(pid, "imports", iid, "finish"), headers=h)         # the same upload, finished now
    assert again.status_code == 200 and len(again.json()["added"]) == 2, again.text
    assert gull
