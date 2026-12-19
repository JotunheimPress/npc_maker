"""Portrait style files: export and import (one style, or a bundle). Nothing is overwritten; all or none.

    .venv/bin/python -m pytest -q tests/test_style_files.py
"""
from __future__ import annotations

import json

import pytest

import main
from services import portrait_templates as pt
from tests.fake_auth import signed_in
from tests.test_api_v1 import run, town  # noqa: F401 - fixtures


def _style(name, **more):
    return {**pt.built_in(), "name": name, **more}


def test_one_style_or_a_bundle_is_read_and_checked():
    one = pt.read_file(json.dumps(_style("Trumps", border={"description": "a gilt card", "name": True})))
    assert len(one) == 1 and one[0]["border"]["lettering"] == "roman"
    many = pt.read_file(json.dumps(pt.bundle([_style("A"), _style("B")])).encode())
    assert [d["name"] for d in many] == ["A", "B"]


@pytest.mark.parametrize("text, field", [
    ("", "file"), ("not json", "file"), ("[1, 2]", "file"),
    (json.dumps({"schema": "something.else"}), "schema"),
    (json.dumps({"schema": pt.BUNDLE_SCHEMA, "version": 2, "styles": []}), "version"),
    (json.dumps({"schema": pt.BUNDLE_SCHEMA, "version": 1, "styles": []}), "styles"),
    (json.dumps(pt.bundle([_style("A")]) | {"styles": [_style("A"), {**_style("B"), "model": {
        **pt.built_in()["model"], "cfg": 99}}]}), "styles[1].model.cfg"),
    (json.dumps({"schema": pt.BUNDLE_SCHEMA, "version": 1, "styles": [_style(str(i)) for i in range(21)]}), "styles"),
    ("x" * (pt.FILE_MAX + 1), "file"),
])
def test_a_bad_file_names_what_is_wrong(text, field):
    with pytest.raises(pt.TemplateError) as e:
        pt.read_file(text)
    assert e.value.field == field


def test_import_adds_new_styles_never_overwrites_and_renames_clashes(town):
    from appcode.bff.portraits import Portraits
    gm, pid = Portraits(_user=town["gale"].claims), town["pid"]
    first = run(gm.save(pid, None, _style("Trumps"), None))
    exported = json.dumps(pt.bundle([first["template"], _style("Trumps"), _style("Cards",
                                                                                   fallback="preset.not_here")]))
    got = run(gm.import_styles(pid, exported))
    assert got["ok"], got
    assert [m["name"] for m in got["imported"]] == ["Trumps (2)", "Trumps (3)", "Cards"]
    assert got["notes"] and "fallback" in got["notes"][0]
    own = main._store().templates(pid)
    assert len(own) == 4 and next(t for t in own if t.id == first["id"]).revision == 1      # untouched
    assert "fallback" not in next(t for t in own if t.doc["name"] == "Cards").doc


def test_import_is_all_or_none(town):
    from appcode.bff.portraits import Portraits
    gm, pid = Portraits(_user=town["gale"].claims), town["pid"]
    for i in range(pt.MAX_PER_PROJECT - 1):
        run(gm.save(pid, None, _style(f"S{i}"), None))
    got = run(gm.import_styles(pid, json.dumps(pt.bundle([_style("X"), _style("Y")]))))
    assert not got["ok"] and "room for 1" in got["error"] and "nothing was imported" in got["error"]
    bad = run(gm.import_styles(pid, json.dumps({"schema": pt.BUNDLE_SCHEMA, "version": 1,
                                                 "styles": [_style("X"), {**_style("Y"), "name": ""}]})))
    assert not bad["ok"] and bad["field"] == "styles[1].name"
    assert len(main._store().templates(pid)) == pt.MAX_PER_PROJECT - 1


def test_only_writers_import_and_only_admins_import_presets(town):
    from appcode.bff.portraits import Portraits
    pid, jp = town["pid"], town["jp"]
    viewer = signed_in(jp, "Vera", can_create=False)
    jp.store.set_member(town["gale"].user.id, pid, viewer.user.id, "viewer")
    text = json.dumps(_style("Abbey"))
    assert not run(Portraits(_user=viewer.claims).import_styles(pid, text))["ok"]
    assert not run(Portraits(_user=town["gale"].claims).import_presets(text))["ok"]
    ada = signed_in(jp, "Ada Admin", admin=True)
    got = run(Portraits(_user=ada.claims).import_presets(text))
    assert got["ok"] and got["imported"][0]["name"] == "Abbey"
    assert any(t.doc["name"] == "Abbey" for t in main._store().presets())
    assert not main._store().templates(pid)
