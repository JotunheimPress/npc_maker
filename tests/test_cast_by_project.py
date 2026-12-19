"""The Cast, the Studio and import work by project (N1_PLAN.md S-5), on the in-memory store.

    .venv/bin/python -m pytest -q tests/test_cast_by_project.py
"""
from __future__ import annotations

import asyncio
import base64
import io
import json

import pytest
from fastapi import HTTPException
from PIL import Image

import main
from appcode.bff.library import Library
from appcode.bff.shell import Shell
from appcode.bff.studio import Studio
from models.schema import CharacterCard
from services.cast_store import Unavailable


def run(coro):
    return asyncio.run(coro)


def _upload(name: str, data: bytes):
    class Upload:
        filename = name

        async def read(self):
            return data
    return Upload()


def _other_account(jp):
    from tests.fake_auth import signed_in
    return signed_in(jp, "someone-else")


def _bff(cls, cur):
    return cls(_user=cur.claims)


# --- projects ------------------------------------------------------------------------------
def test_the_first_project_is_made_on_first_use_and_remembered(cur):
    s = run(_bff(Shell, cur).shell())
    assert s["ok"] and s["project"]["name"] == "My cast" and s["characters"] == []
    made = run(_bff(Shell, cur).create_project("Haldon"))
    assert made["ok"]
    again = run(_bff(Shell, cur).shell())
    assert again["project"]["id"] == made["data"]["id"]                     # the one used last
    assert [p["name"] for p in again["projects"]] == ["Haldon", "My cast"]
    back = run(_bff(Shell, cur).shell(s["project"]["id"]))                   # asking for one switches to it
    assert back["project"]["name"] == "My cast"


def test_deleting_a_project_names_and_deletes_its_npcs(cur, project):
    pid = project["id"]
    for name in ("A", "B"):
        run(main.create_card(pid, CharacterCard(name=name), cur=cur))
    projects = {p["id"]: p for p in run(main.list_projects(cur=cur))}
    assert projects[pid]["npcs"] == 2
    assert run(_bff(Shell, cur).delete_project(pid))["data"]["deleted"] == 2
    assert run(_bff(Shell, cur).shell())["project"]["id"] != pid            # a fresh "My cast"


# --- R-1: create, edit, duplicate, delete ---------------------------------------------------
def test_create_edit_duplicate_delete(cur, project):
    pid, st = project["id"], _bff(Studio, cur)
    r = run(st.save(pid, "", {"name": "Mara Vell", "tags": ["harbour"], "description": "Keeps the lamps."}))
    assert r["ok"] and r["revision"] == 1
    loaded = run(st.load(pid, r["id"]))["card"]
    assert loaded["name"] == "Mara Vell" and loaded["revision"] == 1
    e = run(st.save(pid, r["id"], {"description": "Keeps the lamps, and a secret."}, revision=1))
    assert e["ok"] and e["revision"] == 2
    d = run(st.duplicate(pid, r["id"]))
    shell = run(_bff(Shell, cur).shell(pid))
    assert sorted(c["name"] for c in shell["characters"]) == ["Mara Vell", "Mara Vell (copy)"]
    assert shell["characters"][0]["tagline"] == "Keeps the lamps, and a secret"
    prof = run(_bff(Library, cur).profile(pid, d["id"]))
    assert prof["ok"] and prof["card"]["description"] == "Keeps the lamps, and a secret."
    assert run(_bff(Library, cur).delete_card(pid, d["id"]))["ok"]
    assert not run(_bff(Library, cur).profile(pid, d["id"]))["ok"]


def test_a_stale_save_is_refused_and_says_so(cur, project):
    pid, st = project["id"], _bff(Studio, cur)
    r = run(st.save(pid, "", {"name": "Mara"}))
    assert run(st.save(pid, r["id"], {"description": "tab one"}, revision=1))["ok"]
    late = run(st.save(pid, r["id"], {"description": "tab two"}, revision=1))
    assert not late["ok"] and late["stale"] and "changed somewhere else" in late["error"]
    assert run(st.load(pid, r["id"]))["card"]["description"] == "tab one"


def test_a_portrait_saved_with_the_card_is_kept_beside_it(cur, project):
    pid, st = project["id"], _bff(Studio, cur)
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 10, 10)).save(buf, "PNG")
    url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    r = run(st.save(pid, "", {"name": "Painted"}, portrait=url))
    assert r["has_portrait"] and r["revision"] == 1
    _, picture = run(main.card_portrait(pid, r["id"], cur))
    assert picture[1] == "image/png" and picture[0][:8] == b"\x89PNG\r\n\x1a\n"
    gone = run(st.save(pid, r["id"], {"name": "Painted"}, remove_portrait=True, revision=1))
    assert gone["ok"] and not gone["has_portrait"]


