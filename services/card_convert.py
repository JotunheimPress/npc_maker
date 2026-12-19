"""Import a character file in any format (#26): the model rewrites it as a Whimsy card.

A standard card (V2/V3, or the older Pygmalion/W++ ``char_name`` / ``char_persona`` file)
never comes here: ``standard_spec`` recognises it and ``card_io`` imports it as before.
Anything else (another JSON shape, plain text, Markdown) goes in two parts:

* **Code copies what has a clear structure, word for word**: a first message, alternate
  greetings, example exchanges (a list of user/character pairs), and lists of people (the
  card's People, #28), places or things (one lore entry each). On the probe the
  model merged or dropped these (Hermione's five relationships became two entries; Wren's
  40 world entries became 8), and invented example dialogue for files that had none.
* **The model writes the free-form fields** from the rest: description, personality,
  appearance, scenario, writing reminder, tags, pronouns, and a first message or lore only
  when code found none. It is told to use only what the file says.

Software settings in the file (avatar, TTS, memory, ids, versions) are dropped. The
result is a CharacterCard that is NOT saved here: the Studio opens it as a draft.
"""
from __future__ import annotations

import json
import re
from typing import Any

from models.schema import CharacterBook, CharacterCard, LorebookEntry
from services.card_text import lore_keys

MAX_SOURCE_CHARS = 24000         # sent to the model, after the structured parts come out
KEEP_LIST_CHARS = 1500           # a people list this small also stays in the model's copy
MAX_ANSWER_TOKENS = 3000
# Compared after _norm (lower case, no spaces, underscores or dashes).
DROP_ALWAYS = {"schemaversion", "specversion", "version", "id", "uuid", "createdat",
               "updatedat", "created", "updated", "modelpath"}
DROP_IF_OBJECT = {"avatar", "tts", "memory", "voicesettings", "settings", "metadata", "app",
                  "expressionmapping", "live2d", "vrm", "image", "images"}
FIRST_KEYS = {"firstmessage", "firstmes", "greeting", "chargreeting", "openingmessage",
              "opening", "intro", "introduction", "firstline"}
PHRASE_KEYS = {"examplephrases", "catchphrases", "phrases", "quotes", "sayings", "samplelines",
               "signaturelines", "typicallines"}
ALT_KEYS = {"alternategreetings", "greetings", "altgreetings"}
USER_KEYS = {"user", "you", "input", "prompt", "question", "{{user}}", "human"}
CHAR_KEYS = {"character", "char", "response", "reply", "assistant", "output", "answer",
             "{{char}}", "bot", "ai"}
NAME_KEYS = ("name", "title", "who", "character", "place")
SKIP_IN_ENTRY = {"type", "kind", "id", "category", "tags"}
PEOPLE_LISTS = {"relationships", "relations", "people", "characters", "npcs", "cast", "family",
                "friends", "companions", "contacts", "sidecharacters", "crew", "acquaintances"}
PEOPLE_TYPES = {"person", "character", "npc", "people"}
PRONOUNS = ("she/her", "he/him", "they/them", "it/its")
REPLY_LENGTHS = ("", "short", "paragraph", "two", "passage")


class ConvertError(ValueError):
    """The file could not be turned into a card; the message says why, for the person."""


def _norm(key: str) -> str:
    return re.sub(r"[\s_\-]", "", str(key)).lower()


# ---------------------------------------------------------------------------
# Standard cards: no model
# ---------------------------------------------------------------------------
_CARD_TEXT = ("description", "personality", "scenario", "first_mes", "mes_example")


def standard_spec(obj: Any) -> dict | None:
    """The card spec to import as before, or None when the file needs converting."""
    if not isinstance(obj, dict):
        return None
    data = obj.get("data") if obj.get("spec") in ("chara_card_v2", "chara_card_v3") else obj
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("name"), str) and data["name"].strip() \
            and any(isinstance(data.get(k), str) and data[k].strip() for k in ("description", "first_mes")) \
            and all(isinstance(data.get(k, ""), str) for k in _CARD_TEXT):
        return obj
    if isinstance(data.get("char_name"), str) and isinstance(data.get("char_persona", ""), str):
        # Pygmalion / old TavernAI, W++ personas included: the fields map one to one.
        return {"name": data["char_name"], "description": data.get("char_persona", ""),
                "scenario": data.get("world_scenario", "") or "",
                "first_mes": data.get("char_greeting", "") or "",
                "mes_example": data.get("example_dialogue", "") or ""}
    return None


# ---------------------------------------------------------------------------
# What code copies word for word
# ---------------------------------------------------------------------------
def _example_pair(d: Any) -> tuple[str, str] | None:
    if not isinstance(d, dict):
        return None
    u = next((v for k, v in d.items() if _norm(k) in USER_KEYS and isinstance(v, str)), None)
    c = next((v for k, v in d.items() if _norm(k) in CHAR_KEYS and isinstance(v, str)), None)
    return (u.strip(), c.strip()) if u and c else None


