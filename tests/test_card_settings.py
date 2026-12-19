"""A card's own settings live in extensions.whimsy, as Whimsy and narrative_engine keep them (PORTRAIT_API_PLAN.md
S-8, D-7). A card stored with them under the older key (`pantheon`) still reads, and the next save moves them.

    .venv/bin/python -m pytest -q tests/test_card_settings.py
"""
from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

import pytest

import main
from models.schema import CharacterCard
from services import card_text
from services import portrait_templates as pt
from services.portrait_prompt import compile as compile_prompt
from tests.test_api_v1 import town  # noqa: F401 - fixture

PEOPLE = [{"name": "Tom", "relation": "brother", "about": "a ferryman"}]
LOOK = {"hair": "salt-grey braid", "clothing": "an oilskin coat"}


def _run(coro):
    return asyncio.run(coro)


def test_an_older_card_still_reads():
    card = CharacterCard(name="Mara", extensions={"pantheon": {"people": PEOPLE, "look": LOOK}})
    assert card_text.card_people(card) == PEOPLE and card_text.look_of(card) == LOOK
    assert "Salt-grey braid" in compile_prompt(card, pt.built_in()).positive


def test_whimsy_wins_over_the_older_key():
    card = CharacterCard(name="Mara", extensions={"pantheon": {"look": LOOK},
                                                  "whimsy": {"look": {"hair": "black curls"}}})
    assert card_text.look_of(card) == {"hair": "black curls"}


def test_writing_moves_the_keys_and_drops_an_emptied_block():
    ext = {"pantheon": {"people": PEOPLE, "look": LOOK, "other": 1}, "whimsy": {"goals": ["Keep the light"]}}
    out = card_text.with_settings(ext, people=PEOPLE, look=None)
    assert out["whimsy"] == {"goals": ["Keep the light"], "people": PEOPLE}
    assert out["pantheon"] == {"other": 1}                        # what isn't a setting written here stays
    out = card_text.with_settings({"pantheon": {"look": LOOK}}, look=LOOK)
    assert out == {"whimsy": {"look": LOOK}}
    assert ext["pantheon"]["look"] == LOOK                        # the input is not changed


def test_a_studio_save_writes_whimsy_and_leaves_nothing_under_pantheon(town):
    from appcode.bff.studio import Studio
    pid, mara = town["pid"], town["mara"]
    n = main._store().npc(pid, mara)
    card = main.card_of(n)
    card.extensions = {**card.extensions, "pantheon": {"people": PEOPLE, "look": LOOK}}   # stored before D-7
    n = main._store().update(pid, mara, card.model_dump(exclude={"image"}), n.revision)
    assert card_text.look_of(main.card_of(n)) == LOOK
    r = _run(Studio(_user=town["gale"].claims).save(pid, mara, {"name": "Mara Vell"}, people=PEOPLE,
                                                    look={"hair": "black curls"}, revision=n.revision))
    assert r.get("ok"), r
    saved = main.card_of(main._store().npc(pid, mara))
    assert saved.extensions["whimsy"]["people"] == PEOPLE and saved.extensions["whimsy"]["look"] == {"hair": "black curls"}
    assert "people" not in (saved.extensions.get("pantheon") or {}) and "look" not in (saved.extensions.get("pantheon") or {})


NE = Path(__file__).resolve().parents[2] / "narrative_engine"


@pytest.mark.skipif(not (NE / ".venv" / "bin" / "python").exists(), reason="no narrative_engine checkout beside this one")
def test_narrative_engine_keeps_people_and_looks_both_ways():
    """npc_maker's card, read into narrative_engine's mirror and written back, as narrative_engine's own code does."""
    card = CharacterCard(name="Mara", extensions=card_text.with_settings({}, people=PEOPLE, look=LOOK))
    script = ("import json,sys\nfrom campaign import npc_card\n"
              "card=json.load(sys.stdin)\nt=npc_card.template_from_npc(card,'t1')\n"
              "print(json.dumps(npc_card.card_from_template(t)))\n")
    out = subprocess.run([str(NE / ".venv" / "bin" / "python"), "-c", script], cwd=NE, check=True,
                         input=json.dumps(card.model_dump(exclude={"image"})), capture_output=True, text=True)
    back = CharacterCard(**json.loads(out.stdout))
    assert card_text.card_people(back) == PEOPLE and card_text.look_of(back) == LOOK
    assert "pantheon" not in back.extensions
