"""The cast store: projects and their NPCs (N1_PLAN.md S-4, D-3 to D-6).

`CastStore` is the interface; `MemoryStore` keeps everything in this process, for unit tests;
`services.cast_pg.PgStore` is the service's, in PostgreSQL. One contract suite
(`tests/test_cast_store.py`) runs on both.

* **A project belongs to one account** (`owner`, D-2). Project calls take the owner and answer
  `NotFound` for anyone else's project. NPC calls take a project id the caller has already
  resolved with `project(owner, id)`.
* **An NPC is its card, whole** (`doc`, a V2 card's fields as a dict, D-4): whatever keys it
  holds come back unchanged and in order. The picture is not in it: a `doc["image"]` is
  dropped, and the portrait is kept beside the card (`portrait`, `set_portrait`), so a list
  never reads pictures. The card's `id` and `name` are the store's: `create` gives a new id,
  and `name` and `tags` are read from the card.
* **Saving needs the revision that was read** (D-5): `update` with another one raises `Stale`
  and changes nothing. Each update adds one. Setting the portrait alone leaves it as it is.
* **A card and its picture are one write:** `create` and `update` take the portrait too
  (`(bytes, type)`; for `update`, `None` removes it and `KEEP` leaves it), so a failure
  never leaves one without the other.
* `Unavailable` means the database can't be reached; nothing was written.
"""
from __future__ import annotations

import copy
import json
import threading
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Iterable, Optional, Protocol

NAME_MAX = 200
PORTRAIT_TYPES = ("image/png", "image/jpeg", "image/webp")


class StoreError(Exception):
    pass


class NotFound(StoreError):
    pass


class Stale(StoreError):
    """The NPC changed since it was read: `current` is its revision now."""

    def __init__(self, current: int):
        super().__init__(f"changed elsewhere (now revision {current})")
        self.current = current


class Unavailable(StoreError):
    pass


class KeepPortrait:
    """`update(..., portrait=KEEP)`: leave the stored portrait as it is."""

    def __repr__(self) -> str:
        return "KEEP"


KEEP = KeepPortrait()


@dataclass(frozen=True)
class Project:
    """npc_maker's record of a jp-auth project it holds NPCs for (N2_PLAN.md D-9). Name, members and
    roles are jp-auth's. `deleted_at` is the tombstone: that id is never served again."""
    id: str
    created_at: str
    updated_at: str
    deleted_at: str = ""


@dataclass(frozen=True)
class Npc:
    project_id: str
    id: str
    name: str
    tags: list
    doc: dict = field(repr=False)
    revision: int
    has_portrait: bool
    created_at: str
    updated_at: str
    archived_at: str = ""         # archived (N2_PLAN.md D-8): left out of lists, read-only, restorable


class Archived(StoreError):
    """An archived NPC can't be changed until it is restored."""


@dataclass(frozen=True)
class WebSession:
    """A browser's sign-in (N2_PLAN.md D-3): the jp-auth refresh token kept for it, by its id's hash."""
    id_hash: str
    account_id: str
    account_name: str
    is_admin: bool
    refresh_token: str = field(repr=False)
    created_at: str = ""
    last_used_at: str = ""


@dataclass(frozen=True)
class Template:
    """A project's portrait template (N3_PLAN.md D-3): the checked document, its revision, and whether it
    is the project's default."""
    id: str
    doc: dict
    revision: int
    is_default: bool = False
    updated_at: str = ""


@dataclass(frozen=True)
class Candidate:
    """A generated portrait waiting for the GM (N3_PLAN.md D-7): what made it, never the picture itself
    (`candidate_image`). `approved_at` is set once it became the NPC's portrait."""
    id: str
    npc_id: str
    prompt: str
    negative: str
    seed: int
    batch_index: int
    checkpoint: str
    family: str
    template_id: str
    template_revision: int
    created_by: str
    image_type: str
    created_at: str = ""
    approved_at: str = ""


CANDIDATE_FIELDS = ("prompt", "negative", "seed", "batch_index", "checkpoint", "family", "template_id",
                    "template_revision", "created_by")


SESSION_IDLE_DAYS = 30           # jp-auth's own idle limit: a session older than that can't refresh anyway


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id() -> str:
    return str(uuid.uuid4())