def _entry_name(d: dict) -> str:
    for k in NAME_KEYS:
        v = d.get(k)
        if isinstance(v, str) and 0 < len(v.strip()) <= 60:
            return " ".join(v.split())
    return ""


def _is_entry_list(v: Any) -> bool:
    """A list of named things: every item an object with a name and some text."""
    return (isinstance(v, list) and v and all(isinstance(d, dict) for d in v)
            and all(_entry_name(d) for d in v)
            and all(any(isinstance(x, str) and x.strip() for k, x in d.items()
                        if k not in NAME_KEYS and k not in SKIP_IN_ENTRY) for d in v)
            and not all(_example_pair(d) for d in v))


RELATION_KEYS = ("relationship", "relation", "role", "relationship_to_char", "connection")


def _entry(d: dict, list_key: str = ""):
    """("person", {name, relation, about}) for someone in their life (People, #28), else
    ("lore", LorebookEntry) for a place or thing."""
    name = _entry_name(d)
    kind = str(d.get("type") or d.get("kind") or "").lower()
    person = kind in PEOPLE_TYPES or (not kind and _norm(list_key) in PEOPLE_LISTS)
    if person:
        relation = next((" ".join(d[k].split()) for k in RELATION_KEYS
                         if isinstance(d.get(k), str) and d[k].strip()), "")
        about = "; ".join(" ".join(x.split()) for k, x in d.items()
                          if k not in NAME_KEYS and k not in SKIP_IN_ENTRY and k not in RELATION_KEYS
                          and isinstance(x, str) and x.strip())
        if not relation and not about:
            about = ""
        return "person", {"name": name, "relation": relation, "about": about}
    bits = [" ".join(x.split()) for k, x in d.items()
            if k not in NAME_KEYS and k not in SKIP_IN_ENTRY and isinstance(x, str) and x.strip()]
    text = "; ".join(bits)
    content = text if text.lower().startswith(name.lower()) else f"{name}: {text}"
    return "lore", LorebookEntry(keys=lore_keys(name, False), content=content, name=name)


class Extracted:
    def __init__(self) -> None:
        self.first_mes = ""
        self.alternates: list[str] = []
        self.examples: list[tuple[str, str]] = []
        self.lore: list[LorebookEntry] = []
        self.people: list[dict] = []              # People (#28)
        self.list_names: list[str] = []
        self.phrases: list[str] = []


def extract(obj: Any) -> tuple[Any, Extracted]:
    """(what the model sees, what code keeps). Walks the whole file."""
    ex = Extracted()

    def walk(v: Any, top: bool = False) -> Any:
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                n = _norm(k)
                if (top and n in DROP_ALWAYS) or (n in DROP_IF_OBJECT and not isinstance(x, str)):
                    continue
                if n in FIRST_KEYS and isinstance(x, str) and len(x.strip()) >= 20 and not ex.first_mes:
                    ex.first_mes = x.strip()
                    out[k] = "(kept as the first message)"
                    continue
                if n in PHRASE_KEYS and isinstance(x, list) and all(isinstance(g, str) for g in x):
                    ex.phrases += [" ".join(g.split()) for g in x if g.strip()]
                    out[k] = "(kept as lines the character might say)"
                    continue
                if n in ALT_KEYS and isinstance(x, list) and all(isinstance(g, str) for g in x):
                    ex.alternates += [g.strip() for g in x if g.strip()]
                    continue
                if isinstance(x, list) and x and all(_example_pair(d) for d in x):
                    ex.examples += [_example_pair(d) for d in x]
                    out[k] = f"({len(x)} example exchanges, kept as they are)"
                    continue
                if _is_entry_list(x):
                    names = []
                    for kind, e in (_entry(d, k) for d in x):
                        if kind == "person":
                            ex.people.append(e)
                            names.append(e["name"])
                        else:
                            ex.lore.append(e)
                            names.append(e.name)
                    ex.list_names += names
                    small = len(json.dumps(x)) <= KEEP_LIST_CHARS
                    out[k] = x if small else (f"({len(x)} entries kept as they are: "
                                              + ", ".join(names) + ")")
                    continue
                out[k] = walk(x)
            return out
        if isinstance(v, list):
            return [walk(x) for x in v]
        return v

    return walk(obj, top=True), ex


