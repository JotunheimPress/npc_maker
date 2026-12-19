"""What the N1 branch's review found (2026-12-02), each fixed and kept fixed, on the in-memory store.

    .venv/bin/python -m pytest -q tests/test_review_fixes.py
"""
from __future__ import annotations

import asyncio
import io
import json

import pytest
from fastapi import HTTPException
from PIL import Image

import main
from appcode.bff.shell import Shell
from models.schema import CharacterBook, CharacterCard, LorebookEntry
from services import card_io, portraits
from services.cast_pg import SchemaTooNew


def run(coro):
    return asyncio.run(coro)


def test_a_card_whose_picture_fails_is_not_half_saved(cur, project, monkeypatch):
    st = main._store()

    def broken(*a, **k):
        raise ValueError("the portrait write failed")
    monkeypatch.setattr(st, "set_portrait", broken)          # nothing may need a second write
    png = io.BytesIO()
    Image.new("RGB", (4, 4), (1, 2, 3)).save(png, "PNG")
    import base64
    made = run(main.create_card(project["id"], CharacterCard(name="Whole",
                                image=base64.b64encode(png.getvalue()).decode()), cur=cur))
    assert made["has_portrait"] and len(st.npcs(project["id"])) == 1


def test_a_store_that_cant_open_is_the_cant_be_reached_page(cur, monkeypatch):
    monkeypatch.setattr(main, "STORE", None)
    from services import cast_pg

    def too_new(*a, **k):
        raise SchemaTooNew("the cast database is at abc123, which this version doesn't know: update npc_maker")
    monkeypatch.setattr(cast_pg, "connect", too_new)
    s = run(Shell(_user=cur.claims).shell())
    assert s["ok"] and s["unavailable"] and "update npc_maker" in s["error"] and s["project"] is None


def test_a_blank_secret_id_takes_nothing_else_with_it():
    card = CharacterCard(
        name="Wren", extensions={"whimsy": {"secret_ids": ["", " "]},
                                 "pantheon": {"people": [{"name": "Tom", "relation": "", "about": ""}]}},
        character_book=CharacterBook(entries=[LorebookEntry(keys=["map"], content="Public map", comment="")]))
    assert card_io.secret_ids(card) == set()
    out = card_io.without_secrets(card)
    assert [e.content for e in out.character_book.entries] == ["Public map"]
    assert out.extensions["pantheon"]["people"] == [{"name": "Tom", "relation": "", "about": ""}]


@pytest.mark.parametrize("fmt, kind", [("JPEG", "image/jpeg"), ("WEBP", "image/webp"), ("PNG", "image/png")])
def test_a_photo_taken_sideways_is_stored_upright(fmt, kind):
    im = Image.new("RGB", (40, 20), (200, 0, 0))
    im.paste((0, 0, 200), (0, 0, 10, 20))                    # blue on the left
    exif = Image.Exif()
    exif[0x0112] = 6                                         # "rotate 90° clockwise to show"
    buf = io.BytesIO()
    im.save(buf, fmt, exif=exif.tobytes())
    clean, got = portraits.portrait(buf.getvalue())
    assert got == kind
    with Image.open(io.BytesIO(clean)) as up:
        assert up.size == (20, 40) and up.getexif().get(0x0112) in (None, 1)
        r, g, b = up.convert("RGB").getpixel((10, 2))[:3]    # blue is now at the top
        assert b > 150 and r < 80


def test_an_export_named_outside_latin_1_downloads(cur, project):
    made = run(main.create_card(project["id"], CharacterCard(name="龍王 Šárka’s twin"), cur=cur))
    resp = run(main.export_card(project["id"], made["id"], 2, cur=cur))
    cd = resp.headers["content-disposition"]
    assert cd.isascii() and "filename*=UTF-8''" in cd and "%E9%BE%8D" in cd