def name_key(name: str) -> str:
    """What search matches against: the name, case-folded, spaces collapsed."""
    return " ".join(str(name or "").casefold().split())


def clean_name(name: str, what: str = "a project") -> str:
    name = " ".join(str(name or "").replace("\x00", "").split())
    if not name:
        raise ValueError(f"{what} needs a name")
    return name[:NAME_MAX]


def card_doc(doc: dict, npc_id: str) -> dict:
    """The card as stored: a deep copy, its id set, its picture left out."""
    if not isinstance(doc, dict):
        raise ValueError("an NPC is a card: a JSON object")
    out = copy.deepcopy(doc)
    out.pop("image", None)
    out["id"] = npc_id
    out["name"] = clean_name(out.get("name"), "an NPC")
    return out


def card_tags(doc: dict) -> list:
    tags = doc.get("tags")
    if not isinstance(tags, list):
        return []
    return [str(t) for t in tags if str(t).strip()]


def matches(name: str, tags: Iterable[str], search: str, want_tags: Iterable[str]) -> bool:
    """Every search word in the name or a tag, and every wanted tag present."""
    have = set(tags)
    if any(t not in have for t in want_tags):
        return False
    hay = " ".join([name_key(name), *(name_key(t) for t in have)])
    return all(w in hay for w in name_key(search).split())


def check_portrait(data: Optional[bytes], kind: Optional[str]) -> None:
    if data is not None and kind not in PORTRAIT_TYPES:
        raise ValueError(f"a portrait is one of {', '.join(PORTRAIT_TYPES)}")


class CastStore(Protocol):
    def project(self, project_id: str) -> Optional[Project]: ...
    def ensure_project(self, project_id: str) -> Project: ...
    def delete_project_data(self, project_id: str) -> int: ...
    def npc_counts(self, project_ids: Iterable[str]) -> dict: ...
    def archive(self, project_id: str, npc_id: str) -> Npc: ...
    def restore(self, project_id: str, npc_id: str) -> Npc: ...
    def npc_count(self, project_id: str) -> int: ...
    def npcs(self, project_id: str, *, search: str = "", tags: Iterable[str] = (),
             archived: bool = False) -> list[Npc]: ...
    def npc(self, project_id: str, npc_id: str) -> Npc: ...
    def create(self, project_id: str, doc: dict, portrait: Optional[tuple] = None) -> Npc: ...
    def update(self, project_id: str, npc_id: str, doc: dict, revision: int, portrait=KEEP) -> Npc: ...
    def duplicate(self, project_id: str, npc_id: str, name: Optional[str] = None) -> Npc: ...
    def delete(self, project_id: str, npc_id: str) -> None: ...
    def portrait(self, project_id: str, npc_id: str) -> Optional[tuple[bytes, str]]: ...
    def set_portrait(self, project_id: str, npc_id: str, data: Optional[bytes],
                     kind: Optional[str] = None) -> Npc: ...
    def session_create(self, s: WebSession) -> None: ...
    def session(self, id_hash: str) -> Optional[WebSession]: ...
    def session_set_refresh(self, id_hash: str, refresh_token: str) -> None: ...
    def session_delete(self, id_hash: str) -> None: ...
    def manifest(self, project_id: str, client: str) -> Optional[dict]: ...
    def set_manifest(self, project_id: str, client: str, doc: dict) -> None: ...
    def templates(self, project_id: str) -> list[Template]: ...
    def template(self, project_id: str, template_id: str) -> Template: ...
    def put_template(self, project_id: str, template_id: str, doc: dict, revision: Optional[int]) -> Template: ...
    def delete_template(self, project_id: str, template_id: str) -> None: ...
    def set_default_template(self, project_id: str, template_id: Optional[str]) -> None: ...
    def presets(self) -> list[Template]: ...
    def preset(self, preset_id: str) -> Template: ...
    def put_preset(self, preset_id: str, doc: dict, revision: Optional[int]) -> Template: ...
    def delete_preset(self, preset_id: str) -> None: ...
    def project_default_preset(self, project_id: str) -> Optional[str]: ...
    def set_project_default_preset(self, project_id: str, preset_id: Optional[str]) -> None: ...
    def add_candidates(self, project_id: str, npc_id: str, items: list[dict]) -> list[Candidate]: ...
    def candidates(self, project_id: str, npc_id: str) -> list[Candidate]: ...
    def candidate(self, project_id: str, candidate_id: str) -> Candidate: ...
    def candidate_image(self, project_id: str, candidate_id: str) -> tuple[bytes, str]: ...
    def approve_candidate(self, project_id: str, candidate_id: str) -> Npc: ...
    def delete_candidate(self, project_id: str, candidate_id: str) -> None: ...
    def prune_candidates(self, before: str) -> int: ...
    def interview_put(self, project_id: str, interview_id: str, started_by: str, doc: dict) -> None: ...
    def interview(self, project_id: str, interview_id: str) -> Optional[dict]: ...
    def interviews(self, project_id: str) -> list[dict]: ...
    def interview_delete(self, project_id: str, interview_id: str) -> bool: ...
    def interview_source_put(self, project_id: str, interview_id: str, source_id: str, name: str,
                             text: str) -> None: ...
    def interview_source_text(self, project_id: str, interview_id: str, source_id: str) -> str: ...


