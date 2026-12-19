"""Reading keeps only what the document says, checked in code (FAST_OR_DETAILED_PLAN.md S-5).

The notes below are what two models wrote for the same document on this machine, 2026-12-03: Cydonia 24B kept to
the text; Rocinante-X 12B wrote a whole person. Each is checked as it came.

    .venv/bin/python -m pytest -q tests/test_grounded_reading.py
"""
from __future__ import annotations

import base64

import pytest

import main
from services import creator, creator_kinds  # noqa: F401 - the character kind registers on import
from tests.test_creator import box, model, run  # noqa: F401 - fixtures

LANTERN = """The Lantern Street Ledger

Wren Halloway keeps the lamp shop on Lantern Street: a tall woman of sixty with ink-stained fingers and a
grey braid, who never forgets a debt. Her apprentice, Tomas Pell, is a nervous boy of fifteen with a
cracked voice and big ears, who dreams of the navy. Across the street, Captain Idris Moor of the city
watch drinks too much and knows every smuggler by name.
"""

KEPT = ["apprentice to Wren Halloway at the lamp shop on Lantern Street", "nervous", "has a cracked voice",
        "dreams of joining the navy", "fifteen years old", "Captain of the City Watch on Lantern Street",
        "Member of the city watch who drinks excessively but knows every smuggler in the city by name",
        "big ears", "Tomas Pell", "a tall woman of sixty with a grey braid"]
DROPPED = ["A stocky man in his forties with a thick beard and weathered skin from years of service.",
           "Laid-back but observant, he's known for being friendly with the locals.",
           "Raised near the docks, joined the city watch as a young man, worked his way up to captain",
           "City watch uniform: dark blue coat with brass buttons, trousers, and a tricorn hat.",
           "Dark brown, slightly greying at the temples, cut short and messy",
           "Dreamy, anxious, loyal to his work", "Earn enough money to join the navy",
           "Brown, wide and attentive", "Genre: Urban Fantasy", "Forties",
           "Sometimes sneaks out to watch ships at the harbor"]


@pytest.mark.parametrize("note", KEPT)
def test_what_the_document_says_is_kept(note):
    assert creator.grounded(note, LANTERN), note


@pytest.mark.parametrize("note", DROPPED)
def test_what_a_model_made_up_is_dropped(note):
    assert not creator.grounded(note, LANTERN), note


def test_a_digest_keeps_only_notes_the_text_carries_and_fill_only_what_the_notes_do(model, box):
    iv = creator.start("character", "Captain Idris Moor")
    src = creator.add_source(box, iv, "lantern-street.md", base64.b64encode(LANTERN.encode()).decode())
    model["digest"] = [{"role": ["Captain of the city watch", "Raised near the docks"],
                        "appearance": ["A stocky man with a thick beard"],
                        "goals": ["knows every smuggler by name", "Keep peace in his district"]}]
    run(creator.digest(main.kobold, box, iv, src))
    assert src.notes == {"role": ["Captain of the city watch"], "goals": ["knows every smuggler by name"]}
    model["fill"] = {"role": "Captain of the city watch, a gruff veteran with a scar",
                     "goals": ["Know every smuggler by name", "Retire to the country"]}
    filled = run(creator.fill_from_sources(main.kobold, iv))
    assert filled == ["role", "goals"]
    assert iv.aspects["role"].value == "Captain of the city watch"   # the scarred veteran is the model's: cut
    assert iv.aspects["goals"].value == ["Know every smuggler by name"] and iv.aspects["goals"].status == "source"
    assert iv.aspects["appearance"].status == "open"


@pytest.mark.parametrize("value, kept", [
    ("Nervous, dreamy, hardworking", "Nervous, dreamy"),
    ("The lamp shop on Lantern Street, occasionally the harbor", "The lamp shop on Lantern Street"),
    ("A nervous boy of fifteen with a cracked voice and big ears, who dreams of the navy.",
     "A nervous boy of fifteen with a cracked voice and big ears, who dreams of the navy."),
    ("Raised near the docks, joined the city watch as a young man, worked his way up to captain", None),
    ("Dark brown, slightly greying at the temples, cut short and messy", None),
])
def test_a_made_up_part_is_cut_and_the_true_parts_kept(value, kept):
    """2026-12-03, Rocinante-X 12B: a mostly true note carried one made-up word through the 60% share."""
    assert creator.keep_grounded(value, LANTERN) == kept


# --- review fixes ---------------------------------------------------------------------------------------
def test_a_note_that_says_the_opposite_is_dropped():
    assert not creator.grounded("Mara is not a smuggler", "Mara is a smuggler.")
    assert creator.grounded("Mara is not a smuggler", "Mara is not a smuggler, whatever they say.")


def test_other_scripts_are_checked_too():
    text = "Капитан Идрис Мур из городской стражи пьёт слишком много."
    assert creator.grounded("Капитан городской стражи", text)
    assert not creator.grounded("Густая борода и треуголка", text)              # a beard and a tricorn hat
    assert creator.grounded("Björn Halvarsson", "Björn Halvarsson keeps the boats.")


def test_a_number_with_a_comma_stays_whole():
    text = "Rusk owes 1,000 crowns to the harbour master."
    assert creator.keep_grounded("owes 1,000 crowns; fears the sea", text) == "owes 1,000 crowns"


def test_a_choice_is_kept_when_its_notes_are_the_text_s(model, box):
    """Review: a fixed label (how they act) never matches the text word for word; its notes are what's checked."""
    iv = creator.start("character", "Captain Idris Moor")
    text = "Moor runs the watch and never backs down."
    src = creator.add_source(box, iv, "moor.md", base64.b64encode(text.encode()).decode())
    model["digest"] = [{"agency": ["runs the watch and never backs down"]}]
    run(creator.digest(main.kobold, box, iv, src))
    label = next(c for c in creator_kinds.AGENCY if "argues back" in c and "Starts" in c)
    model["fill"] = {"agency": label}
    assert run(creator.fill_from_sources(main.kobold, iv)) == ["agency"]
    assert iv.aspects["agency"].value == label and iv.aspects["agency"].status == "source"
