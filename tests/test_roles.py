"""Roles in a project (N2_PLAN.md S-4, D-4; REQUIREMENTS.md R-25): every page call and /pmedia route, as an
owner, editor, tester, viewer, someone with no role, and after the project is deleted. Writes are refused
where they should be, and no answer to a tester or viewer holds a secret's text or id.

    .venv/bin/python -m pytest -q tests/test_roles.py
"""
from __future__ import annotations

import asyncio
import io
import json

import pytest
from fastapi import HTTPException

import main
from appcode.bff.library import Library
from appcode.bff.shell import Shell
from appcode.bff.studio import Studio
from tests.fake_auth import signed_in
from tests.test_export_secrets import NARRATOR, SECRETS, UNDISCOVERED, _everything, _mara

ROLES = ("owner", "editor", "tester", "viewer")


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def town(jp_auth):
    """Gale owns a project holding Mara (with secrets); Ed, Tess and Vi have the other roles, Sam none."""
    gale = signed_in(jp_auth, "Gale")
    project = run(main.current_project(gale))
    mara, ids = _mara(gale, project)
    people = {"owner": gale}
    for role, name in (("editor", "Ed"), ("tester", "Tess"), ("viewer", "Vi")):
        people[role] = signed_in(jp_auth, name, can_create=False)
        jp_auth.store.set_member(gale.user.id, project["id"], people[role].user.id, role)
    people[None] = signed_in(jp_auth, "Sam", can_create=False)
    return {"project": project["id"], "mara": mara, "ids": ids, "people": people, "jp": jp_auth}


def _secret_free(answer, ids) -> None:
    text = answer if isinstance(answer, str) else json.dumps(answer, default=str)
    for s in (*SECRETS, NARRATOR, UNDISCOVERED, *ids):
        assert s not in text, f"a secret reached them: {s[:30]}"


def _status(coro) -> int:
    """200, or the HTTP status a handler refused with."""
    try:
        run(coro)
        return 200
    except HTTPException as exc:
        return exc.status_code


def _upload(data: bytes, name: str):
    class Upload:
        filename = name

        async def read(self):
            return data
    return Upload()


def test_reading_by_role(town):
    pid, mara, ids = town["project"], town["mara"], town["ids"]
    for role, who in town["people"].items():
        if role is None:
            for call in (lambda: main.list_cards(pid, cur=who), lambda: main.get_card(pid, mara, cur=who),
                         lambda: main.card_portrait(pid, mara, who), lambda: main.export_card(pid, mara, cur=who),
                         lambda: main.use_project(pid, who)):
                assert _status(call()) == 404, "no role: the project isn't there"
            prof = run(Library(_user=who.claims).profile(pid, mara))
            assert not prof["ok"]
            shell = run(Shell(_user=who.claims).shell(pid))
            assert shell["no_project"] and shell["projects"] == []
            continue
        cards = run(main.list_cards(pid, cur=who))
        one = run(main.get_card(pid, mara, cur=who))
        prof = run(Library(_user=who.claims).profile(pid, mara))
        shell = run(Shell(_user=who.claims).shell(pid))
        png = run(main.export_card(pid, mara, cur=who)).body
        assert [c["name"] for c in cards] == ["Mara Vell"] and prof["ok"] and shell["project"]["role"] == role
        if role in ("owner", "editor"):
            assert SECRETS[0] in json.dumps(one) and prof["can_read_secrets"] and prof["card"]["secrets"] == 4
            assert SECRETS[0] in _everything(run(main.export_card(pid, mara, 2, True, cur=who)).body)
        else:
            for answer in (cards, one, prof, shell):
                _secret_free(answer, ids)
            _secret_free(_everything(png), ids)
            assert prof["card"]["secrets"] == 0 and not prof["can_write"]
            assert _status(main.export_card(pid, mara, 2, True, cur=who)) == 403