# ---------------------------------------------------------------------------
# The model's part
# ---------------------------------------------------------------------------
def build_prompt(source: str, ex: Extracted) -> str:
    rich = len(source) > 3000
    fields = [
        '"name": the character\'s name.',
        '"pronouns": "she/her", "he/him", "they/them", or "" if the source does not say.',
        ('"description": the core definition in third person prose, '
         + ("250-450 words: keep their background and history, likes and dislikes, fears and "
            "insecurities, habits and mannerisms, how they speak, and how they act in "
            "friendship, conflict and romance. "
            if rich else "100-250 words: who they are, background, situation, how they relate to others. ")
         + 'Use {{char}} for the character and {{user}} for the user.'),
        '"tagline": one short line (under 12 words) that sums them up, for their card.',
        '"personality": one or two sentences: temperament, values, flaws.',
        '"appearance": one line describing their look as a visual prompt (hair, eyes, build, '
        'clothing). No names of real people or actors.',
        '"scenario": two or three sentences: where and when the story opens, and how {{char}} '
        'and {{user}} know each other.',
    ]
    if not ex.first_mes:
        fields.append('"first_mes": the opening message. If the source has one, copy it word for '
                      'word. If not, write one from {{char}} to {{user}} that fits the scenario: a '
                      'short *action* in asterisks and something said in "double quotes", 40-90 words.')
    if not ex.examples:
        fields.append('"mes_example": example dialogue copied word for word from the source, each '
                      'exchange a block starting with <START>, lines "{{user}}: ..." and "{{char}}: '
                      '...". If the source has no example dialogue, an empty string: never invent it.')
    fields += [
        '"writing_reminder": style guidance kept beside every reply, from the source\'s speech, '
        'behaviour and "avoid" rules: two to six short sentences, under 100 words. Keep every rule about how to act '
        'toward {{user}} (for example not agreeing automatically, letting the relationship grow '
        'slowly, never writing {{user}}\'s actions or words).',
        '"reply_length": "short", "paragraph", "two" or "passage" only if the source asks for a '
        'reply length (short and punchy -> "short"); otherwise "".',
        '"tags": up to five short lowercase tags.',
    ]
    if not (ex.lore or ex.people):
        fields.append('"people": a list of {"name": ..., "relation": "who they are to {{char}}, a few '
                      'words", "about": "one sentence about them"}: ONE entry per other person the '
                      'source mentions (family, friends, crew, rivals). An empty list if there are none.')
        fields.append('"lore": a list of {"keys": [names or words that bring it up], "content": '
                      '"one short self-contained fact that names its subject"}: ONE entry per place, '
                      'thing or group the source mentions (not people: they go in "people"), never '
                      'several in one. An empty list if there are none.')
    keys = ", ".join(f.split(":")[0] for f in fields)
    return (
        "Below is a character definition in some format. Rewrite it as a roleplay character "
        "card for the app Whimsy.\n\n"
        f"Reply with ONE JSON object (valid JSON, double quotes, no comments) with exactly the "
        f"keys {keys}:\n- " + "\n- ".join(fields) + "\n\n"
        "Use only what the source says: never add backstory, events, people, places or dialogue "
        "that are not in it (the first message, when there is none, is the one exception). Drop "
        "software settings (avatars, voices, ids). Anything marked as kept is handled separately.\n\n"
        "Source:\n" + source
    )


