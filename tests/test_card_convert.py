"""Importing a character file in any format (#26): standard cards import as before; any
other file is rewritten by the model, with code copying what has a clear structure.

    .venv/bin/python -m pytest -q tests/test_card_convert.py
"""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import HTTPException


import main
from services import card_convert as cc
from services import card_io

SOURCE = {
    "schema_version": "1.0", "id": "h",
    "identity": {"name": "Hermione Granger", "gender": "female"},
    "speech": {"example_phrases": ["Oh, honestly!", "For heaven's sake."]},
    "relationships": [{"name": "Harry Potter", "relationship": "Close friend"},
                      {"name": "Minerva McGonagall", "relationship": "Mentor"}],
    "world": [{"name": "The Leaky Cauldron", "type": "place", "text": "A pub on Charing Cross Road."},
              {"name": "Rumour 1", "type": "rumour", "text": "A dragon was seen over Kent."}],
    "first_message": "*She looks up from a book.* \"Oh! I didn't see you there.\"",
    "examples": [{"user": "Hi.", "character": "\"Hello.\""},
                 {"user": "Tea?", "character": "*She smiles.* \"Please.\""}],
    "avatar": {"enabled": False, "expression_mapping": {"happy": "smile"}},
    "tts": {"engine": "kokoro", "voice": None},
    "memory": {"storage": "external"},
}

ANSWER = {
    "name": "Hermione Granger", "pronouns": "She/Her",
    "description": "{{char}} is a Ministry researcher. She loves strong black tea.",
    "personality": "Brilliant and stubborn.", "tagline": "A brilliant witch who hates being wrong",
    "appearance": "Wavy brown hair, brown eyes.",
    "scenario": "She loves strong black tea. The story opens in a bookshop where the user meets her.",
    "first_mes": "MODEL WROTE THIS", "mes_example": "<START>\n{{user}}: invented\n<END>",
    "writing_reminder": "Never agree automatically.", "reply_length": "short",
    "tags": ["Harry Potter", "witch"], "lore": [{"keys": ["Harry"], "content": "merged everyone"}],
}


class Kob:
    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    async def generate_answer(self, prompt, params):
        self.prompts.append(prompt)
        return self.answers.pop(0) if self.answers else ""


# ---- which files need the model ------------------------------------------------------

def test_standard_cards_skip_the_model():
    v2 = {"spec": "chara_card_v2", "data": {"name": "A", "description": "d", "first_mes": "hi"}}
    assert cc.standard_spec(v2) is v2
    assert cc.standard_spec({"name": "A", "description": "d"})
    wpp = cc.standard_spec({"char_name": "Kael", "char_persona": "[character(\"Kael\")]",
                            "char_greeting": "Closed.", "world_scenario": "Vell."})
    assert wpp == {"name": "Kael", "description": "[character(\"Kael\")]", "scenario": "Vell.",
                   "first_mes": "Closed.", "mes_example": ""}
    assert cc.standard_spec(SOURCE) is None
    assert cc.standard_spec({"name": "A", "personality": {"traits": []}, "description": "d"}) is None


@pytest.mark.parametrize("raw,name", [
    (json.dumps(SOURCE), "h.json"),
    ("Name: Isolde\nA blunt airship captain.", "isolde.txt"),
    (json.dumps({"spec": "chara_card_v2", "data": {"name": "A", "description": "d",
                                                   "first_mes": "hi", "tags": "oops"}}), "broken.json"),
])
def test_other_files_need_converting(raw, name):
    with pytest.raises(card_io.NeedsConversion):
        card_io.import_card_bytes(raw.encode(), name)


def test_the_import_route_asks_for_conversion(cur, project):
    class Upload:
        filename = "h.json"

        async def read(self):
            return json.dumps(SOURCE).encode()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.import_card(project["id"], Upload(), cur=cur))
    assert exc.value.status_code == 409 and not main._store().npcs(project["id"])


# ---- what code copies ------------------------------------------------------------------

def test_structured_parts_are_copied_word_for_word():
    shown, ex = cc.extract(SOURCE)
    assert ex.first_mes == SOURCE["first_message"]
    assert ex.examples == [("Hi.", '"Hello."'), ("Tea?", '*She smiles.* "Please."')]
    assert ex.phrases == ["Oh, honestly!", "For heaven's sake."]
    assert ex.people == [{"name": "Harry Potter", "relation": "Close friend", "about": ""},
                         {"name": "Minerva McGonagall", "relation": "Mentor", "about": ""}]
    assert [(e.keys, e.content) for e in ex.lore] == [
        (["Leaky Cauldron"], "The Leaky Cauldron: A pub on Charing Cross Road."),
        ([], "Rumour 1: A dragon was seen over Kent."),          # found by meaning (#20)
    ]
    text = json.dumps(shown)
    for gone in ("kokoro", "expression_mapping", "external", "schema_version", "Oh, honestly"):
        assert gone not in text
    assert "Harry Potter" in text                    # a small list stays for the description