def test_writing_by_role(town):
    pid, mara = town["project"], town["mara"]
    card_png = run(main.export_card(pid, mara, cur=town["people"]["owner"])).body
    for role in ("viewer", "tester", None):
        who = town["people"][role]
        want = 404 if role is None else 403
        for call in (lambda: main.create_card(pid, main.CharacterCard(name="X"), cur=who),
                     lambda: main.update_card(pid, mara, main.CharacterCard(name="X"), 1, cur=who),
                     lambda: main.duplicate_card(pid, mara, cur=who),
                     lambda: main.delete_card(pid, mara, cur=who),
                     lambda: main.archive_card(pid, mara, cur=who),
                     lambda: main.restore_card(pid, mara, cur=who),
                     lambda: main.import_card(pid, _upload(card_png, "m.png"), cur=who),
                     lambda: main.rename_project(pid, {"name": "Theirs"}, cur=who),
                     lambda: main.delete_project(pid, cur=who)):
            assert _status(call()) == want, role
        for answer in (run(Studio(_user=who.claims).load(pid, mara)), run(Studio(_user=who.claims).load(pid)),
                       run(Studio(_user=who.claims).save(pid, "", {"name": "X"})),
                       run(Studio(_user=who.claims).duplicate(pid, mara)),
                       run(Library(_user=who.claims).delete_card(pid, mara)),
                       run(Library(_user=who.claims).restore(pid, mara)),
                       run(Shell(_user=who.claims).rename_project(pid, "Theirs")),
                       run(Shell(_user=who.claims).delete_project(pid))):
            assert not answer["ok"], (role, answer)
    assert [c["name"] for c in run(main.list_cards(pid, cur=town["people"]["owner"]))] == ["Mara Vell"]

    ed = town["people"]["editor"]
    made = run(main.create_card(pid, main.CharacterCard(name="Ed's"), cur=ed))
    assert run(Studio(_user=ed.claims).load(pid, made["id"]))["ok"]
    assert run(main.archive_card(pid, made["id"], cur=ed))["archived_at"]
    assert [c["name"] for c in run(Library(_user=ed.claims).archived(pid))["characters"]] == ["Ed's"]
    assert run(Shell(_user=ed.claims).shell(pid))["project"]["archived"] == 1
    assert _status(main.update_card(pid, made["id"], main.CharacterCard(name="Changed"), made["revision"], cur=ed)) == 409
    assert run(Library(_user=ed.claims).restore(pid, made["id"]))["ok"]
    assert _status(main.rename_project(pid, {"name": "Mine"}, cur=ed)) == 403      # an editor doesn't manage
    assert _status(main.delete_project(pid, cur=ed)) == 403


def test_the_owner_renames_and_deletes_at_jp_auth(town):
    pid, jp = town["project"], town["jp"]
    gale, ed = town["people"]["owner"], town["people"]["editor"]
    assert run(main.list_cards(pid, cur=ed))                       # Ed's token for the project is cached now
    assert run(Shell(_user=gale.claims).rename_project(pid, "The City"))["ok"]
    assert jp.store.projects[pid].name == "The City"
    assert [p["name"] for p in run(main.list_projects(cur=ed))] == ["The City"]
    r = run(Shell(_user=gale.claims).delete_project(pid))
    assert r["ok"] and r["data"]["deleted"] == 1 and pid not in jp.store.projects
    assert main._store().project(pid).deleted_at
    # Ed's token for it is still valid for minutes (bifrost plan D-4): the tombstone refuses it.
    for call in (lambda: main.list_cards(pid, cur=ed), lambda: main.create_card(pid, main.CharacterCard(name="Z"), cur=ed),
                 lambda: main.get_card(pid, town["mara"], cur=ed)):
        assert _status(call()) == 404
    assert run(main.list_projects(cur=ed)) == []


def test_someone_with_no_project_and_no_right_to_make_one(jp_auth):
    vi = signed_in(jp_auth, "Vi", can_create=False)
    assert run(main.current_project(vi)) is None
    s = run(Shell(_user=vi.claims).shell())
    assert s["ok"] and s["no_project"] and s["project"] is None and s["me"]["can_create_projects"] is False
    r = run(Shell(_user=vi.claims).create_project("Mine"))
    assert not r["ok"] and "create projects" in r["error"]