# --- another account ---------------------------------------------------------------------------
def test_another_accounts_project_is_not_found(cur, project, jp_auth):
    pid = project["id"]
    mine = run(main.create_card(pid, CharacterCard(name="Mine"), cur=cur))
    them = _other_account(jp_auth)
    for call in (lambda: main.list_cards(pid, cur=them), lambda: main.get_card(pid, mine["id"], cur=them),
                 lambda: main.delete_card(pid, mine["id"], cur=them),
                 lambda: main.create_card(pid, CharacterCard(name="Theirs"), cur=them),
                 lambda: main.export_card(pid, mine["id"], cur=them),
                 lambda: main.card_portrait(pid, mine["id"], them),
                 lambda: main.rename_project(pid, {"name": "x"}, cur=them),
                 lambda: main.delete_project(pid, cur=them)):
        with pytest.raises(HTTPException) as e:
            run(call())
        assert e.value.status_code == 404
    assert not run(_bff(Studio, them).load(pid, mine["id"]))["ok"]
    assert run(_bff(Shell, them).shell(pid))["project"]["id"] != pid        # their own, not mine
    assert [c["name"] for c in run(main.list_cards(pid, cur=cur))] == ["Mine"]


# --- R-3: a card in, a card out, nothing lost ---------------------------------------------------
V2 = {"spec": "chara_card_v2", "spec_version": "2.0", "data": {
    "name": "Hermione", "description": "Bright.", "personality": "Bossy", "scenario": "Library",
    "first_mes": "Hello, {{user}}.", "mes_example": "<START>\n{{char}}: Books!", "creator_notes": "Tag line",
    "system_prompt": "Be her.", "post_history_instructions": "Stay in voice.", "alternate_greetings": ["Hi."],
    "tags": ["school"], "creator": "someone", "character_version": "1.2",
    "extensions": {"other_app": {"keep": [1, 2, {"deep": "yes"}]}, "talkativeness": "0.5",
                   "whimsy": {"goals": ["Pass exams"]},
                   "pantheon": {"people": [{"name": "Ron", "relation": "friend", "about": ""}],
                                "starters": ["Read with me"], "writing": {"reply_length": "short",
                                                                          "start_style": "chat"}}},
    "character_book": {"name": "Hermione", "entries": [
        {"keys": ["Crookshanks"], "content": "Her cat.", "enabled": True, "insertion_order": 0,
         "extensions": {"mine": 1}}]}}}
V3_EXTRA = {"assets": [{"type": "icon", "uri": "ccdefault:", "name": "main", "ext": "png"}],
            "source": ["https://example.invalid/card"], "creation_date": 1700000000,
            "creator_notes_multilingual": {"fr": "Note"}}


def _exported_spec(cur, pid, card_id, version):
    resp = run(main.export_card(pid, card_id, version, cur=cur))
    png = Image.open(io.BytesIO(resp.body))
    key = "ccv3" if version == 3 else "chara"
    return json.loads(base64.b64decode(png.text[key]))


def _same(a: dict, b: dict, path=""):
    """Every key of `a` is in `b` with the same value (b may add empty V2 fields)."""
    for k, v in a.items():
        assert k in b, f"{path}{k} lost"
        if isinstance(v, dict):
            _same(v, b[k], f"{path}{k}.")
        elif k == "entries":
            for i, e in enumerate(v):
                _same(e, b[k][i], f"{path}{k}[{i}].")
        else:
            assert b[k] == v, f"{path}{k}: {b[k]!r} != {v!r}"


@pytest.mark.parametrize("version", [2, 3])
def test_a_card_imported_then_exported_keeps_every_field_and_extension(cur, project, version):
    pid = project["id"]
    src = json.loads(json.dumps(V2))
    if version == 3:
        src = {"spec": "chara_card_v3", "spec_version": "3.0",
               "data": {**src["data"], "nickname": "Mione", "group_only_greetings": ["All of you!"], **V3_EXTRA}}
    made = run(main.import_card(pid, _upload("h.json", json.dumps(src).encode()), cur=cur))
    out = _exported_spec(cur, pid, made["id"], version)
    assert out["spec"] == src["spec"]
    want = json.loads(json.dumps(src["data"]))
    _same(want, out["data"])
    # and a PNG export imports again as the same card
    png = run(main.export_card(pid, made["id"], version, cur=cur)).body
    again = run(main.import_card(pid, _upload("h.png", png), cur=cur))
    _same(want, _exported_spec(cur, pid, again["id"], version)["data"])


# --- the database down (R-26) -------------------------------------------------------------------
def test_the_database_down_is_said_and_nothing_breaks(cur, project, monkeypatch):
    st = main._store()

    def down(*a, **k):
        raise Unavailable("the cast database can't be reached")
    monkeypatch.setattr(st, "npcs", down)
    monkeypatch.setattr(st, "npc_counts", down)
    s = run(_bff(Shell, cur).shell())
    assert s["ok"] and s["unavailable"] and s["project"] is None and "can't be reached" in s["error"]
    monkeypatch.setattr(st, "npc", down)
    r = run(_bff(Studio, cur).load(project["id"], "x"))
    assert not r["ok"] and r["unavailable"]
