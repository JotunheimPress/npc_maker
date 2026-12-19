"""Character Card V2/V3 import + export.

Cards are PNG files with the character JSON embedded in a tEXt chunk:
  - V2: keyword `chara`  -> base64( JSON {"spec":"chara_card_v2", "data":{...}} )
  - V3: keyword `ccv3`   -> base64( JSON {"spec":"chara_card_v3", "data":{...}} )

We also accept/emit plain `.json` cards. On import the PNG itself is kept as the
portrait (base64) so the card art is preserved.
"""
from __future__ import annotations

import base64
import io
import json
import math
from typing import Any, Dict

from PIL import Image, PngImagePlugin

from models.schema import CharacterCard, CharacterBook, LorebookEntry


# ---------------------------------------------------------------------------
# spec dict  <->  CharacterCard
# ---------------------------------------------------------------------------
# Entry keys Whimsy maps to its own fields. Anything else on an imported entry (the V2
# spec's numeric `id`, V3's `use_regex`, another app's keys) is kept under
# extensions["_card"] and written back on export.
_ENTRY_MAPPED = {"keys", "content", "extensions", "enabled", "insertion_order", "case_sensitive", "name",
                 "priority", "comment", "selective", "secondary_keys", "constant", "position", "min_stage"}
# Keys inside an entry's extensions that are Whimsy's own bookkeeping, never exported as is.
PRIVATE_EXT = ("whimsy", "_card", "_st")


def entry_from_spec(e: Dict[str, Any]) -> LorebookEntry:
    """One character_book entry -> a LorebookEntry, losing nothing: Whimsy's fields from
    extensions.whimsy, the source's own extensions kept, unmapped keys under "_card"."""
    ext = dict(e.get("extensions") or {}) if isinstance(e.get("extensions"), dict) else {}
    ours = ext.pop("whimsy", None) or {}
    rpg = {k: ours[k] for k in LORE_EXT_FIELDS if ours.get(k) not in (None, "")}
    if "min_stage" not in rpg and e.get("min_stage"):
        rpg["min_stage"] = e["min_stage"]            # written top-level before phase 7
    unmapped = {k: v for k, v in e.items() if k not in _ENTRY_MAPPED}
    if unmapped:
        ext["_card"] = unmapped
    position = e.get("position") if e.get("position") in ("before_char", "after_char") else "before_char"
    return LorebookEntry(
        **rpg,
        keys=[str(k) for k in (e.get("keys") or []) if str(k).strip()],
        content=e.get("content", "") or "",
        enabled=e.get("enabled", True) is not False,
        insertion_order=e.get("insertion_order", 100) if isinstance(e.get("insertion_order"), int) else 100,
        case_sensitive=bool(e.get("case_sensitive") or False),
        name=e.get("name", "") or e.get("comment", "") or "",
        priority=e.get("priority", 10) if isinstance(e.get("priority"), int) else 10,
        selective=bool(e.get("selective") or False),
        secondary_keys=[str(k) for k in (e.get("secondary_keys") or []) if str(k).strip()],
        constant=bool(e.get("constant") or False),
        position=position,
        comment=e.get("comment", "") or "",
        extensions=ext,
    )


def _book_from_spec(d: Dict[str, Any] | None) -> CharacterBook | None:
    if not d:
        return None
    return CharacterBook(
        name=d.get("name", "") or "",
        description=d.get("description", "") or "",
        scan_depth=d.get("scan_depth", 4) or 4,
        token_budget=d.get("token_budget", 512) or 512,
        recursive_scanning=d.get("recursive_scanning", False) or False,
        entries=[entry_from_spec(e) for e in d.get("entries", []) or [] if isinstance(e, dict)],
        extensions=d.get("extensions", {}) or {},
    )


# LorebookEntry fields the V2/V3 spec doesn't have (the spec's own `id` is a number).
# They travel in the entry's extensions.whimsy and come back on import.
LORE_EXT_FIELDS = ("id", "tags", "visibility", "access", "min_stage")


def entry_to_spec(e: LorebookEntry) -> Dict[str, Any]:
    out = e.model_dump()
    ours = {k: out.pop(k) for k in LORE_EXT_FIELDS if k in out}
    ext = dict(out.pop("extensions") or {})
    unmapped = ext.pop("_card", None) or {}
    ext.pop("_st", None)                            # a World Info file's own keys: not card keys
    if out.get("case_sensitive") and "case_sensitive" not in ext:
        ext["case_sensitive"] = True                # where SillyTavern reads it (convertCharacterBook)
    ext["whimsy"] = {**(ext.get("whimsy") or {}), **{k: v for k, v in ours.items() if v not in ("", [], None)}}
    out["extensions"] = ext
    for k, v in unmapped.items():
        out.setdefault(k, v)
    return out


def book_to_spec(book: CharacterBook) -> Dict[str, Any]:
    out = book.model_dump()
    out["entries"] = [entry_to_spec(e) for e in book.entries]
    return out