def parse_answer(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        raise ValueError("no JSON object in the answer")
    raw = m.group(0)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return json.loads(re.sub(r",\s*([}\]])", r"\1", raw))    # trailing commas


# ---------------------------------------------------------------------------
# Clean-up and assembly
# ---------------------------------------------------------------------------
def _text(v: Any, limit: int) -> str:
    if isinstance(v, list):
        v = " ".join(str(x) for x in v)
    t = str(v or "").strip()
    t = re.sub(r"\b[Tt]he user\b", "{{user}}", t)
    return t[:limit].strip()


def clean_examples(text: str) -> str:
    """<START> blocks only: a stray <END> (the probe's model added one) and blank noise go."""
    t = re.sub(r"<\s*/?\s*END\s*>", "", str(text or ""), flags=re.I).strip()
    if not t:
        return ""
    blocks = [b.strip() for b in re.split(r"<\s*START\s*>", t, flags=re.I) if b.strip()]
    return "\n".join(f"<START>\n{b}" for b in blocks)


def examples_text(pairs: list[tuple[str, str]]) -> str:
    return "\n".join(f"<START>\n{{{{user}}}}: {u}\n{{{{char}}}}: {c}" for u, c in pairs)


_SENT = re.compile(r"(?<=[.!?])\s+")


def drop_repeats(text: str, other: str) -> str:
    """`text` without the sentences `other` already has (the probe's plain-text card got
    its whole description again as the scenario)."""
    seen = {" ".join(x.split()).lower() for x in _SENT.split(other or "") if len(x.split()) >= 4}
    kept = [x for x in _SENT.split(text or "") if " ".join(x.split()).lower() not in seen]
    return " ".join(kept).strip()


def _pronouns(v: Any) -> str:
    p = re.sub(r"\s", "", str(v or "")).lower()
    return p if p in PRONOUNS else ""


def _lore_from_model(items: Any) -> list[LorebookEntry]:
    out = []
    for e in items if isinstance(items, list) else []:
        if not isinstance(e, dict) or not str(e.get("content") or "").strip():
            continue
        keys = e.get("keys") if isinstance(e.get("keys"), list) else []
        out.append(LorebookEntry(keys=[str(k).strip() for k in keys if str(k).strip()][:6],
                                 content=_text(e["content"], 600)))
    return out


def assemble(d: dict, ex: Extracted, fallback_name: str = "") -> CharacterCard:
    name = _text(d.get("name"), 80) or fallback_name
    if not name:
        raise ConvertError("the model could not find the character's name")
    pronouns = _pronouns(d.get("pronouns"))
    structured = bool(ex.lore or ex.people)
    lore = ex.lore if structured else _lore_from_model(d.get("lore"))
    people = ex.people if structured else d.get("people")
    from services.card_text import clean_people
    people = clean_people(people if isinstance(people, list) else [])
    length = str(d.get("reply_length") or "")
    writing = {"reply_length": length if length in REPLY_LENGTHS else "", "start_style": "chat"}
    description = _text(d.get("description"), 6000)
    if ex.phrases:
        description += ("\n\nThings {{char}} might say: "
                        + " ".join(f'"{p.strip(chr(34))}"' for p in ex.phrases[:12]))
    return CharacterCard(
        name=name,
        pronouns="" if pronouns == "she/her" else pronouns,      # blank already means she/her
        description=description,
        personality=_text(d.get("personality"), 800),
        creator_notes=_text(d.get("tagline"), 140),             # the Studio's "Tagline"
        appearance=_text(d.get("appearance"), 500),
        scenario=drop_repeats(_text(d.get("scenario"), 1500), description),
        first_mes=ex.first_mes or _text(d.get("first_mes"), 4000),
        alternate_greetings=ex.alternates,
        mes_example=examples_text(ex.examples) if ex.examples else clean_examples(d.get("mes_example")),
        post_history_instructions=_text(d.get("writing_reminder"), 1500),
        tags=[str(t).strip().lower()[:30] for t in (d.get("tags") or []) if str(t).strip()][:6]
        if isinstance(d.get("tags"), list) else [],
        character_book=CharacterBook(name=name, entries=lore) if lore else None,
        extensions={"whimsy": {"writing": writing, **({"people": people} if people else {})}},
    )


def _guess_name(obj: Any) -> str:
    """A name the file states plainly, if the model's answer has none."""
    if isinstance(obj, dict):
        for k in ("name", "char_name"):
            if isinstance(obj.get(k), str) and obj[k].strip():
                return obj[k].strip()
        for v in obj.values():
            if isinstance(v, dict) and isinstance(v.get("name"), str) and v["name"].strip():
                return v["name"].strip()
    return ""


def prepare(raw: str) -> tuple[str, Extracted, Any]:
    """(the model's copy of the file, what code keeps, the parsed file or None)."""
    raw = (raw or "").strip()
    if not raw:
        raise ConvertError("the file is empty")
    try:
        obj = json.loads(raw)
    except ValueError:
        obj = None                                     # plain text or Markdown
    if obj is not None:
        shown, ex = extract(obj)
        source = json.dumps(shown, indent=1, ensure_ascii=False)
    else:
        ex, source = Extracted(), raw
    if len(source) > MAX_SOURCE_CHARS:
        raise ConvertError(f"the file is too long to convert ({len(source):,} characters to read; "
                           f"the limit is {MAX_SOURCE_CHARS:,})")
    return source, ex, obj


async def convert(kobold, raw: str, filename: str = "") -> CharacterCard:
    """Turn a non-standard character file into an unsaved card. Raises ConvertError."""
    source, ex, obj = prepare(raw)
    prompt = build_prompt(source, ex)
    params = {"max_length": MAX_ANSWER_TOKENS, "temperature": 0.3, "top_p": 0.9, "rep_pen": 1.03}
    answer = ""
    for attempt in range(2):
        answer = await kobold.generate_answer(
            prompt if attempt == 0 else prompt + "\n\nAnswer with the JSON object only.", params)
        try:
            d = parse_answer(answer)
            break
        except ValueError:
            continue
    else:
        raise ConvertError("the model's answer was not a card (twice); try again")
    card = assemble(d, ex, _guess_name(obj))
    card.extensions["whimsy"]["import_source"] = {"file": filename[:200], "text": raw[:65536]}
    return card
