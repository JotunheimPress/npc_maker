"""Portraits (N1_PLAN.md S-6): PNG, JPEG or WebP, at most 8 MiB, kept without what isn't needed
to draw them, on the in-memory store.

    .venv/bin/python -m pytest -q tests/test_portraits.py
"""
from __future__ import annotations

import asyncio
import base64
import io
import json

import pytest
from fastapi import HTTPException
from PIL import Image, PngImagePlugin

import main
from appcode.bff.studio import Studio
from models.schema import CharacterCard
from services import portraits
from services.portraits import PortraitError

SECRET = b"GPS 51.5007 -0.1246 taken by someone"


def run(coro):
    return asyncio.run(coro)


def _png(colour=(200, 30, 30), size=(16, 16), text: bytes | None = None) -> bytes:
    buf, info = io.BytesIO(), PngImagePlugin.PngInfo()
    if text:
        info.add_text("Comment", text.decode())
    Image.new("RGB", size, colour).save(buf, "PNG", pnginfo=info)
    return buf.getvalue() + (b"trailing " + SECRET if text else b"")


def _jpeg(text: bytes | None = None) -> bytes:
    buf = io.BytesIO()
    im = Image.new("RGB", (16, 16), (10, 120, 10))
    if text:
        exif = Image.Exif()
        exif[0x010E] = text.decode()                     # ImageDescription
        im.save(buf, "JPEG", exif=exif.tobytes(), comment=text)
    else:
        im.save(buf, "JPEG")
    return buf.getvalue()


def _webp(text: bytes | None = None) -> bytes:
    buf = io.BytesIO()
    im = Image.new("RGBA", (16, 16), (10, 10, 200, 128))
    if text:
        exif = Image.Exif()
        exif[0x010E] = text.decode()
        im.save(buf, "WEBP", exif=exif.tobytes(), xmp=b"<x:xmpmeta>" + text + b"</x:xmpmeta>")
    else:
        im.save(buf, "WEBP")
    return buf.getvalue()


def _url(raw: bytes, kind="image/png") -> str:
    return f"data:{kind};base64," + base64.b64encode(raw).decode()


# --- the check itself -------------------------------------------------------------------------
@pytest.mark.parametrize("make, kind", [(_png, "image/png"), (_jpeg, "image/jpeg"), (_webp, "image/webp")])
def test_each_kind_is_kept_as_itself_without_its_metadata(make, kind):
    raw = make(text=SECRET)
    assert SECRET in raw
    clean, got = portraits.portrait(raw)
    assert got == kind and SECRET not in clean and b"someone" not in clean
    with Image.open(io.BytesIO(clean)) as im:              # still the same picture
        im.load()
        assert im.size == (16, 16)
    assert portraits.portrait(clean) == (clean, kind)      # cleaning twice changes nothing


def test_a_picture_without_metadata_is_untouched():
    for raw in (_png(), _jpeg(), _webp()):
        assert portraits.portrait(raw)[0] == raw


@pytest.mark.parametrize("raw, why", [
    (b"GIF89a" + b"\0" * 40, "isn't a PNG, JPEG or WebP"),
    (b"just some text", "isn't a PNG, JPEG or WebP"),
    (_png()[:40], "damaged"),
    (_png()[:-20] + b"\0" * 20, "damaged"),
])
def test_a_non_image_or_a_broken_one_is_refused(raw, why):
    with pytest.raises(PortraitError, match=why):
        portraits.portrait(raw)


def test_more_than_8_mib_is_refused():
    big = _png() + b"\0" * (9 * 1024 * 1024)
    with pytest.raises(PortraitError, match="9.0 MiB; a portrait can be at most 8 MiB"):
        portraits.portrait(big)


