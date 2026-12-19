"""An export without secrets (N1_PLAN.md S-7), on the in-memory store.

    .venv/bin/python -m pytest -q tests/test_export_secrets.py
"""
from __future__ import annotations

import asyncio
import base64
import io
import json

from PIL import Image

import main
from appcode.bff.library import Library
from models.schema import CharacterBook, CharacterCard, LorebookEntry

SECRETS = ["She sank the Gull for the insurance money", "Her brother is alive in Tarn"]
NARRATOR = "The lighthouse key is under the third step"
UNDISCOVERED = "The harbour master is her father"
PUBLIC = "Everyone knows she keeps the lamps"


def run(coro):
    return asyncio.run(coro)


def _mara(cur, project) -> tuple[str, list[str]]:
    secrets = [LorebookEntry(keys=["gull"], content=t, visibility="narrator", name=f"Mara's secret: {t[:20]}")
               for t in SECRETS]
    narrator = LorebookEntry(keys=["key"], content=NARRATOR, visibility="narrator")
    hidden = LorebookEntry(keys=["father"], content=UNDISCOVERED, visibility="undiscovered")
    public = LorebookEntry(keys=["lamps"], content=PUBLIC, access=[secrets[0].id])
    card = CharacterCard(
        name="Mara Vell", description="Keeps the lamps.",
        character_book=CharacterBook(entries=[*secrets, narrator, hidden, public]),
        extensions={"whimsy": {"secret_ids": [e.id for e in secrets], "goals": ["Keep the lights burning"],
                               "knowledge": [{"fact_id": narrator.id, "character_id": "x"}]}})
    made = run(main.create_card(project["id"], card, cur=cur))
    return made["id"], [e.id for e in (*secrets, narrator, hidden)]


def _everything(png: bytes) -> str:
    """The PNG's bytes and every text chunk decoded: where a secret could hide."""
    with Image.open(io.BytesIO(png)) as im:
        texts = dict(im.text)
    out = [png.decode("latin-1")]
    for v in texts.values():
        out.append(v)
        try:
            out.append(base64.b64decode(v).decode("utf-8"))
        except ValueError:
            pass
    return "\n".join(out)


def _export(cur, project, card_id, version, secrets):
    return run(main.export_card(project["id"], card_id, version, secrets, cur=cur)).body


def test_without_secrets_nothing_hidden_is_in_the_file(cur, project):
    card_id, hidden_ids = _mara(cur, project)
    for version in (2, 3):
        png = _export(cur, project, card_id, version, False)
        everything = _everything(png)
        for text in (*SECRETS, NARRATOR, UNDISCOVERED, "Mara's secret", *hidden_ids):
            assert text not in everything, (version, text)
        assert PUBLIC in everything and "Keep the lights burning" in everything
        with Image.open(io.BytesIO(png)) as im:
            spec = json.loads(base64.b64decode(im.text["ccv3" if version == 3 else "chara"]))
        entries = spec["data"]["character_book"]["entries"]
        assert [e["content"] for e in entries] == [PUBLIC]
        assert entries[0]["extensions"]["whimsy"].get("access", []) == []    # empty, so not written
        assert spec["data"]["extensions"]["whimsy"]["secret_ids"] == []


def test_with_secrets_all_of_it_is_there(cur, project):
    card_id, hidden_ids = _mara(cur, project)
    everything = _everything(_export(cur, project, card_id, 3, True))
    for text in (*SECRETS, NARRATOR, UNDISCOVERED, PUBLIC, *hidden_ids):
        assert text in everything, text


def test_leaving_secrets_out_is_the_default(cur, project):
    card_id, _ = _mara(cur, project)
    png = run(main.export_card(project["id"], card_id, cur=cur)).body
    assert SECRETS[0] not in _everything(png)


def test_the_profile_says_how_many_secrets_an_export_leaves_out(cur, project):
    card_id, _ = _mara(cur, project)
    prof = run(Library(_user=cur.claims).profile(project["id"], card_id))
    assert prof["card"]["secrets"] == 4                     # two secrets, one narrator-only, one undiscovered
    plain = run(main.create_card(project["id"], CharacterCard(name="Plain"), cur=cur))
    assert run(Library(_user=cur.claims).profile(project["id"], plain["id"]))["card"]["secrets"] == 0
