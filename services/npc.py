"""A card's RPG fields, kept in `extensions.whimsy` (RPG_PLAN.md phase 3).

The V2/V3 spec has no place for them, so they ride in the card's extensions: an export
keeps them and other apps ignore them. Every write goes through `clean`.

    speech_style  how they talk                      "Elegant, measured, warm when appropriate"
    goals         what they want, one per line      ["Protect the lineage", ...]
    secret_ids    lore/secret ids only they and the narrator know at the start
    agency        {can_initiate_scenes, can_disagree_with_player, omniscient}
    aliases       other names they answer to
    role          major_npc | minor_npc | ... (free text)
    groups        ids of groups they belong to; "family" makes family-visibility lore theirs
    relationships [{character_id, type, initial_attitude[, has_met]}] as the seed wrote them;
                  they already know each other unless has_met is false or the type is "stranger"
    seed_id       the id the card had in an imported seed pack
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from models.schema import CharacterCard

KEY = "whimsy"
AGENCY = {"can_initiate_scenes": True, "can_disagree_with_player": True, "omniscient": False}
SPEECH_CHARS = 600
GOAL_CHARS = 200
GOALS_MAX = 12
SECRETS_MAX = 20
ALIASES_MAX = 12
_ID = re.compile(r"[^a-z0-9_-]+")


def clean_id(v: Any) -> str:
    return _ID.sub("_", str(v or "").strip().lower()).strip("_")[:64]


def _lines(v: Any, cap: int, most: int) -> List[str]:
    items = v if isinstance(v, list) else str(v or "").splitlines()
    out: List[str] = []
    for x in items:
        t = " ".join(str(x or "").split())[:cap]
        if t and t not in out:
            out.append(t)
    return out[:most]


def _list(v: Any) -> list:
    return v if isinstance(v, list) else []


def clean(d: Any) -> Dict[str, Any]:
    d = d if isinstance(d, dict) else {}
    out: Dict[str, Any] = {}
    if d.get("speech_style"):
        out["speech_style"] = " ".join(str(d["speech_style"]).split())[:SPEECH_CHARS]
    goals = _lines(d.get("goals"), GOAL_CHARS, GOALS_MAX)
    if goals:
        out["goals"] = goals
    secrets = []
    for s in _list(d.get("secret_ids")):
        sid = clean_id(s)
        if sid and sid not in secrets:
            secrets.append(sid)
    if secrets:
        out["secret_ids"] = secrets[:SECRETS_MAX]
    if isinstance(d.get("agency"), dict):
        out["agency"] = {k: bool(d["agency"].get(k, v)) for k, v in AGENCY.items()}
    aliases = _lines(d.get("aliases"), 80, ALIASES_MAX)
    if aliases:
        out["aliases"] = aliases
    groups = []
    for g in _list(d.get("groups")):
        gid = clean_id(g)
        if gid and gid not in groups:
            groups.append(gid)
    if groups:
        out["groups"] = groups[:12]
    if d.get("role"):
        out["role"] = " ".join(str(d["role"]).split())[:40]
    rels = []
    for r in _list(d.get("relationships")):
        if isinstance(r, dict) and clean_id(r.get("character_id")):
            rel = {"character_id": clean_id(r["character_id"]),
                   "type": " ".join(str(r.get("type") or "").split())[:60],
                   "initial_attitude": " ".join(str(r.get("initial_attitude") or "").split())[:200]}
            if isinstance(r.get("has_met"), bool):
                rel["has_met"] = r["has_met"]
            rels.append(rel)
    if rels:
        out["relationships"] = rels[:20]
    if d.get("seed_id"):
        out["seed_id"] = clean_id(d["seed_id"])
    return out


def fields(card: CharacterCard) -> Dict[str, Any]:
    """The card's RPG fields, with defaults filled in."""
    d = clean((card.extensions or {}).get(KEY))
    d.setdefault("agency", dict(AGENCY))
    return d


def set_fields(card: CharacterCard, d: Dict[str, Any]) -> CharacterCard:
    ext = dict(card.extensions or {})
    cleaned = clean(d)
    if cleaned:
        ext[KEY] = cleaned
    else:
        ext.pop(KEY, None)
    card.extensions = ext
    return card
