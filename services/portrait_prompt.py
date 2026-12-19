"""The portrait prompt compiler (N3_PLAN.md S-2, D-4, D-5): a card and a template give the text ComfyUI draws.

Code, not the model, so the same card and template always give the same prompt. It reads only the name,
pronouns, the tagline (as the role), the look fields, `appearance`, and the first sentence of `personality`
(as the expression). Never the description, lore, secrets, People or scenario: those may hold what the
players mustn't see, and a prompt is shown and kept with the picture.

The layout is the style brief's section 4: who, how they look, what they wear, where, then the template's
lighting, camera and look. An empty field drops its whole phrase; `{{…}}` and "None" never reach the text.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from services.card_text import look_of

POSITIVE_MAX = 2000
SDXL_FIRST_TOKENS = 70           # CLIP reads 77 a chunk and weighs the first most (PRESETS_PLAN.md D-5)
PHRASE_MAX = 300
_EMPTY = {"", "none", "null", "n/a", "na", "unknown", "-", "—"}
_PRONOUN_PERSON = {"he": "a man", "she": "a woman"}


@dataclass(frozen=True)
class Compiled:
    positive: str
    negative: str
    width: int
    height: int
    border: Optional[dict] = None      # the template's checked border, for lettering (BORDERS_AND_TASKS_PLAN.md)

    def as_dict(self) -> dict:
        return {"positive": self.positive, "negative": self.negative, "width": self.width, "height": self.height,
                **({"border": self.border} if self.border else {})}


def _phrase(text, name: str = "") -> str:
    """One clean phrase: macros resolved or dropped, one line, no end punctuation; '' for nothing."""
    text = str(text or "")
    if name:
        text = re.sub(r"\{\{\s*char\s*\}\}", name, text, flags=re.I)
    text = re.sub(r"\{\{.*?\}\}", "", text)
    text = text.replace("{", "").replace("}", "")
    text = " ".join(text.split())
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = re.sub(r"([,.;:!?])[,.;:!?]+", r"\1", text)
    text = text.strip(" ,.;:!?-—")
    if text.lower() in _EMPTY:
        return ""
    if len(text) > PHRASE_MAX:
        text = text[:PHRASE_MAX].rsplit(" ", 1)[0].rstrip(" ,.;:!?-—")
    return text


def _first_sentence(text) -> str:
    text = " ".join(str(text or "").split())
    m = re.match(r"(.+?[.!?])(\s|$)", text)
    return m.group(1) if m else text


def _sentence(*parts: str, sep: str = ", ") -> str:
    parts = [p for p in parts if p]
    if not parts:
        return ""
    if sep.startswith("."):
        parts = [p[:1].upper() + p[1:] for p in parts]
    s = sep.join(parts)
    return s[:1].upper() + s[1:] + "."


def _eyes(value: str) -> str:
    """"pale grey" alone names no feature: it becomes "pale grey eyes" (found on the real model, S-8)."""
    return value if not value or re.search(r"\beyes?\b|\beyed\b", value, re.I) else f"{value} eyes"


def estimate_tokens(text: str) -> int:
    """About what CLIP counts: each word and each mark. Long or rare words are more; this errs short."""
    return len(re.findall(r"[A-Za-z]+|\d+|[^\sA-Za-z\d]", text or ""))


def _first_chunk(phrases, limit: int = SDXL_FIRST_TOKENS) -> tuple:
    """(first, rest): comma phrases, in order, while they fit in `limit` estimated tokens; one that doesn't
    fit is cut to what does (whole words). `rest` is what didn't fit, for the next chunk."""
    out, used, rest = [], 0, []
    phrases = [p for p in phrases if p]
    for i, ph in enumerate(phrases):
        cost = estimate_tokens(ph) + (1 if out else 0)
        if used + cost <= limit:
            out.append(ph)
            used += cost
            continue
        words, cut = ph.split(), []
        while words and used + estimate_tokens(" ".join(cut + words[:1])) + (1 if out else 0) <= limit:
            cut.append(words.pop(0))
        if cut:
            out.append(" ".join(cut).rstrip(" ,;:"))
        rest = ([" ".join(words)] if words else []) + phrases[i + 1:]
        break
    return ", ".join(out), ", ".join(rest)


