"""npc_maker's data model.

Character cards follow the Character Card V2/V3 spec (the SillyTavern / Chub
ecosystem) so cards can be imported/exported losslessly. See services/card_io.py
for the PNG-embedded (tEXt `chara` / `ccv3`) import + export. Fields Whimsy added
(appearance, pronouns, power and social context, lore visibility) stay, so a card
moves between npc_maker, Whimsy and narrative_engine without losing them.
"""
from __future__ import annotations

from pydantic import BaseModel, Field, field_validator, model_validator
from typing import Any, Dict, List, Literal, Optional
import uuid
from datetime import datetime


def _uid() -> str:
    return str(uuid.uuid4())


def _now() -> str:
    return datetime.now().isoformat()


class AppSettings(BaseModel):
    """Per-user app settings. Pydantic ignores unknown keys, so a settings file written
    by Whimsy (memory, recall, voice options) keeps loading."""
    # The pytincture page's colourway (Ember's palette): bone|ember|moss|dusk|harbor.
    # Per account rather than per browser, so it follows you; the old page ignores it.
    ui_theme: str = "bone"
    # The project the Cast shows (N1_PLAN.md S-5): the one used last, per account.
    last_project: str = ""


# ---------------------------------------------------------------------------
# Auth / users (login + per-user isolated libraries)
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Character Card V2/V3
# ---------------------------------------------------------------------------
# Who may see a lore entry by default (RPG_PLAN.md D5), least to most hidden.
LORE_VISIBILITY = ("public", "family", "restricted", "narrator", "undiscovered")


class LorebookEntry(BaseModel):
    """A character_book / world-info entry. Injected when a key matches recent chat."""
    keys: List[str] = []                 # trigger words
    content: str = ""                    # text injected into the prompt
    enabled: bool = True
    insertion_order: int = 100
    case_sensitive: bool = False
    name: str = ""
    priority: int = 10
    selective: bool = False              # requires a secondary key too
    secondary_keys: List[str] = []
    constant: bool = False               # always injected, no key needed
    position: str = "before_char"        # before_char | after_char
    min_stage: str = ""                  # gate: only injected at/above this relationship stage ("" = always)
    comment: str = ""
    # RPG campaigns (RPG_PLAN.md phase 3, D5). Not part of the V2 spec: card_io keeps them in
    # the entry's extensions.whimsy on export. `visibility` is the default; who may know an
    # entry is decided by CharacterKnowledge records, never by this label alone.
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    tags: List[str] = []
    visibility: str = "public"           # public | family | restricted | narrator | undiscovered
    access: List[str] = []               # card ids that know it from the start
    # Phase 7: what another app wrote on the entry that Whimsy doesn't use, kept so it goes
    # back out on export: the source's own `extensions`, plus its unmapped top-level keys
    # under "_card" (a V2/V3 character_book) or "_st" (a SillyTavern World Info file).
    extensions: Dict[str, Any] = {}

    @field_validator("visibility", mode="before")
    @classmethod
    def _known_visibility(cls, v: Any) -> str:
        # An unknown label must not widen access: it reads as narrator-only.
        v = str(v or "public").strip().lower()
        return v if v in LORE_VISIBILITY else "narrator"


class CharacterBook(BaseModel):
    name: str = ""
    description: str = ""
    scan_depth: int = 4                  # how many recent messages to scan for keys
    token_budget: int = 512
    recursive_scanning: bool = False
    entries: List[LorebookEntry] = []
    extensions: Dict[str, Any] = {}


class CharacterCard(BaseModel):
    """Character Card V2/V3 `data` object, plus local storage fields.

    Unknown keys are ignored (pydantic's default), so cards saved by the app before
    voice, the 3D avatar and assistant mode moved to companion-assistant (tts_voice,
    vrm, chat_mode, wake_word, …), or before expression sprites were removed
    (expressions, expr_*, portrait_source), still load; they lose those keys on the
    next save."""
    # --- local storage (not part of the card spec) ---
    id: str = Field(default_factory=_uid)
    image: Optional[str] = None          # base64 PNG portrait (the card art)
    appearance: str = ""                 # how they look, in a line or two
    power_dynamic: float = 0.0           # -100 ({{user}} holds power) .. +100 (character holds power); |value| = caution
    social_acceptance: float = 50.0      # 0 taboo/stigmatized .. 100 fully accepted (default context)
    created_at: str = Field(default_factory=_now)
    updated_at: str = Field(default_factory=_now)

    # --- Character Card V2 spec fields ---
    name: str = "Companion"
    description: str = ""                 # persistent character definition
    personality: str = ""                # short personality summary
    scenario: str = ""                   # current situation / setting
    first_mes: str = ""                  # opening greeting
    mes_example: str = ""                 # example dialogue (<START> blocks)
    creator_notes: str = ""
    system_prompt: str = ""              # overrides default system prompt if set
    # Pronouns used when the app writes ABOUT the character — the relationship
    # descriptor and boundary note. "she/her" | "he/him" | "they/them", or a custom
    # "subject/object/possessive". Blank keeps she/her, which is what every card
    # written before this field existed was silently getting.
    pronouns: str = ""
    post_history_instructions: str = ""  # injected after chat history (jailbreak/UJB)
    alternate_greetings: List[str] = []
    tags: List[str] = []
    creator: str = ""
    character_version: str = ""
    character_book: Optional[CharacterBook] = None
    extensions: Dict[str, Any] = {}

    # --- V3 additions ---
    nickname: str = ""
    group_only_greetings: List[str] = []

    @model_validator(mode="before")
    @classmethod
    def _sprite_portrait(cls, data: Any) -> Any:
        """Expression sprites are gone (2026-11-16). A card whose picture was a sprite
        keeps it: the sprite it showed becomes its portrait, then the sprites
        (`expressions`, `expr_*`, `portrait_source`, `portrait_sprite`) are dropped
        like any unknown key, on the next save.

        The sprite it showed: the one picked as its profile picture
        (`portrait_source: "sprite"`, which hid any upload), else, with no upload,
        the neutral one, else any."""
        if not isinstance(data, dict):
            return data
        sprites = data.get("expressions")
        if not isinstance(sprites, dict) or not sprites:
            return data
        picked = sprites.get(data.get("portrait_sprite") or "neutral") or sprites.get("neutral")
        if data.get("portrait_source") == "sprite" and picked:
            return {**data, "image": picked}
        if not data.get("image"):
            return {**data, "image": picked or next(iter(sprites.values()), None)}
        return data