def _preset_order(t: "Template"):
    """The shipped presets first (FLUX.2, then SDXL), then the rest by name."""
    from services import portrait_templates as pt
    shipped = list(pt.presets())
    return (shipped.index(t.id) if t.id in shipped else len(shipped), t.doc.get("name", "").lower(), t.id)


class MemoryStore:
    """Everything in this process. Documents go through JSON both ways, as in the database."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._projects: dict[str, Project] = {}
        self._npcs: dict[tuple[str, str], dict] = {}
        self._sessions: dict[str, WebSession] = {}
        self._manifests: dict[tuple, str] = {}
        self._interviews: dict[tuple, tuple] = {}         # (project, id) -> (started_by, doc json, updated)
        self._sources: dict[tuple, tuple] = {}            # (project, interview, id) -> (name, text)
        self._templates: dict[tuple, Template] = {}       # (project, id) -> Template, its doc as JSON text
        self._candidates: dict[tuple, dict] = {}          # (project, id) -> row, with "image"
        self._default_presets: dict[str, str] = {}        # project -> the preset it chose
        from services import portrait_templates as pt     # seeded once, as migration 0007 does
        self._presets: dict[str, Template] = {
            k: Template(k, json.dumps(pt.check(d)), 1, False, now()) for k, d in pt.presets().items()}

    # --- web sessions (D-3) -------------------------------------------------------
    def session_create(self, s: WebSession) -> None:
        with self._lock:
            self._sessions[s.id_hash] = replace(s, created_at=now(), last_used_at=now())

    def session(self, id_hash: str) -> Optional[WebSession]:
        return self._sessions.get(id_hash)

    def session_set_refresh(self, id_hash: str, refresh_token: str) -> None:
        with self._lock:
            if id_hash in self._sessions:
                self._sessions[id_hash] = replace(self._sessions[id_hash], refresh_token=refresh_token,
                                                  last_used_at=now())

    def session_delete(self, id_hash: str) -> None:
        with self._lock:
            self._sessions.pop(id_hash, None)

    # --- manifests (N2_PLAN.md D-7) ---------------------------------------------------
    def manifest(self, project_id: str, client: str) -> Optional[dict]:
        got = self._manifests.get((project_id, client))
        return json.loads(got) if got else None

    def set_manifest(self, project_id: str, client: str, doc: dict) -> None:
        with self._lock:
            self._live_project(project_id)
            self._manifests[(project_id, client)] = json.dumps(doc)

    # --- portrait templates (N3_PLAN.md D-3) ------------------------------------------
    @staticmethod
    def _tpl(t: Template) -> Template:
        return replace(t, doc=json.loads(t.doc))

    def templates(self, project_id: str) -> list[Template]:
        got = [self._tpl(t) for k, t in self._templates.items() if k[0] == project_id]
        return sorted(got, key=lambda t: (t.doc.get("name", "").lower(), t.id))

    def template(self, project_id: str, template_id: str) -> Template:
        t = self._templates.get((project_id, template_id))
        if t is None:
            raise NotFound("no such template")
        return self._tpl(t)

    def put_template(self, project_id: str, template_id: str, doc: dict, revision: Optional[int]) -> Template:
        with self._lock:
            self._live_project(project_id)
            old = self._templates.get((project_id, template_id))
            if revision is None and old is not None:
                raise Stale(old.revision)
            if revision is not None:
                if old is None:
                    raise NotFound("no such template")
                if old.revision != revision:
                    raise Stale(old.revision)
            t = Template(template_id, json.dumps(doc), (old.revision + 1) if old else 1,
                         old.is_default if old else False, now())
            self._templates[(project_id, template_id)] = t
        return self._tpl(t)

    def delete_template(self, project_id: str, template_id: str) -> None:
        with self._lock:
            if self._templates.pop((project_id, template_id), None) is None:
                raise NotFound("no such template")

    def set_default_template(self, project_id: str, template_id: Optional[str]) -> None:
        with self._lock:
            if template_id is not None and (project_id, template_id) not in self._templates:
                raise NotFound("no such template")
            for k, t in list(self._templates.items()):
                if k[0] == project_id:
                    self._templates[k] = replace(t, is_default=(k[1] == template_id))

    # --- portrait presets (PRESETS_PLAN.md D-1): app-wide -------------------------------
    def presets(self) -> list[Template]:
        return sorted((self._tpl(t) for t in self._presets.values()), key=_preset_order)

    def preset(self, preset_id: str) -> Template:
        t = self._presets.get(preset_id)
        if t is None:
            raise NotFound("no such preset")
        return self._tpl(t)

    def put_preset(self, preset_id: str, doc: dict, revision: Optional[int]) -> Template:
        with self._lock:
            old = self._presets.get(preset_id)
            if revision is None and old is not None:
                raise Stale(old.revision)
            if revision is not None:
                if old is None:
                    raise NotFound("no such preset")
                if old.revision != revision:
                    raise Stale(old.revision)
            t = Template(preset_id, json.dumps(doc), (old.revision + 1) if old else 1, False, now())
            self._presets[preset_id] = t
        return self._tpl(t)

    def delete_preset(self, preset_id: str) -> None:
        with self._lock:
            if self._presets.pop(preset_id, None) is None:
                raise NotFound("no such preset")

    def project_default_preset(self, project_id: str) -> Optional[str]:
        return self._default_presets.get(project_id)

    def set_project_default_preset(self, project_id: str, preset_id: Optional[str]) -> None:
        with self._lock:
            if preset_id is not None and preset_id not in self._presets:
                raise NotFound("no such preset")
            if preset_id is None:
                self._default_presets.pop(project_id, None)
            else:
                self._default_presets[project_id] = preset_id

    # --- portrait candidates (N3_PLAN.md D-7) -----------------------------------------
    @staticmethod
    def _cand(row: dict) -> Candidate:
        return Candidate(**{k: v for k, v in row.items() if k != "image"})

    def add_candidates(self, project_id: str, npc_id: str, items: list[dict]) -> list[Candidate]:
        for it in items:
            check_portrait(it["image"], it["image_type"])
        with self._lock:
            self._row(project_id, npc_id)
            out = []
            for it in items:
                row = {"id": new_id(), "npc_id": npc_id, **{k: it[k] for k in CANDIDATE_FIELDS},
                       "image_type": it["image_type"], "image": bytes(it["image"]), "created_at": now(),
                       "approved_at": ""}
                self._candidates[(project_id, row["id"])] = row
                out.append(self._cand(row))
        return out

    def candidates(self, project_id: str, npc_id: str) -> list[Candidate]:
        self._row(project_id, npc_id)
        got = [self._cand(c) for k, c in self._candidates.items() if k[0] == project_id and c["npc_id"] == npc_id]
        return sorted(got, key=lambda c: (c.created_at, c.batch_index), reverse=True)

    def _candidate_row(self, project_id: str, candidate_id: str) -> dict:
        row = self._candidates.get((project_id, candidate_id))
        if row is None:
            raise NotFound("no such portrait candidate")
        return row

    def candidate(self, project_id: str, candidate_id: str) -> Candidate:
        return self._cand(self._candidate_row(project_id, candidate_id))

    def candidate_image(self, project_id: str, candidate_id: str) -> tuple[bytes, str]:
        row = self._candidate_row(project_id, candidate_id)
        return row["image"], row["image_type"]

    def approve_candidate(self, project_id: str, candidate_id: str) -> Npc:
        with self._lock:
            row = self._candidate_row(project_id, candidate_id)
            npc = self._row(project_id, row["npc_id"])
            if npc.get("archived_at"):
                raise Archived("this NPC is archived: restore it to change it")
            npc.update(portrait=row["image"], portrait_type=row["image_type"], updated_at=now())
            row["approved_at"] = now()
        return self._out(npc)

    def delete_candidate(self, project_id: str, candidate_id: str) -> None:
        with self._lock:
            if self._candidates.pop((project_id, candidate_id), None) is None:
                raise NotFound("no such portrait candidate")

    def prune_candidates(self, before: str) -> int:
        with self._lock:
            gone = [k for k, c in self._candidates.items() if not c["approved_at"] and c["created_at"] < before]
            for k in gone:
                del self._candidates[k]
        return len(gone)

    def _live_project(self, project_id: str) -> None:
        p = self._projects.get(project_id)
        if p is None or p.deleted_at:
            raise NotFound("no such project")

    # --- Create with AI's interviews (N2_PLAN.md D-10) ----------------------------------
    def interview_put(self, project_id: str, interview_id: str, started_by: str, doc: dict) -> None:
        with self._lock:
            self._live_project(project_id)
            old = self._interviews.get((project_id, interview_id))
            self._interviews[(project_id, interview_id)] = (old[0] if old else started_by, json.dumps(doc), now())

    def interview(self, project_id: str, interview_id: str) -> Optional[dict]:
        got = self._interviews.get((project_id, interview_id))
        return json.loads(got[1]) if got else None

    def interviews(self, project_id: str) -> list[dict]:
        rows = sorted(((v[2], k[1], v[1]) for k, v in self._interviews.items() if k[0] == project_id), reverse=True)
        return [json.loads(doc) for _, _, doc in rows]

    def interview_delete(self, project_id: str, interview_id: str) -> bool:
        with self._lock:
            for k in [k for k in self._sources if k[:2] == (project_id, interview_id)]:
                del self._sources[k]
            return self._interviews.pop((project_id, interview_id), None) is not None

    def interview_source_put(self, project_id: str, interview_id: str, source_id: str, name: str,
                             text: str) -> None:
        with self._lock:
            if (project_id, interview_id) not in self._interviews:
                raise NotFound("no such interview")
            # as the database does: a text column can't hold NUL
            self._sources[(project_id, interview_id, source_id)] = (name.replace("\x00", ""), text.replace("\x00", ""))

    def interview_source_text(self, project_id: str, interview_id: str, source_id: str) -> str:
        got = self._sources.get((project_id, interview_id, source_id))
        return got[1] if got else ""

    # --- projects (records of jp-auth's, D-9) ----------------------------------------
    def project(self, project_id: str) -> Optional[Project]:
        return self._projects.get(project_id)

    def ensure_project(self, project_id: str) -> Project:
        """The record, made on first write. A deleted project's id stays deleted."""
        with self._lock:
            p = self._projects.get(project_id)
            if p is None:
                at = now()
                p = self._projects[project_id] = Project(project_id, at, at)
        if p.deleted_at:
            raise NotFound("no such project")
        return p

    def delete_project_data(self, project_id: str) -> int:
        """Its NPCs go, and its id becomes a tombstone. How many NPCs went."""
        with self._lock:
            gone = [k for k in self._npcs if k[0] == project_id]
            for k in gone:
                del self._npcs[k]
            for d in (self._manifests, self._interviews, self._sources, self._templates, self._candidates):
                for k in [k for k in d if k[0] == project_id]:
                    del d[k]
            at = now()
            old = self._projects.get(project_id)
            self._projects[project_id] = Project(project_id, old.created_at if old else at, at, at)
        return len(gone)

    # --- NPCs ---------------------------------------------------------------------
    def _row(self, project_id: str, npc_id: str) -> dict:
        row = self._npcs.get((project_id, npc_id))
        if row is None:
            raise NotFound("no such NPC")
        return row

    @staticmethod
    def _out(row: dict) -> Npc:
        doc = json.loads(row["doc"])
        return Npc(row["project_id"], row["id"], doc["name"], card_tags(doc), doc, row["revision"],
                   row["portrait"] is not None, row["created_at"], row["updated_at"], row.get("archived_at") or "")

    def npc_count(self, project_id: str) -> int:
        return sum(1 for k, r in self._npcs.items() if k[0] == project_id and not r.get("archived_at"))

    def npc_counts(self, project_ids: Iterable[str]) -> dict:
        return {p: self.npc_count(p) for p in project_ids}

    def npcs(self, project_id: str, *, search: str = "", tags: Iterable[str] = (),
             archived: bool = False) -> list[Npc]:
        want = [str(t) for t in tags]
        out = [self._out(r) for k, r in self._npcs.items()
               if k[0] == project_id and bool(r.get("archived_at")) == archived]
        out = [n for n in out if matches(n.name, n.tags, search, want)]
        return sorted(out, key=lambda n: (name_key(n.name), n.created_at, n.id))

    def npc(self, project_id: str, npc_id: str) -> Npc:
        return self._out(self._row(project_id, npc_id))

    def create(self, project_id: str, doc: dict, portrait: Optional[tuple] = None) -> Npc:
        data, kind = portrait or (None, None)
        check_portrait(data, kind)
        p = self._projects.get(project_id)
        if p is None or p.deleted_at:
            raise NotFound("no such project")
        npc_id, at = new_id(), now()
        row = {"project_id": project_id, "id": npc_id, "doc": json.dumps(card_doc(doc, npc_id)),
               "revision": 1, "portrait": bytes(data) if data is not None else None,
               "portrait_type": kind if data is not None else None, "created_at": at, "updated_at": at}
        with self._lock:
            self._npcs[(project_id, npc_id)] = row
        return self._out(row)

    def update(self, project_id: str, npc_id: str, doc: dict, revision: int, portrait=KEEP) -> Npc:
        stored = card_doc(doc, npc_id)
        picture = {}
        if portrait is not KEEP:
            data, kind = portrait or (None, None)
            check_portrait(data, kind)
            picture = {"portrait": bytes(data) if data is not None else None,
                       "portrait_type": kind if data is not None else None}
        with self._lock:
            row = self._row(project_id, npc_id)
            if row.get("archived_at"):
                raise Archived("this NPC is archived: restore it to change it")
            if row["revision"] != revision:
                raise Stale(row["revision"])
            row.update(doc=json.dumps(stored), revision=row["revision"] + 1, updated_at=now(), **picture)
        return self._out(row)

    def archive(self, project_id: str, npc_id: str) -> Npc:
        with self._lock:
            row = self._row(project_id, npc_id)
            if not row.get("archived_at"):
                row.update(archived_at=now(), updated_at=now())
        return self._out(row)

    def restore(self, project_id: str, npc_id: str) -> Npc:
        with self._lock:
            row = self._row(project_id, npc_id)
            if row.get("archived_at"):
                row.update(archived_at="", updated_at=now())
        return self._out(row)

    def duplicate(self, project_id: str, npc_id: str, name: Optional[str] = None) -> Npc:
        with self._lock:
            src = self._row(project_id, npc_id)
            doc = json.loads(src["doc"])
            doc["name"] = name or f"{doc['name']} (copy)"
            new, at = new_id(), now()
            row = dict(src, id=new, doc=json.dumps(card_doc(doc, new)), revision=1, created_at=at, updated_at=at,
                       archived_at="")
            self._npcs[(project_id, new)] = row
        return self._out(row)

    def delete(self, project_id: str, npc_id: str) -> None:
        with self._lock:
            self._row(project_id, npc_id)
            del self._npcs[(project_id, npc_id)]
            for k in [k for k, c in self._candidates.items() if k[0] == project_id and c["npc_id"] == npc_id]:
                del self._candidates[k]

    def portrait(self, project_id: str, npc_id: str) -> Optional[tuple[bytes, str]]:
        row = self._row(project_id, npc_id)
        return (row["portrait"], row["portrait_type"]) if row["portrait"] is not None else None

    def set_portrait(self, project_id: str, npc_id: str, data: Optional[bytes],
                     kind: Optional[str] = None) -> Npc:
        check_portrait(data, kind)
        with self._lock:
            row = self._row(project_id, npc_id)
            if row.get("archived_at"):
                raise Archived("this NPC is archived: restore it to change it")
            row.update(portrait=bytes(data) if data is not None else None,
                       portrait_type=kind if data is not None else None, updated_at=now())
        return self._out(row)
