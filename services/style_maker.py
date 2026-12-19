"""A portrait style written from the GM's description and what their documents say (STYLE_MAKER_PLAN.md).

Two steps, as Create with AI (D-1):
  1. `passages`: the document's own sentences about the look, read only from the parts that name what to look
     for ("Trumps", D-2) and word-checked against the part they came from, so nothing the model made up is
     taken as the story's.
  2. `write_style`: one call writes the style's fields from the description and those passages. Each field is
     marked "source" (with the passage it rests on) or "ai" (D-3). Only the look is written: the model
     settings come from `base`, the project's default style (D-4). An artist's name the AI writes goes,
     unless the GM wrote it (D-5).
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional

from services import portrait_templates as pt
from services.creator import CreatorError, _ask_json, chunks, grounded

PARTS_MAX = 12               # document parts read for passages (D-2)
PART_CHARS = 6000
PASSAGES_MAX = 20
PASSAGE_CHARS = 400
PASSAGE_TOKENS = 500
STYLE_TOKENS = 700
DESCRIPTION_MAX = 1000
SOURCES_MAX = 3
SOURCE_CHARS = 2_000_000     # a whole novel: only the parts naming what to look for reach the model (D-2, D-11)
LOOK_FOR_MAX = 5
SOURCE_SHARE = 0.4           # of a "from the story" field's words found in its passages; else it's the AI's
PASSAGE_SHARE = 0.9          # of a passage's words found in its part: it was copied, not written

FIELDS = (*(f"style.{k}" for k in pt.TEXTS), *(f"style.{k}" for k in pt.LISTS),
          *(f"style.camera.{k}" for k in pt.CAMERA), "model.negative", "border.description")
_STOP_CAPS = frozenset("""A An The I In On At Of And Or But With For To From By As My Our Their His Her Its This That
These Those Make Like Style Styled Portrait Portraits Character Characters Story""".split())
# "in the style of Alphonse Mucha", "by John Singer Sargent", "after Rembrandt": a named artist (D-5).
_ARTIST = re.compile(r"\b(?:in the (?:manner|style) of|style of|painted by|drawn by|by|after|à la|a la)\s+"
                     r"((?:[A-Z][\w'’.-]+)(?:\s+(?:van|von|de|da|del|di|la|le|[A-Z][\w'’.-]+))*)")


@dataclass
class Passage:
    text: str
    where: int                       # the part it was read from, 1-based


@dataclass
class Draft:
    template: dict                   # passes portrait_templates.check
    marks: Dict[str, dict] = field(default_factory=dict)   # field -> {"by": "source"|"ai", "quote": str}


def look_for_words(description: str, given: str = "") -> List[str]:
    """What to look for in the documents: the GM's words if given ("Trumps, Trump cards"), else the
    description's capitalised words that aren't sentence furniture ("Amber", "Trumps")."""
    if (given or "").strip():
        words = [w.strip() for w in re.split(r"[,;\n]", given) if w.strip()]
    else:
        words = [w for w in re.findall(r"\b[A-Z][\w'’-]{2,}\b", description or "") if w not in _STOP_CAPS]
    out: List[str] = []
    for w in words:
        if w.lower() not in (o.lower() for o in out):
            out.append(w[:60])
    return out[:LOOK_FOR_MAX]


def _names(part: str, words: List[str]) -> bool:
    """Whether a part names one of the words (a plural or a possessive counts: Trump, Trumps, Trump's)."""
    return any(re.search(r"\b" + re.escape(w.rstrip("s")) + r"(?:s|es|'s|’s)?\b", part, re.I) for w in words)


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[“”\"‘’']", "'", str(text or "")).split()).lower()