# Card `data` keys Whimsy reads. Anything else (V3's assets, source, creation_date,
# creator_notes_multilingual, another app's fields) is kept in extensions["whimsy_spec"]
# and written back into a V3 export (phase 7).
_CARD_MAPPED = {"name", "description", "personality", "scenario", "first_mes", "mes_example", "creator_notes",
                "system_prompt", "post_history_instructions", "alternate_greetings", "tags", "creator",
                "character_version", "character_book", "extensions", "nickname", "group_only_greetings"}
SPEC_KEEP = "whimsy_spec"
# CharacterCard fields the V2/V3 spec doesn't have. Like LORE_EXT_FIELDS they travel in the card's
# extensions.whimsy and come back on import; without this a card made by Create with AI lost its
# appearance on the way into the cast (found 2026-12-03).
CARD_EXT_FIELDS = ("appearance", "pronouns", "power_dynamic", "social_acceptance")
_CARD_DEFAULTS = {k: CharacterCard.model_fields[k].default for k in CARD_EXT_FIELDS}
_CARD_TEXT = {"appearance": 500, "pronouns": 40}
_CARD_RANGE = {"power_dynamic": (-100.0, 100.0), "social_acceptance": (0.0, 100.0)}


def _ours_from(ext: Dict[str, Any]) -> Dict[str, Any]:
    """CARD_EXT_FIELDS out of extensions.whimsy (taken out, so the card's own field is the only copy)."""
    w = ext.get("whimsy")
    if not isinstance(w, dict):
        return {}
    w = dict(w)
    got = {k: w.pop(k) for k in CARD_EXT_FIELDS if k in w}
    if w:
        ext["whimsy"] = w
    else:
        ext.pop("whimsy", None)
    out = {}
    for k, v in got.items():                     # an imported card is untrusted: text capped, numbers in range
        if k in _CARD_TEXT and isinstance(v, str):
            out[k] = " ".join(v.split())[:_CARD_TEXT[k]]
        elif k in _CARD_RANGE and isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
            lo, hi = _CARD_RANGE[k]
            out[k] = float(min(max(v, lo), hi))
    return out


def card_from_spec(spec: Dict[str, Any], image_b64: str | None = None) -> CharacterCard:
    """Build a CharacterCard from a V2/V3 spec dict (or a bare data dict)."""
    data = spec.get("data", spec) if isinstance(spec, dict) else {}
    ext = dict(data.get("extensions") or {}) if isinstance(data.get("extensions"), dict) else {}
    unmapped = {k: v for k, v in data.items() if k not in _CARD_MAPPED}
    if unmapped:
        ext[SPEC_KEEP] = {**(ext.get(SPEC_KEEP) or {}), **unmapped}
    ours = _ours_from(ext)
    return CharacterCard(
        **ours,
        image=image_b64,
        name=data.get("name", "Companion") or "Companion",
        description=data.get("description", "") or "",
        personality=data.get("personality", "") or "",
        scenario=data.get("scenario", "") or "",
        first_mes=data.get("first_mes", "") or "",
        mes_example=data.get("mes_example", "") or "",
        creator_notes=data.get("creator_notes", "") or "",
        system_prompt=data.get("system_prompt", "") or "",
        post_history_instructions=data.get("post_history_instructions", "") or "",
        alternate_greetings=data.get("alternate_greetings", []) or [],
        tags=data.get("tags", []) or [],
        creator=data.get("creator", "") or "",
        character_version=data.get("character_version", "") or "",
        character_book=_book_from_spec(data.get("character_book")),
        extensions=ext,
        nickname=data.get("nickname", "") or "",
        group_only_greetings=data.get("group_only_greetings", []) or [],
    )


def card_to_spec(card: CharacterCard, version: int = 2) -> Dict[str, Any]:
    """Serialize a CharacterCard to a V2 (default) or V3 spec dict."""
    data: Dict[str, Any] = {
        "name": card.name,
        "description": card.description,
        "personality": card.personality,
        "scenario": card.scenario,
        "first_mes": card.first_mes,
        "mes_example": card.mes_example,
        "creator_notes": card.creator_notes,
        "system_prompt": card.system_prompt,
        "post_history_instructions": card.post_history_instructions,
        "alternate_greetings": card.alternate_greetings,
        "tags": card.tags,
        "creator": card.creator,
        "character_version": card.character_version,
        "extensions": card.extensions,
    }
    ours = {k: getattr(card, k) for k in CARD_EXT_FIELDS if getattr(card, k) != _CARD_DEFAULTS[k]}
    if ours and isinstance((card.extensions or {}).get("whimsy", {}), dict):   # another app's non-dict: left as is
        ext = dict(card.extensions or {})
        ext["whimsy"] = {**(ext.get("whimsy") if isinstance(ext.get("whimsy"), dict) else {}), **ours}
        data["extensions"] = ext
    if card.character_book:
        data["character_book"] = book_to_spec(card.character_book)
    if version >= 3:
        data["nickname"] = card.nickname
        data["group_only_greetings"] = card.group_only_greetings
        # Fields an imported card had that Whimsy doesn't use go back where they were.
        ext = dict(data["extensions"] or {})
        kept = ext.pop(SPEC_KEEP, None) or {}
        data["extensions"] = ext
        for k, v in kept.items():
            data.setdefault(k, v)
        return {"spec": "chara_card_v3", "spec_version": "3.0", "data": data}
    return {"spec": "chara_card_v2", "spec_version": "2.0", "data": data}