def _person(pronouns: str) -> str:
    first = re.split(r"[/\s,]", (pronouns or "").strip().lower(), maxsplit=1)[0]
    return _PRONOUN_PERSON.get(first, "")


def compile(card, template: dict) -> Compiled:  # noqa: A001 - the plan's name
    """The prompt for `card` in `template` (a checked portrait template document)."""
    name = _phrase(getattr(card, "name", ""))
    look = {k: _phrase(v, name) for k, v in look_of(card).items()}
    style, model = template.get("style") or {}, template["model"]
    camera = style.get("camera") or {}

    def p(value):
        return _phrase(value, name)

    who = _sentence(f"{p(style.get('medium'))} portrait of {name}" if p(style.get("medium")) and name
                    else f"Portrait of {name}" if name else p(style.get("medium")) and f"{p(style.get('medium'))} portrait",
                    _person(getattr(card, "pronouns", "")), look.get("age", ""), p(getattr(card, "creator_notes", "")))
    looks = _sentence(p(getattr(card, "appearance", "")), look.get("build", ""), look.get("face", ""),
                      look.get("hair", ""), _eyes(look.get("eyes", "")),
                      p(_first_sentence(getattr(card, "personality", ""))), sep=". ")
    clothing = look.get("clothing") or p(style.get("default_clothing"))
    setting = look.get("setting") or p(style.get("default_setting"))
    blocks = [
        who,
        looks,
        _sentence(f"Wearing {clothing}") if clothing else "",
        _sentence(f"Set within {setting}") if setting else "",
        _sentence(*(p(x) for x in style.get("lighting") or [])),
        _sentence(p(camera.get("composition")) and f"{p(camera.get('composition'))} portrait",
                  p(camera.get("pose")), *(p(x) for x in style.get("detail") or [])),
        _sentence(*(p(x) for x in style.get("aesthetic") or []), *(p(x) for x in style.get("palette") or []),
                  p(camera.get("lens")) and f"{p(camera.get('lens'))} lens",
                  p(camera.get("aperture")) and f"{p(camera.get('aperture'))} aperture"),
        _close(p((template.get("border") or {}).get("description")), bool((template.get("border") or {}).get("name"))),
    ]
    if model.get("family") == "sdxl":
        # SDXL: the person first, as short phrases in CLIP's first chunk, then the style (D-5).
        portrait = f"portrait of {name}" if name else "portrait"
        identity, more = _first_chunk([portrait, _person(getattr(card, "pronouns", "")), look.get("age", ""),
                                 p(getattr(card, "creator_notes", "")), look.get("hair", ""), _eyes(look.get("eyes", "")), look.get("build", ""),
                                 look.get("face", ""), clothing and f"wearing {clothing}",
                                 p(_first_sentence(getattr(card, "personality", ""))),   # CLIP ignores case
                                 p(getattr(card, "appearance", ""))], SDXL_FIRST_TOKENS - 1)   # and its "."
        blocks = [_sentence(identity), _sentence(more), _sentence(p(style.get("medium")), setting and f"set within {setting}"),
                  *blocks[4:]]
    positive = "\n\n".join(b for b in blocks if b)
    while len(positive) > POSITIVE_MAX:          # drop style blocks from the end, keeping who and the close
        kept = [b for b in blocks if b]
        if len(kept) <= 3:
            positive = positive[:POSITIVE_MAX].rsplit(" ", 1)[0]
            break
        blocks.remove(kept[-2])
        positive = "\n\n".join(b for b in blocks if b)
    negative = model.get("negative", "") if model.get("family") == "sdxl" else ""
    border = template.get("border") if p((template.get("border") or {}).get("description")) else None
    if border and negative:
        # The frame is wanted now: "border" leaves the compiled negative, not the template (D-2).
        negative = ", ".join(x for x in (t.strip() for t in negative.split(","))
                             if x and not re.fullmatch(r"(?i)borders?|frames?", x))
    return Compiled(positive, negative, int(model["width"]), int(model["height"]), border)


def _close(border: str, name: bool) -> str:
    """The last line, never dropped for length: no borders, or the style's frame (D-2)."""
    if not border:
        return "Single subject, no text, no watermark, no borders."
    band = ", with a plain, empty band across the bottom of the frame" if name else ""
    return f"Single subject, framed by {border}{band}. No text, no watermark."