def _one_of(allowed: tuple, default: str):
    def check(cls, v: Any) -> str:
        v = str(v or default).strip().lower()
        if v not in allowed:
            raise ValueError(f"must be one of {', '.join(allowed)}")
        return v
    return classmethod(check)


ASPECT_STATUSES = ("open", "yours", "ai", "source", "skipped")
BASES = ("original", "established", "altered")
INTERVIEW_STATUSES = ("asking", "offered", "generated", "imported")


class Aspect(BaseModel):
    """One thing a creator asks about. `shape`: text, a list of short items, or one of
    `choices`. Required aspects are asked first; optional ones only when the user goes deeper."""
    key: str
    label: str
    hint: str = ""                       # what to find out, for every prompt and the page
    aim: str = ""                        # what makes a good one: only where the AI has ideas (asking, deciding)
    required: bool = True
    shape: str = "text"
    choices: List[str] = []
    max_chars: int = 600                 # per text value, or per list item
    max_items: int = 12
    invent: bool = True                  # Generate may fill it when still open; False: only answers, sources,
                                         # or the user's own "You decide" on it


class AspectState(BaseModel):
    """Where an aspect stands: open, answered by the user (yours), filled by the AI (ai),
    taken from the sources (source) or skipped. `value` follows the aspect's shape."""
    status: str = "open"
    value: Any = None
    note: str = ""                       # e.g. which source it came from

    _status = field_validator("status", mode="before")(_one_of(ASPECT_STATUSES, "open"))


class InterviewTurn(BaseModel):
    role: str                            # "ai" | "you"
    text: str
    options: List[str] = []              # suggested answers (an AI question)
    aspect: str = ""                     # the aspect a question is about
    at: str = Field(default_factory=_now)


class InterviewSource(BaseModel):
    """A document the user gave the AI to consider. Its text is kept beside the interview
    (creators/<id>/sources/<source id>.txt); `notes` is the digest: aspect key -> what it says."""
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:10])
    name: str
    chars: int = 0
    notes: Dict[str, List[str]] = {}
    digested: bool = False
    error: str = ""


class BasisIn(BaseModel):
    """What a character is based on (CHARACTER_BASIS_PLAN.md S-2), as a request gives it."""
    basis: Literal["original", "established", "altered"] = Field(
        "original", description="original: the GM's own idea. established: a character from a book, film or game. "
                                "altered: an alternate version of one")
    work: str = Field("", max_length=200, description="The work they come from; needed unless original")
    moment: str = Field("", max_length=200, description="Optional: the point in the story, e.g. just after Patternfall. "
                                                        "Not used for original")
    changes: str = Field("", max_length=1000, description="Optional: what is different about an altered one")


class Interview(BaseModel):
    """One Create with AI interview (#62). Stored in data/u/<uid>/creators/<id>.json."""
    schema_version: int = 1
    id: str = Field(default_factory=_uid)
    kind: str
    title: str = ""
    status: str = "asking"
    aspects: Dict[str, AspectState] = {}
    turns: List[InterviewTurn] = []
    sources: List[InterviewSource] = []
    current: str = ""                    # the aspect the last question was about
    deeper: bool = False                 # the user chose to go through the optional aspects
    result: Dict[str, Any] = {}          # generate: files + dry-run report; import: what was made
    # Where it belongs (#63): {"world_id", "about"}. `about` (the world's rules, cast and lore
    # titles) goes into every prompt, so a character can be made to fit the world.
    context: Dict[str, Any] = {}
    # What the character is based on (CHARACTER_BASIS_PLAN.md). One stored before this is original.
    basis: str = "original"
    work: str = ""
    moment: str = ""
    changes: str = ""
    # A step still running in the background ("Reading amber.txt"); "" when idle. The page
    # shows it and checks back, so a step outlives a dropped stream (2026-11-12).
    working: str = ""
    created_at: str = Field(default_factory=_now)
    updated_at: str = Field(default_factory=_now)

    _status = field_validator("status", mode="before")(_one_of(INTERVIEW_STATUSES, "asking"))

    @field_validator("basis", mode="before")
    @classmethod
    def _basis(cls, v: Any) -> str:
        return v if v in BASES else "original"


class InterviewStart(BasisIn):
    kind: str
    title: str = ""
    world_id: str = ""                   # make it for this world (its cast and lore are known)


class InterviewAnswer(BaseModel):
    """An answer to the current question. `action`: answer (the text), decide (You decide),
    skip, deeper (go through the optional aspects), or generate (stop asking)."""
    text: str = ""
    action: str = "answer"


class InterviewEdit(BaseModel):
    """A hand edit of one aspect's value from the draft panel; it becomes the user's own."""
    value: Any = None


class InterviewSourceUpload(BaseModel):
    name: str
    data_b64: str                        # the file's bytes, base64
