"""Create with AI's kind (#63): a character, an NPC card. What the interview generates, how
it checks, and what Import makes.

    .venv/bin/python -m pytest -q tests/test_creator_kinds.py
"""
from __future__ import annotations

import asyncio


import main
from models.schema import CharacterCard
from services import card_io, creator, creator_kinds, npc


def run(coro):
    return asyncio.run(coro)


def _answered(kind: str, **values):
    iv = creator.start(kind)
    k = creator.KINDS[kind]
    for key, v in values.items():
        assert creator.set_value(iv, k.aspect(key), v, "yours"), key
    return iv


MARA = dict(name="Mara Vell", role="the harbour's lamplighter", appearance="Fifties, salt-grey braid, oilskin coat",
            personality="Dry, patient, fiercely private", speech="Short sentences; answers questions with questions",
            goals=["Keep the lights burning", "Keep her bargain hidden"], first_line="Late ferry. You'll want a bed.",
            pronouns="she/her", age="Fifty-three", background="Born in the harbour; lost her brother to the sea.",
            secrets=["She bargained with the sea for her brother's life."],
            people=["Old Tom - ferryman - trusts him with everything but the debt", "Jory Pike - apprentice"],
            agency="Responds, but argues back", example_lines=["Mind the step.", "Who's asking?"], tags=["harbour", "mystery"])


# --------------------------------------------------------------------------
# A character
# --------------------------------------------------------------------------
def test_a_character_becomes_a_v2_card_with_its_rpg_fields(cur):
    iv = _answered("character", **MARA)
    files = creator_kinds.CHARACTER.generate(iv, cur)
    spec = files["card.json"]
    assert spec["spec"] == "chara_card_v2"
    card = card_io.card_from_spec(spec)                                   # it round-trips
    assert (card.name, card.first_mes, card.personality) == ("Mara Vell", "Late ferry. You'll want a bed.",
                                                              "Dry, patient, fiercely private")
    assert card.description.startswith("Role: The harbour's lamplighter.")
    assert "Age: Fifty-three." in card.description and "salt-grey braid" in card.description
    assert card.mes_example == "<START>\n{{char}}: Mind the step.\n{{char}}: Who's asking?"
    assert card.tags == ["harbour", "mystery"]
    f = npc.fields(card)
    assert f["speech_style"].startswith("Short sentences") and f["goals"] == MARA["goals"]
    assert f["agency"] == {"can_initiate_scenes": False, "can_disagree_with_player": True, "omniscient": False}
    secret = card.character_book.entries[0]
    assert secret.visibility == "narrator" and f["secret_ids"] == [secret.id]
    assert secret.content == "She bargained with the sea for her brother's life."
    assert card.extensions["whimsy"]["people"] == [
        {"name": "Old Tom", "relation": "ferryman", "about": "trusts him with everything but the debt"},
        {"name": "Jory Pike", "relation": "apprentice", "about": ""}]
    assert "_context" not in files                                         # not made for a world


def test_the_check_and_import_go_to_the_interviews_project(cur, project):
    other = run(main.create_project({"name": "Elsewhere"}, cur=cur))
    run(main.use_project(other["id"], cur))                     # the page's current project doesn't matter
    run(main.create_card(project["id"], CharacterCard(name="Mara Vell"), cur=cur))
    where = main.Where(project["id"], cur.user.id)
    files = creator_kinds.CHARACTER.generate(_answered("character", name="Mara Vell", role="runs the lamps",
                                                       people=["Mara Vell - herself"]), where)
    assert card_io.card_from_spec(files["card.json"]).description == "Role: Runs the lamps."
    rep = creator_kinds.CHARACTER.check(files, where)
    assert "There's already a card called Mara Vell: this one is imported beside it." in rep["warnings"]
    out = run(creator_kinds.CHARACTER.do_import(files, where))
    saved = main._store().npc(project["id"], out["card_id"])
    assert saved.name == "Mara Vell" and out["open"] == f"#/create/{saved.id}"
    assert out["project_id"] == project["id"] and len(main._store().npcs(project["id"])) == 2
    assert main._store().npcs(other["id"]) == []


def test_only_the_character_kind_is_offered():
    kinds = {k["name"]: k for k in run(main.creator_kinds(cur=None))}
    assert list(kinds) == ["character"] and kinds["character"]["required"] == 7
    assert creator_kinds.CHARACTER.aspect("agency").choices == list(creator_kinds.AGENCY)
