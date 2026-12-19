"""People (#28): an NPC's side characters, kept in `extensions.pantheon.people`.

    .venv/bin/python -m pytest -q tests/test_people.py
"""
from __future__ import annotations

import asyncio

from models.schema import CharacterCard
from services import card_io
from services import card_text as pb

PEOPLE = [{"name": "Ron Weasley", "relation": "close friend", "about": "Hopeless with paperwork."},
          {"name": "Captain Rusk", "relation": "rival", "about": ""},
          {"name": "", "relation": "nameless"}, "junk"]


def _card(**kw):
    return CharacterCard(name="Hermione", extensions={"pantheon": {"people": PEOPLE}}, **kw)


def test_people_are_cleaned_and_capped():
    assert pb.card_people(_card()) == [
        {"name": "Ron Weasley", "relation": "close friend", "about": "Hopeless with paperwork."},
        {"name": "Captain Rusk", "relation": "rival", "about": ""}]
    many = CharacterCard(name="A", extensions={"pantheon": {"people": [{"name": f"P{i}"} for i in range(30)]}})
    assert len(pb.card_people(many)) == pb.PEOPLE_MAX
    assert pb.card_people(CharacterCard(name="A")) == []


def test_the_studio_saves_and_loads_people(cur, project):
    from appcode.bff.studio import Studio

    st = Studio(_user=cur.claims)
    pid = project["id"]
    bad = asyncio.run(st.save(pid, "", {"name": "A"}, people=[{"name": "", "relation": "friend"}]))
    assert not bad["ok"] and bad["field"] == "people"
    r = asyncio.run(st.save(pid, "", {"name": "A"}, people=[{"name": " Ron ", "relation": "friend"}, {}]))
    assert asyncio.run(st.load(pid, r["id"]))["card"]["people"] == [{"name": "Ron", "relation": "friend", "about": ""}]


def test_people_survive_an_export():
    card = _card()
    back = card_io.card_from_spec(card_io.card_to_spec(card))
    assert pb.card_people(back) == pb.card_people(card)


def test_lore_keys_for_people():
    assert pb.lore_keys("Minerva McGonagall") == ["Minerva McGonagall", "Minerva", "McGonagall"]
    assert pb.lore_keys("Captain Rusk") == ["Captain Rusk", "Rusk"]
    assert pb.lore_keys("the Salt Gate", person=False) == ["Salt Gate"]