def test_lore_keys():
    assert cc.lore_keys("Captain Rusk") == ["Captain Rusk", "Rusk"]
    assert cc.lore_keys("Mags") == ["Mags"]
    assert cc.lore_keys("the Salt Gate", person=False) == ["Salt Gate"]
    assert cc.lore_keys("Rumour 12") == []


# ---- the model's part, cleaned -----------------------------------------------------------

def test_a_conversion_keeps_the_files_own_parts_over_the_models():
    kob = Kob("Here you go:\n" + json.dumps(ANSWER) + "\nHope that helps!")
    card = asyncio.run(cc.convert(kob, json.dumps(SOURCE), "h.json"))
    assert card.name == "Hermione Granger" and card.pronouns == ""        # she/her is the default
    assert card.first_mes == SOURCE["first_message"]
    assert card.mes_example == ('<START>\n{{user}}: Hi.\n{{char}}: "Hello."\n'
                                '<START>\n{{user}}: Tea?\n{{char}}: *She smiles.* "Please."')
    assert [e.content for e in card.character_book.entries][0].startswith("The Leaky Cauldron")
    assert card.extensions["whimsy"]["people"][0] == {"name": "Harry Potter",
                                                        "relation": "Close friend", "about": ""}
    assert card.description.endswith('Things {{char}} might say: "Oh, honestly!" "For heaven\'s sake."')
    assert card.scenario == "The story opens in a bookshop where {{user}} meets her."
    assert card.post_history_instructions == "Never agree automatically."
    assert card.creator_notes == "A brilliant witch who hates being wrong"
    assert card.extensions["whimsy"]["writing"] == {"reply_length": "short", "start_style": "chat"}
    assert card.tags == ["harry potter", "witch"]
    assert card.extensions["whimsy"]["import_source"]["file"] == "h.json"
    prompt = kob.prompts[0]
    assert '"first_mes"' not in prompt and '"mes_example"' not in prompt and '"lore"' not in prompt
    assert "never add backstory" in prompt


def test_plain_text_lets_the_model_write_everything():
    answer = dict(ANSWER, mes_example="<START>\n{{user}}: Hi\n{{char}}: Hey\n<END>",
                  people=[{"name": "Bram", "relation": "first mate", "about": "Cooks for the crew."},
                          {"relation": "nameless"}])
    kob = Kob(json.dumps(answer))
    card = asyncio.run(cc.convert(kob, "Name: Hermione\nA witch who loves tea.", "h.txt"))
    assert card.first_mes == "MODEL WROTE THIS"
    assert card.mes_example == "<START>\n{{user}}: Hi\n{{char}}: Hey"          # <END> gone
    assert [e.content for e in card.character_book.entries] == ["merged everyone"]
    assert '"first_mes"' in kob.prompts[0] and "never invent it" in kob.prompts[0]
    assert card.extensions["whimsy"]["people"] == [
        {"name": "Bram", "relation": "first mate", "about": "Cooks for the crew."}]
    assert '"people"' in kob.prompts[0]


def test_a_bad_answer_is_retried_once_then_reported():
    card = asyncio.run(cc.convert(Kob("I can't do JSON", json.dumps(ANSWER)), "Name: H. A witch.", "h.txt"))
    assert card.name == "Hermione Granger"
    with pytest.raises(cc.ConvertError):
        asyncio.run(cc.convert(Kob("nope", "still nope"), "Name: H. A witch.", "h.txt"))


def test_the_files_own_name_is_the_fallback():
    card = asyncio.run(cc.convert(Kob(json.dumps(dict(ANSWER, name=""))), json.dumps(SOURCE), "h.json"))
    assert card.name == "Hermione Granger"


def test_too_long_or_empty_is_refused_before_any_call():
    with pytest.raises(cc.ConvertError, match="too long"):
        cc.prepare("x" * (cc.MAX_SOURCE_CHARS + 1))
    with pytest.raises(cc.ConvertError, match="empty"):
        cc.prepare("   ")


# ---- the Studio's stream and save -----------------------------------------------------------

def test_the_studio_converts_and_saves_with_the_source(cur, project, monkeypatch):
    from appcode.bff.studio import Studio

    monkeypatch.setattr(main, "kobold", Kob(json.dumps(ANSWER)))
    st = Studio(_user=cur.claims)

    async def run():
        return [ev async for ev in st.convert(json.dumps(SOURCE), "h.json")]
    evs = asyncio.run(run())
    done = evs[-1]
    assert done["done"] and done["card"]["name"] == "Hermione Granger"
    assert done["card"]["extensions"]["whimsy"]["writing"]["reply_length"] == "short"   # kept for play
    assert done["source"]["file"] == "h.json"
    assert not main._store().npcs(project["id"])                 # nothing saved yet
    c = done["card"]
    r = asyncio.run(st.save(project["id"], "", {"name": c["name"], "description": c["description"]},
                            import_source=done["source"]))
    saved = main.card_of(main._store().npc(project["id"], r["id"]))
    assert json.loads(saved.extensions["whimsy"]["import_source"]["text"])["id"] == "h"