# ---------------------------------------------------------------------------
# PNG / JSON  <->  CharacterCard
# ---------------------------------------------------------------------------
class NeedsConversion(ValueError):
    """Not a standard card: the model can convert it (services/card_convert)."""


TEXT_SUFFIXES = (".json", ".txt", ".md", ".markdown", ".yaml", ".yml")


def import_card_bytes(raw: bytes, filename: str = "") -> CharacterCard:
    """Import a card from raw file bytes (.png or .json). Raises NeedsConversion for a text
    file that is not a standard card (another JSON shape, plain text, Markdown, a broken
    card), which ``card_convert`` can rewrite with the model."""
    from pydantic import ValidationError

    from services.card_convert import standard_spec

    if filename.lower().endswith(TEXT_SUFFIXES) or raw.lstrip()[:1] in (b"{", b"["):
        try:
            obj = json.loads(raw.decode("utf-8"))
        except UnicodeDecodeError:
            raise ValueError("that file is not text")
        except ValueError:
            raise NeedsConversion("plain text")
        spec = standard_spec(obj)
        if spec is None:
            raise NeedsConversion("not a standard card")
        try:
            return card_from_spec(spec)
        except (ValidationError, TypeError, AttributeError):
            raise NeedsConversion("a card with fields in the wrong shape")

    img = Image.open(io.BytesIO(raw))
    text = getattr(img, "text", {}) or {}
    payload = text.get("ccv3") or text.get("chara")
    if not payload:
        raise ValueError("No embedded character data ('chara'/'ccv3') found in PNG.")
    spec = json.loads(base64.b64decode(payload).decode("utf-8"))
    image_b64 = base64.b64encode(raw).decode("ascii")
    return card_from_spec(spec, image_b64=image_b64)


# Lore the players must not read (N1_PLAN.md S-7): narrator-only, and not yet discovered.
HIDDEN_LORE = ("narrator", "undiscovered")


def secret_ids(card: CharacterCard) -> set:
    """The ids of the card's secrets: its listed `secret_ids` and every hidden lore entry."""
    listed = (card.extensions.get("whimsy") or {}).get("secret_ids") or []
    ids = {str(i) for i in listed if isinstance(i, (str, int))}
    for e in (card.character_book.entries if card.character_book else []):
        if e.visibility in HIDDEN_LORE:
            ids.add(e.id)
    # A blank id names nothing; kept, it would match every empty string in the card.
    return {i for i in ids if i.strip()}


def without_secrets(card: CharacterCard) -> CharacterCard:
    """The card for sharing: its secrets and hidden lore gone, and every mention of their ids
    (a `secret_ids` list, an entry's `access`, a knowledge record) gone with them."""
    gone = secret_ids(card)
    data = card.model_dump()
    book = data.get("character_book")
    if book:
        book["entries"] = [e for e in book["entries"] if e["id"] not in gone and e["visibility"] not in HIDDEN_LORE]
    return CharacterCard(**_without_ids(data, gone)) if gone else CharacterCard(**data)


def _without_ids(obj: Any, gone: set) -> Any:
    """Whimsy's `adventure_io._without`: a string that is a gone id is blanked in a dict, and
    dropped from a list along with any record in a list that points at one."""
    if isinstance(obj, dict):
        return {k: ("" if isinstance(v, str) and v in gone else _without_ids(v, gone)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_without_ids(v, gone) for v in obj
                if not (isinstance(v, str) and v in gone)
                and not (isinstance(v, dict) and any(isinstance(x, str) and x in gone for x in v.values()))]
    return obj


def export_card_png(card: CharacterCard, version: int = 2) -> bytes:
    """Render the card as a PNG with embedded character data. Returns PNG bytes."""
    # Base image: the stored portrait, else a blank canvas.
    if card.image:
        img = Image.open(io.BytesIO(base64.b64decode(card.image))).convert("RGBA")
    else:
        img = Image.new("RGBA", (400, 600), (32, 32, 40, 255))

    spec = card_to_spec(card, version=version)
    payload = base64.b64encode(json.dumps(spec).encode("utf-8")).decode("ascii")

    meta = PngImagePlugin.PngInfo()
    meta.add_text("chara", payload)              # V2 key — widely supported
    if version >= 3:
        meta.add_text("ccv3", payload)

    out = io.BytesIO()
    img.save(out, format="PNG", pnginfo=meta)
    return out.getvalue()