async def passages(model, text: str, look_for: List[str],
                   progress: Optional[Callable[[str], Awaitable[None]]] = None) -> List[Passage]:
    """The document's own sentences about how what it calls `look_for` looks, oldest first."""
    if not look_for or not (text or "").strip():
        return []
    parts = [(i, p) for i, p in enumerate(chunks(text, PART_CHARS), 1) if _names(p, look_for)][:PARTS_MAX]
    out: List[Passage] = []
    what = " or ".join(f'"{w}"' for w in look_for)
    for n, (i, part) in enumerate(parts, 1):
        if progress is not None:
            await progress(f"Reading the parts that mention {look_for[0]} ({n} of {len(parts)})")
        prompt = (f"Text:\n<<<\n{part}\n>>>\n\nCopy, word for word, the sentences in the text above that describe "
                  f"how {what} look: their appearance, how they are made, painted or drawn, their colours, "
                  "material, feel or style, and their edges, frames or borders. Copy only sentences that are in the text; change nothing. If none "
                  'describe how they look, answer with an empty list.\n\nAnswer with JSON only: {"passages": ["...", ...]}')
        got = await _ask_json(model, prompt, PASSAGE_TOKENS, f"style passages {n}/{len(parts)}") or {}
        items = got.get("passages") if isinstance(got.get("passages"), list) else []
        norm_part = _norm(part)
        for item in items:
            t = " ".join(str(item or "").split())[:PASSAGE_CHARS]
            if not t:
                continue
            # Copied, not written: the whole of it in the part, or nearly all of its words.
            if _norm(t) not in norm_part and not grounded(t, part, PASSAGE_SHARE):
                continue
            if all(_norm(t) != _norm(p.text) for p in out):
                out.append(Passage(t, i))
        if len(out) >= PASSAGES_MAX:
            break
    return out[:PASSAGES_MAX]


def _style_prompt(description: str, found: List[Passage], negative: bool) -> str:
    quoted = "\n".join(f"[{k}] {p.text}" for k, p in enumerate(found, 1)) or "(none)"
    keys = ('"medium": "one phrase", "aesthetic": ["short phrases"], "lighting": [...], "detail": [...], '
            '"palette": ["colours"], "default_setting": "the background, one phrase", "default_clothing": "one '
            'phrase", "camera": {"lens": "", "aperture": "", "composition": "", "pose": ""}'
            + (', "negative": "what to keep out of the picture, comma separated"' if negative else "")
            + ', "border": "the frame around the whole portrait, one phrase (a card\'s gilt edge, a carved wooden '
              'frame), or \"\" for none", "lettering": "one of ' + ", ".join(pt.LETTERINGS) + '"')
    return ("You design the visual style for a set of character portraits, all drawn alike by an image model.\n\n"
            f"What the game master wants:\n<<<\n{description}\n>>>\n\n"
            f"What their story says about this look (numbered passages):\n{quoted}\n\n"
            "Write the style. Where a passage speaks to a field, follow it and give its number; otherwise use your "
            "own judgement for a look that fits, and give no number. Describe the look in plain words: don't name "
            "any artist. Write a border only if the game master or a passage speaks of a frame, a card, a border or "
            "an edge; otherwise leave it empty. Keep phrases short (a few words each, at most 12 per list). The portrait is of one "
            "person, so describe the style, not who is in it.\n\n"
            'Answer with JSON only: {"name": "a short name for the style", "style": {' + keys + '}, '
            '"from": {"field": [passage numbers], ...}} where each field in "from" is one of: '
            + ", ".join(_short(f) for f in FIELDS) + ".")


def _short(f: str) -> str:
    """A field's name in the model's answer: medium, lens, negative, border."""
    return "border" if f == "border.description" else f.rsplit(".", 1)[-1]


def _no_artists(value: str, allowed: str) -> str:
    """The value without a named artist the GM didn't write themself (D-5)."""
    def drop(m):
        return m.group(0) if m.group(1).lower() in allowed.lower() else ""
    return " ".join(_ARTIST.sub(drop, value).split()).strip(" ,;")


def _clip_text(v: Any, limit: int, allowed: str) -> str:
    s = _no_artists(" ".join(str(v or "").split()), allowed) if isinstance(v, (str, int, float)) else ""
    if len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0].rstrip(" ,;")
    return s