# --- in the Studio ------------------------------------------------------------------------------
def test_upload_replace_and_remove(cur, project):
    pid, st = project["id"], Studio(_user=cur.claims)
    r = run(st.save(pid, "", {"name": "Painted"}, portrait=_url(_png(text=SECRET))))
    assert r["ok"] and r["has_portrait"]
    stored, kind = run(main.card_portrait(pid, r["id"], cur))[1]
    assert kind == "image/png" and SECRET not in stored
    r2 = run(st.save(pid, r["id"], {"name": "Painted"}, portrait=_url(_jpeg(), "image/jpeg"), revision=r["revision"]))
    assert r2["ok"] and run(main.card_portrait(pid, r["id"], cur))[1] == (_jpeg(), "image/jpeg")
    r3 = run(st.save(pid, r["id"], {"name": "Painted"}, remove_portrait=True, revision=r2["revision"]))
    assert r3["ok"] and not r3["has_portrait"] and run(main.card_portrait(pid, r["id"], cur))[1] is None


@pytest.mark.parametrize("raw, why", [(b"%PDF-1.7 not a picture", "isn't a PNG, JPEG or WebP"),
                                      (_png() + b"\0" * (9 * 1024 * 1024), "at most 8 MiB")])
def test_the_studio_refuses_with_a_message_and_saves_nothing(cur, project, raw, why):
    pid, st = project["id"], Studio(_user=cur.claims)
    r = run(st.save(pid, "", {"name": "Nope"}, portrait=_url(raw)))
    assert not r["ok"] and r["field"] == "portrait" and why in r["error"]
    assert main._store().npcs(pid) == []
    made = run(st.save(pid, "", {"name": "Kept"}, portrait=_url(_png())))
    r = run(st.save(pid, made["id"], {"description": "edited"}, portrait=_url(raw), revision=1))
    assert not r["ok"] and why in r["error"]
    n = main._store().npc(pid, made["id"])
    assert n.revision == 1 and n.doc.get("description", "") == ""                        # the card wasn't saved
    assert run(main.card_portrait(pid, made["id"], cur))[1] == (_png(), "image/png")      # nor the picture


# --- import and export --------------------------------------------------------------------------
def _upload(name: str, data: bytes):
    class Upload:
        filename = name

        async def read(self):
            return data
    return Upload()


def test_a_v3_export_embeds_the_portrait_and_reimports_it(cur, project):
    pid = project["id"]
    made = run(main.create_card(pid, CharacterCard(name="Iris", image=base64.b64encode(_webp()).decode()), cur=cur))
    png = run(main.export_card(pid, made["id"], 3, cur=cur)).body
    with Image.open(io.BytesIO(png)) as im:
        assert im.size == (16, 16) and "ccv3" in im.text and "chara" in im.text
    again = run(main.import_card(pid, _upload("iris.png", png), cur=cur))
    assert again["has_portrait"] and again["name"] == "Iris"
    stored, kind = run(main.card_portrait(pid, again["id"], cur))[1]
    with Image.open(io.BytesIO(stored)) as im:
        assert kind == "image/png" and im.size == (16, 16) and not im.text   # the card data isn't kept twice
    assert b"ccv3" not in stored and b"chara" not in stored


def test_a_card_imported_with_a_portrait_keeps_it(cur, project):
    pid = project["id"]
    spec = {"spec": "chara_card_v2", "spec_version": "2.0", "data": {"name": "Wren", "description": "A scout."}}
    info = PngImagePlugin.PngInfo()
    info.add_text("chara", base64.b64encode(json.dumps(spec).encode()).decode())
    buf = io.BytesIO()
    Image.new("RGB", (12, 20), (90, 60, 30)).save(buf, "PNG", pnginfo=info)
    made = run(main.import_card(pid, _upload("wren.png", buf.getvalue()), cur=cur))
    assert made["has_portrait"]
    with Image.open(io.BytesIO(run(main.card_portrait(pid, made["id"], cur))[1][0])) as im:
        assert im.size == (12, 20) and im.getpixel((0, 0)) == (90, 60, 30)


def test_a_card_whose_picture_is_not_one_is_refused_whole(cur, project):
    pid = project["id"]
    with pytest.raises(HTTPException) as e:
        run(main.create_card(pid, CharacterCard(name="Odd", image=base64.b64encode(b"not a picture").decode()), cur=cur))
    assert e.value.status_code == 400 and "isn't a PNG, JPEG or WebP" in e.value.detail
    assert main._store().npcs(pid) == []