def test_media_routes_follow_the_roles(town):
    from fastapi.testclient import TestClient

    import service
    pid, mara = town["project"], town["mara"]
    owner = town["people"]["owner"]
    run(main.save_card(pid, mara, main.CharacterCard(**{k: v for k, v in run(main.get_card(pid, mara, cur=owner)).items()
                                                        if k not in ("revision", "has_portrait", "archived_at")}),
                       run(main.get_card(pid, mara, cur=owner))["revision"], _png(), cur=owner))
    # One client for all: leaving it runs the app's shutdown, which closes the jp-auth client.
    with TestClient(service.app, base_url="http://127.0.0.1:7865", follow_redirects=False) as c:
        for role, who in town["people"].items():
            c.cookies.clear()
            _sign_in(c, who.user.username)
            portrait = c.get(f"/pmedia/p/{pid}/card/{mara}.png")
            export = c.get(f"/pmedia/p/{pid}/card/{mara}/export.png?version=2")
            secret_export = c.get(f"/pmedia/p/{pid}/card/{mara}/export.png?version=2&secrets=1")
            csrf = next((v for k, v in c.cookies.items() if k.endswith("csrf")), "")
            imported = c.post(f"/pmedia/p/{pid}/import", files={"file": ("m.png", export.content, "image/png")},
                              headers={"X-CSRF-Token": csrf})
            if role is None:
                assert (portrait.status_code, export.status_code) == (404, 404)
                assert imported.status_code == 404
            elif role in ("tester", "viewer"):
                assert portrait.status_code == 200 and export.status_code == 200
                _secret_free(_everything(export.content), town["ids"])
                assert secret_export.status_code == 403 and imported.status_code == 403
            else:
                assert secret_export.status_code == 200 and SECRETS[0] in _everything(secret_export.content)
                assert imported.status_code == 200


def test_cast_file_page_routes_follow_the_roles(town):
    """N3 S-6 on the page: export (by ids, by skip, with secrets) and the parted import, for every role."""
    import zipfile

    from fastapi.testclient import TestClient

    import service
    pid, mara = town["project"], town["mara"]
    gull = main._store().create(pid, {"name": "Gull"}).id

    def cards(content):
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            return sorted(n for n in zf.namelist() if n.endswith(".png"))
    with TestClient(service.app, base_url="http://127.0.0.1:7865", follow_redirects=False) as c:
        for role, who in town["people"].items():
            c.cookies.clear()
            _sign_in(c, who.user.username)
            whole = c.get(f"/pmedia/p/{pid}/cast.zip")
            only = c.get(f"/pmedia/p/{pid}/cast.zip?ids={gull}")
            but = c.get(f"/pmedia/p/{pid}/cast.zip?skip={gull}")
            secret = c.get(f"/pmedia/p/{pid}/cast.zip?secrets=1")
            csrf = next((v for k, v in c.cookies.items() if k.endswith("csrf")), "")
            h = {"X-CSRF-Token": csrf}
            started = c.post(f"/pmedia/p/{pid}/imports/start", headers=h)
            no_csrf = c.post(f"/pmedia/p/{pid}/imports/start")
            if role is None:
                assert {whole.status_code, started.status_code} == {404}
                continue
            # (an owner's import before adds "Gull (2)": the cast grows as the roles go by)
            assert whole.status_code == 200 and len(cards(whole.content)) == len(main._store().npcs(pid))
            assert cards(only.content) == ["cards/1-gull.png"]
            assert len(cards(but.content)) == len(cards(whole.content)) - 1
            assert not any(n.endswith("-gull.png") for n in cards(but.content))
            assert no_csrf.status_code == 403
            if role in ("tester", "viewer"):
                assert secret.status_code == 403 and started.status_code == 403
                with zipfile.ZipFile(io.BytesIO(whole.content)) as zf:
                    _secret_free(json.dumps([_everything(zf.read(n)) for n in cards(whole.content)]), town["ids"])
                continue
            assert secret.status_code == 200 and SECRETS[0] in json.dumps(
                [_everything(zipfile.ZipFile(io.BytesIO(secret.content)).read(n)) for n in cards(secret.content)])
            up, part = started.json()["upload"], started.json()["part_max"]
            data = only.content
            assert c.post(f"/pmedia/p/{pid}/imports/{up}/part?offset=5", headers=h, content=data).status_code == 409
            for off in range(0, len(data), min(part, 1000)):
                r = c.post(f"/pmedia/p/{pid}/imports/{up}/part?offset={off}", headers=h, content=data[off:off + 1000])
                assert r.status_code == 200, r.text
            done = c.post(f"/pmedia/p/{pid}/imports/{up}/finish", headers=h).json()
            assert done["ok"] and done["added"][0]["name"].startswith("Gull (") and done["renamed"]


def _png() -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (4, 4), (200, 10, 10)).save(out, "PNG")
    return out.getvalue()


def _sign_in(client, name):
    """`name` signed in through the real form, as a browser does."""
    import re

    from tests.fake_auth import PASSWORD
    page = client.get("/pantheon/login")
    token = re.search(r'name="login_csrf_token" value="([^"]+)"', page.text).group(1)
    r = client.post("/pantheon/auth/user", data={"email": name, "password": PASSWORD, "login_csrf_token": token})
    assert r.status_code == 303 and "e=" not in r.headers["location"], r.headers.get("location")