def _clip_list(v: Any, allowed: str) -> List[str]:
    items = v if isinstance(v, list) else re.split(r"\s*[,;]\s*", v) if isinstance(v, str) else []
    out: List[str] = []
    for item in items:
        t = _clip_text(item, pt.ITEM_MAX, allowed)
        if t and t.lower() not in (o.lower() for o in out):
            out.append(t)
    return out[:pt.LIST_MAX]


def _value(tpl: dict, key: str) -> Any:
    cur: Any = tpl
    for k in key.split("."):
        cur = cur.get(k) if isinstance(cur, dict) else None
    return cur


async def write_style(model, description: str, found: List[Passage], base: dict, name: str = "") -> Draft:
    """The style, as an unsaved template: the look from the model, everything else from `base` (the project's
    default style). CreatorError when the model's answer can't be used at all."""
    description = " ".join((description or "").split())[:DESCRIPTION_MAX]
    if not description:
        raise CreatorError("describe the look you want first")
    family = (base.get("model") or {}).get("family", "flux2")
    negative = family in ("sdxl", "zimage")            # FLUX.2 runs at CFG 1 and never reads one
    out = await _ask_json(model, _style_prompt(description, found, negative), STYLE_TOKENS, "style write")
    style = (out or {}).get("style")
    if not isinstance(style, dict):
        raise CreatorError("the model's answer wasn't a style; try again")
    camera = style.get("camera") if isinstance(style.get("camera"), dict) else {}
    tpl = copy.deepcopy(base)                         # model, size, steps and fallback stay the project's (D-4)
    tpl["name"] = _clip_text(name, pt.NAME_MAX, description) or _clip_text(out.get("name"), pt.NAME_MAX, "") \
        or "New style"
    tpl["style"] = {**{k: _clip_text(style.get(k), pt.TEXT_MAX, description) for k in pt.TEXTS},
                    **{k: _clip_list(style.get(k), description) for k in pt.LISTS},
                    "camera": {k: _clip_text(camera.get(k), pt.ITEM_MAX, description) for k in pt.CAMERA}}
    border = _clip_text(style.get("border") or out.get("border"), pt.TEXT_MAX, description)
    lettering = str(style.get("lettering") or out.get("lettering") or "").strip().lower()
    tpl.pop("border", None)
    if border:                         # a frame from the story or the GM's words; the name on it (D-6)
        tpl["border"] = {"description": border, "name": True,
                         "lettering": lettering if lettering in pt.LETTERINGS else pt.LETTERINGS[0]}
    if negative:
        tpl["model"]["negative"] = _clip_text(style.get("negative") or out.get("negative"), pt.NEGATIVE_MAX,
                                              description) or tpl["model"].get("negative", "")
    tpl = pt.check(tpl)
    if not any(tpl["style"][k] for k in (*pt.TEXTS, *pt.LISTS)):
        raise CreatorError("the model wrote an empty style; try again")

    said = out.get("from") if isinstance(out.get("from"), dict) else {}
    marks: Dict[str, dict] = {}
    for f in FIELDS:
        value = _value(tpl, f)
        if not value or (f == "model.negative" and not negative):
            continue
        short = _short(f)
        nums = said.get(short, said.get(f, []))
        nums = nums if isinstance(nums, list) else [nums]
        cited = [found[n - 1] for n in nums if isinstance(n, int) and 1 <= n <= len(found)]
        text = " ".join(value) if isinstance(value, list) else str(value)
        # Said to rest on a passage, and its words bear that out; otherwise it's the AI's (D-3).
        if cited and grounded(text, " ".join(p.text for p in cited), SOURCE_SHARE):
            marks[f] = {"by": "source", "quote": cited[0].text}
        else:
            marks[f] = {"by": "ai", "quote": ""}
    return Draft(template=tpl, marks=marks)
