"""The chat test console (N2_PLAN.md S-9, D-14; REQUIREMENTS.md R-17): talk to an NPC to see how it plays.

**It keeps nothing.** The scratch persona (a name and one line) and the conversation live in the caller's
tab or client; each reply is built from the card and the turns sent with it, and nothing is written.

The prompt: the card (description, personality, looks, way of speaking, goals, scenario, example lines),
its People, and the lore whose keys appear in the last turns (or that is always on), within the model's
context window, the oldest turns dropped first. The caller passes the card as their role may read it: a
tester's has no secrets (D-4). Replies go through KoboldCPP's lock like every model call (D-13).
"""
from __future__ import annotations

import re
from typing import Any, AsyncGenerator, Dict, List, Optional

from muninn import context as ctx

from services.card_text import card_people, substitute_macros

MAX_TURNS = 200
MAX_TURN_CHARS = 4000
PERSONA_NAME, PERSONA_LINE = 60, 300
REPLY_TOKENS = 220
LORE_CHARS = 2400          # the matched lore's share of the prompt
SCAN_TURNS = 4             # how many recent turns are searched for lore keys (a book may say fewer)


class ConsoleError(ValueError):
    pass


def persona_of(value: Any) -> Dict[str, str]:
    """{name, line}: the scratch person the NPC talks to. A name is needed."""
    p = value if isinstance(value, dict) else {}
    name = " ".join(str(p.get("name") or "").split())[:PERSONA_NAME]
    line = " ".join(str(p.get("line") or "").split())[:PERSONA_LINE]
    if not name:
        raise ConsoleError("persona.name: who is talking to them?")
    return {"name": name, "line": line}


def turns_of(value: Any) -> List[Dict[str, str]]:
    """[{role: "user"|"npc", text}], at most MAX_TURNS, the last one the persona's."""
    if not isinstance(value, list) or not value:
        raise ConsoleError("turns: at least the persona's first line")
    if len(value) > MAX_TURNS:
        raise ConsoleError(f"turns: at most {MAX_TURNS}; start a new conversation")
    out = []
    for i, t in enumerate(value):
        if not isinstance(t, dict) or t.get("role") not in ("user", "npc"):
            raise ConsoleError(f"turns[{i}].role: user or npc")
        text = str(t.get("text") or "").strip()
        if t["role"] == "npc":
            text = text[:MAX_TURN_CHARS]          # the NPC's own lines (a long greeting) are cut, not refused
        if not text or len(text) > MAX_TURN_CHARS:
            raise ConsoleError(f"turns[{i}].text: 1–{MAX_TURN_CHARS} characters")
        out.append({"role": t["role"], "text": text})
    if out[-1]["role"] != "user":
        raise ConsoleError("turns: the last one is the persona's, to be answered")
    return out


def _hits(entry, text: str) -> bool:
    def found(keys) -> bool:
        for k in keys or []:
            k = str(k or "").strip()
            if not k:
                continue
            flags = 0 if entry.case_sensitive else re.IGNORECASE
            if re.search(r"(?<!\w)" + re.escape(k) + r"(?!\w)", text, flags):
                return True
        return False
    if not found(entry.keys):
        return False
    return not entry.selective or not entry.secondary_keys or found(entry.secondary_keys)


def matching_lore(card, turns: List[Dict[str, str]]) -> list:
    """The card's lore that this conversation calls up: always-on entries, then those whose keys appear in
    the last turns, by insertion order, within LORE_CHARS."""
    book = card.character_book
    if not book:
        return []
    depth = max(1, min(int(book.scan_depth or SCAN_TURNS), SCAN_TURNS * 3))
    recent = "\n".join(t["text"] for t in turns[-depth:])
    picked = [e for e in book.entries if e.enabled and (e.content or "").strip()
              and (e.constant or _hits(e, recent))]
    picked.sort(key=lambda e: (not e.constant, e.insertion_order, -e.priority))
    out, used = [], 0
    for e in picked:
        if used + len(e.content) > LORE_CHARS:
            continue
        out.append(e)
        used += len(e.content)
    return out


def system_block(card, persona: Dict[str, str], turns: List[Dict[str, str]]) -> str:
    name = card.name or "the character"
    ext = (card.extensions or {}).get("whimsy") or {}
    sub = lambda text: substitute_macros(text or "", name, persona["name"])  # noqa: E731
    parts = [f"You are {name}, a character in a tabletop role-playing game. Stay in character and answer as "
             f"{name} only, in your own voice, briefly: a few sentences. Never speak or act for "
             f"{persona['name']}."]
    for label, text in (("Who you are", card.description), ("Personality", card.personality),
                        ("How you look", card.appearance), ("How you talk", ext.get("speech_style")),
                        ("The situation", card.scenario)):
        if str(text or "").strip():
            parts.append(f"{label}: {sub(str(text)).strip()}")
    goals = [str(g).strip() for g in ext.get("goals") or [] if str(g).strip()]
    if goals:
        parts.append("What you want: " + "; ".join(goals))
    people = card_people(card)
    if people:
        parts.append("People in your life:\n" + "\n".join(
            f"- {p['name']}" + (f" ({p['relation']})" if p["relation"] else "") + (f": {p['about']}" if p["about"] else "")
            for p in people))
    lore = matching_lore(card, turns)
    if lore:
        parts.append("What you know that matters now:\n" + "\n".join(f"- {sub(e.content).strip()}" for e in lore))
    if (card.mes_example or "").strip():
        parts.append("Examples of how you speak:\n" + sub(card.mes_example).replace("<START>", "").strip())
    you = f"You are talking with {persona['name']}" + (f": {persona['line']}" if persona["line"] else "") + "."
    parts.append(you)
    return "\n\n".join(parts)


def messages(card, persona: Dict[str, str], turns: List[Dict[str, str]], limit: int) -> tuple[list, int]:
    """(chat messages, how many old turns were dropped to fit `limit` tokens)."""
    fixed = [{"role": "system", "content": system_block(card, persona, turns)}]
    history = [{"role": "user" if t["role"] == "user" else "assistant", "content": t["text"]} for t in turns]
    kept, dropped = ctx.fit_history(fixed, history, limit, ctx.reply_reserve(REPLY_TOKENS))
    return fixed + kept, dropped


async def reply(model, card, persona: Dict[str, str], turns: List[Dict[str, str]],
                limit: Optional[int] = None) -> AsyncGenerator[Dict[str, Any], None]:
    """{"dropped": n} first, then {"text": piece} as the reply streams, then {"done": True}; or {"error"}.
    Keeps nothing."""
    from services.kobold import ModelUnreachable
    window = ctx.effective(0, limit if limit is not None else await model.context_limit())
    msgs, dropped = messages(card, persona, turns, window)
    yield {"dropped": dropped}
    try:
        async for piece in model.chat_generate_stream(msgs, {"max_tokens": REPLY_TOKENS, "temperature": 0.8,
                                                             "top_p": 0.92, "rep_pen": 1.07}):
            if piece:
                yield {"text": piece}
    except ModelUnreachable as exc:
        yield {"error": str(exc)}
        return
    except Exception as exc:  # noqa: BLE001 - the reply failed; nothing to keep anyway
        cause = exc.__cause__
        if isinstance(cause, ModelUnreachable) or "ConnectError" in repr(cause):
            yield {"error": "the model can't be reached right now"}
        else:
            yield {"error": "the reply failed; try again"}
        return
    yield {"done": True}
