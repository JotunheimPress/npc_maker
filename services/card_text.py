"""Card text helpers: People rows, lore trigger keys, and {{char}}/{{user}} macros.

Moved out of Whimsy's prompt_builder (N1_PLAN.md S-2), which builds chat prompts npc_maker
no longer has.
"""
from __future__ import annotations

import re


def substitute_macros(text: str, char_name: str, user_name: str) -> str:
    if not text:
        return ""
    text = re.sub(r"\{\{char\}\}", char_name, text, flags=re.IGNORECASE)
    text = re.sub(r"\{\{user\}\}", user_name, text, flags=re.IGNORECASE)
    return text


# People (#28): the side characters in an NPC's life
PEOPLE_MAX = 20
PEOPLE_NAME_CHARS = 60
PEOPLE_RELATION_CHARS = 100
PEOPLE_ABOUT_CHARS = 300
PEOPLE_ROSTER_CHARS = 900       # the always-on list of names and relations
_TITLES = {"captain", "mother", "father", "brother", "sister", "lord", "lady", "sir", "mr",
           "mrs", "miss", "ms", "dr", "doctor", "professor", "old", "saint", "st", "king",
           "queen", "prince", "princess", "uncle", "aunt", "madam", "master"}


def lore_keys(name: str, person: bool = True) -> list[str]:
    """Trigger keys for a named entry: the name, and for a person the first and last name
    ("Harry", "Potter"; only "Rusk" for Captain Rusk; a place keeps its whole name, since
    "Salt" alone would fire on anything salty). A numbered name ("Rumour 3") gets none, so
    the entry is found by meaning (#20)."""
    name = re.sub(r"^(the|a|an)\s+", "", (name or "").strip(), flags=re.I)
    if not name or re.search(r"\d\s*$", name):
        return []
    keys = [name]
    words = name.split()
    if person and len(words) >= 2:
        titled = words[0].lower().strip(".") in _TITLES
        for short in ([words[-1]] if titled else [words[0], words[-1]]):
            if len(short) >= 3 and short.lower().strip(".") not in _TITLES and short not in keys:
                keys.append(short)
    return keys


def clean_people(items, limit: int = PEOPLE_MAX) -> list[dict]:
    """People rows, cleaned: [{name, relation, about}], named, at most `limit`."""
    out = []
    for p in items or []:
        if not isinstance(p, dict):
            continue
        name = " ".join(str(p.get("name") or "").split())[:PEOPLE_NAME_CHARS]
        if not name:
            continue
        out.append({"name": name,
                    "relation": " ".join(str(p.get("relation") or "").split())[:PEOPLE_RELATION_CHARS],
                    "about": " ".join(str(p.get("about") or "").split())[:PEOPLE_ABOUT_CHARS]})
    return out[:limit]


# The card's own settings (People, Looks, the import source, writing): in extensions.whimsy, beside the RPG fields,
# as Whimsy and narrative_engine keep them (PORTRAIT_API_PLAN.md D-7). Cards stored before kept them under
# OLD_SETTINGS_KEY, which Whimsy and narrative_engine read as their own pre-2026-12-10 key and drop on save.
SETTINGS_KEY = "whimsy"
OLD_SETTINGS_KEY = "pantheon"


def settings(card) -> dict:
    """The card's settings: the older key's, with extensions.whimsy over them. A new dict."""
    ext = getattr(card, "extensions", None) or {}
    if not isinstance(ext, dict):
        return {}
    old = ext.get(OLD_SETTINGS_KEY) if isinstance(ext.get(OLD_SETTINGS_KEY), dict) else {}
    new = ext.get(SETTINGS_KEY) if isinstance(ext.get(SETTINGS_KEY), dict) else {}
    return {**old, **new}


def with_settings(extensions, **values) -> dict:
    """The extensions with these settings in extensions.whimsy (None: the key goes) and none of them left under
    the older key; an older block left empty goes too. A new dict."""
    ext = dict(extensions or {}) if isinstance(extensions, dict) else {}
    new = dict(ext.get(SETTINGS_KEY) or {}) if isinstance(ext.get(SETTINGS_KEY), dict) else {}
    old = dict(ext.get(OLD_SETTINGS_KEY) or {}) if isinstance(ext.get(OLD_SETTINGS_KEY), dict) else None
    for k, v in values.items():
        if v is None:
            new.pop(k, None)
        else:
            new[k] = v
        if old is not None:
            old.pop(k, None)
    ext[SETTINGS_KEY] = new
    if old is not None:
        if old:
            ext[OLD_SETTINGS_KEY] = old
        else:
            ext.pop(OLD_SETTINGS_KEY, None)
    return ext


def card_people(card) -> list[dict]:
    """The card's People; in a scenario chat, joined with the scenario's (with_scenario_people)."""
    ext = settings(card)
    # A card holds up to PEOPLE_MAX; joined with its scenario's, up to twice that.
    return clean_people(ext.get("people"), PEOPLE_MAX * (2 if ext.get("people_joined") else 1))


# Looks (N3_PLAN.md D-4): the optional fields a portrait is drawn from, in the card's settings (`look`)
LOOK_FIELDS = ("age", "hair", "eyes", "build", "face", "clothing", "setting")
LOOK_CHARS = 200


def clean_look(value) -> dict:
    """A look as kept: only LOOK_FIELDS, each one line of at most LOOK_CHARS; empty ones left out."""
    if not isinstance(value, dict):
        return {}
    out = {}
    for k in LOOK_FIELDS:
        text = " ".join(str(value.get(k) or "").split())[:LOOK_CHARS]
        if text:
            out[k] = text
    return out


def look_of(card) -> dict:
    return clean_look(settings(card).get("look"))
