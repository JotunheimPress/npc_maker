"""Expression sprites are gone (2026-11-16): a card from Whimsy whose picture was a sprite keeps
it as its portrait when it comes into npc_maker, and the sprite fields are not stored.

    .venv/bin/python -m pytest -q tests/test_no_sprites.py

Runs against a throwaway library (PANTHEON_DATA_DIR is set before ``main`` is imported).
"""
from __future__ import annotations

import asyncio
import base64
import io
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("PANTHEON_DATA_DIR", tempfile.mkdtemp(prefix="pantheon-test-"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

import main  # noqa: E402
from models.schema import CharacterCard  # noqa: E402

def _png(colour) -> str:
    """A real 2x2 PNG, base64: a portrait must be a picture (N1_PLAN.md S-6)."""
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (2, 2), colour).save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


SPRITES = {"neutral": _png((1, 1, 1)), "joy": _png((2, 2, 2)), "sad": _png((3, 3, 3))}
UPLOAD = _png((4, 4, 4))
OLD_KEYS = ("expressions", "expr_from_upload", "expr_denoise", "expr_kontext",
            "expr_checkpoint", "portrait_source", "portrait_sprite")


def _old_card(**fields) -> dict:
    """A card as Whimsy wrote it before sprites were removed."""
    data = CharacterCard(name="Wanda").model_dump()
    data.update({"expressions": SPRITES, "expr_denoise": 0.4, "expr_kontext": True,
                 "expr_checkpoint": "flux", "portrait_source": "", "portrait_sprite": "neutral"})
    data.update(fields)
    return data


@pytest.mark.parametrize("fields, image", [
    ({"image": None}, SPRITES["neutral"]),                                   # automatic: the neutral sprite
    ({"image": None, "portrait_source": "sprite", "portrait_sprite": "joy"}, SPRITES["joy"]),
    ({"image": UPLOAD, "portrait_source": "sprite", "portrait_sprite": "sad"}, SPRITES["sad"]),
    ({"image": UPLOAD, "portrait_source": ""}, UPLOAD),                      # the upload was showing
    ({"image": UPLOAD, "portrait_source": "image"}, UPLOAD),
    ({"image": None, "expressions": {"joy": SPRITES["joy"]}}, SPRITES["joy"]),               # no neutral: any one
])
def test_the_picture_a_card_showed_becomes_its_portrait(cur, project, fields, image):
    card = CharacterCard(**_old_card(**fields))
    assert card.image == image
    saved = asyncio.run(main.create_card(project["id"], card, cur=cur))
    _, picture = asyncio.run(main.card_portrait(project["id"], saved["id"], cur))
    assert picture == (base64.b64decode(image), "image/png")


def test_the_sprite_fields_are_not_stored(cur, project):
    saved = asyncio.run(main.create_card(project["id"], CharacterCard(**_old_card(image=None)), cur=cur))
    doc = main._store().npc(project["id"], saved["id"]).doc
    assert "image" not in doc and not any(k in doc for k in OLD_KEYS)


def test_a_card_without_sprites_is_untouched():
    card = CharacterCard(name="Iris")
    assert card.image is None
    assert CharacterCard(**{**card.model_dump(), "expressions": {}}).image is None


def test_the_card_list_carries_no_sprites(cur, project):
    asyncio.run(main.create_card(project["id"], CharacterCard(**_old_card(image=None)), cur=cur))
    rows = asyncio.run(main.list_cards(project["id"], cur=cur))
    assert rows and not any(k in rows[0] for k in ("has_expressions", "expression_labels", "image", *OLD_KEYS))
