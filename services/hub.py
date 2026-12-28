"""Content hubs (jp-parent docs/spec-content-hub.md S-6): portrait styles and characters added from one, a style
made into an item for one, and the folder on this machine that admins publish to.

The file format and its checks are `bifrost.hub`. The hubs come from HUB_SOURCES, never from a page (D-15); the
first folder among them is the one that can be published to (`shelf`). What is added is the project's own copy:

    a style       its document's `hub`: {id, version, source}, and once published {"published": {id, version, of}}.
                  Kept here, beside the template and never in it (main._template_view)
    a character   the card's `extensions.hub`: {id, version, source}, which narrative_engine reads (D-42)

A style that is added never becomes the default (D-2). Hub files are untrusted: only what `clean_card` names gets in.
Everything here is synchronous; from an async handler, run it in a thread.
"""
from __future__ import annotations

import logging
import os
import threading
import uuid
from typing import Any, Callable, Dict, Iterator, List, Optional

from bifrost.hub import Folder, Hub, HubError, Item, Listed, Manifest, mint, read, sources_from, write

from services import cast_store
from services import portrait_templates as pt
from services.cast_store import CastStore, Npc, Template

log = logging.getLogger("pantheon.hub")
KINDS = ("style", "character")            # what npc_maker adds (D-17)
KEY = "hub"
NE = "narrative_engine"                   # its copy of a character, in the card's extensions
TAKEN = ("keep", "beside", "replace")
PICKS_MAX = 200

_HUB: Optional[Hub] = None
_LOCK = threading.Lock()


def hub() -> Hub:
    """The hubs in HUB_SOURCES, kept so an address isn't asked again at every page. HubError for a mistake in it."""
    global _HUB
    with _LOCK:
        if _HUB is None:
            _HUB = Hub(sources_from(os.environ.get("HUB_SOURCES")))
        return _HUB


def shelf(h: Hub) -> Folder:
    for s in h.sources:
        if isinstance(s, Folder):
            return s
    raise HubError("unavailable", "there is no hub here to publish to: HUB_SOURCES names no folder")


# ---- looking ----------------------------------------------------------------------------
def about(x: Listed) -> Dict[str, Any]:
    d = x.manifest.to_dict()
    for k in ("format", "format_version", "content"):
        d.pop(k)
    return {"source": x.source, **d}


def listing(h: Hub, kinds: List[str]) -> Dict[str, Any]:
    got = h.list()
    return {"items": [about(x) for x in got.items if not kinds or x.manifest.kind in kinds],
            "problems": [{"source": p.source, "detail": p.detail} for p in got.problems]}


def _dict(v: Any) -> Dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _mark(v: Any) -> Dict[str, Any]:
    """An {id, version, source} mark, or {}."""
    v = _dict(v)
    return v if isinstance(v.get("id"), str) and type(v.get("version")) is int else {}


def _ids(n: Npc) -> set:
    """The hub ids an NPC goes by: from a hub here or in narrative_engine, or as its author published it there."""
    ext = _dict(n.doc.get("extensions"))
    theirs = _dict(_dict(_dict(_dict(ext.get(NE)).get("template")).get("extra")).get(KEY))
    return {m["id"] for m in (_mark(ext.get(KEY)), _mark(theirs), _mark(theirs.get("published"))) if m}


def _someones(n: Npc) -> bool:
    """One of the characters an app keeps for one person in a project it shares (D-18): not ours to match."""
    ne = _dict(_dict(_dict(n.doc.get("extensions")).get(NE)).get("template"))
    return bool(_dict(ne.get("extra")).get("mythwarden"))


def _name(text: str) -> str:
    return " ".join(str(text).lower().split())


def here(x: Listed, npcs: List[Npc], own: List[Template]) -> Optional[Dict[str, Any]]:
    """What the project has of an item already: {"id", "name", "by": "id" | "name", "version"}, or None. A name
    alone counts for a character only: two styles may well be called the same."""
    m = x.manifest
    if m.kind == "style":
        mine = [(t, _mark(t.doc.get(KEY))) for t in own]
        found = [(t, h) for t, h in mine if h and (h["id"], h.get("source")) == (m.id, x.source)]
        if not found:
            return None
        t, h = max(found, key=lambda f: f[1]["version"])
        return {"id": t.id, "name": t.doc.get("name", ""), "by": "id", "version": h["version"]}
    npcs = [n for n in npcs if not _someones(n)]
    n = next((n for n in npcs if m.id in _ids(n)), None)
    if n is not None:
        mark = _mark(_dict(n.doc.get("extensions")).get(KEY))
        return {"id": n.id, "name": n.name, "by": "id", "version": mark["version"] if mark.get("id") == m.id else None}
    n = next((n for n in npcs if _name(n.name) == _name(m.name)), None)
    return {"id": n.id, "name": n.name, "by": "name", "version": None} if n is not None else None


# ---- a character's card --------------------------------------------------------------------
# What a card may bring, as narrative_engine's hub_out.clean_card has it. Anything else in a file stays out.
_CARD = {"name": str, "description": str, "personality": str, "mes_example": str, "first_mes": str, "pronouns": str,
         "scenario": str, "system_prompt": str, "post_history_instructions": str, "alternate_greetings": list,
         "tags": list, "creator": str, "creator_notes": str, "character_version": str, "nickname": str,
         "group_only_greetings": list, "appearance": str, "power_dynamic": (int, float),
         "social_acceptance": (int, float), "character_book": dict}
_SETTINGS = {"people", "writing", "scene_beats", "starters", "look", "appearance", "pronouns", "aliases", "role",
             "speech_style", "goals", "secret_ids", "groups", "agency", "relationships"}
_ENTRY = {"id", "keys", "content", "enabled", "insertion_order", "case_sensitive", "name", "priority", "selective",
          "secondary_keys", "constant", "position", "min_stage", "comment", "tags", "visibility", "access"}


def clean_card(content: Dict[str, Any]) -> Dict[str, Any]:
    card = {k: v for k, v in content.items() if k in _CARD and isinstance(v, _CARD[k]) and not isinstance(v, bool)}
    settings = _dict(_dict(content.get("extensions")).get("whimsy"))
    card["extensions"] = {"whimsy": {k: v for k, v in settings.items() if k in _SETTINGS}}
    if "character_book" in card:
        entries = card["character_book"].get("entries")
        card["character_book"] = {"entries": [{k: v for k, v in e.items() if k in _ENTRY}
                                              for e in (entries if isinstance(entries, list) else [])
                                              if isinstance(e, dict)]}
    return card


def _character(item: Item, source: str):
    """(document, portrait or None) of a character item, checked."""
    from pydantic import ValidationError

    from models.schema import CharacterCard
    from services import portraits
    m = item.manifest
    try:
        card = CharacterCard(**clean_card(item.content))
    except (ValidationError, TypeError) as exc:
        raise HubError("bad-content", f"{m.name} isn't a character npc_maker can read") from exc
    if not card.name.strip():
        raise HubError("bad-content", f"{m.name} has no name")
    card.extensions = {**card.extensions, KEY: {"id": m.id, "version": m.version, "source": source}}
    picture = None
    if item.picture is not None:
        try:
            picture = portraits.portrait(item.picture)
        except portraits.PortraitError as exc:
            raise HubError("bad-content", f"{m.name}'s portrait can't be used: {exc}") from None
    return card.model_dump(exclude={"image"}), picture


def _style(item: Item) -> Dict[str, Any]:
    try:
        return pt.check(item.content)
    except pt.TemplateError as exc:
        raise HubError("bad-content", f"{item.manifest.name} isn't a portrait style npc_maker can read: {exc}") from None


# ---- adding -----------------------------------------------------------------------------
def add(st: CastStore, h: Hub, project_id: str, styles: List[Dict[str, Any]], characters: List[Dict[str, Any]],
        dry_run: bool = False, tags: tuple = (), unclash: Optional[Callable[[str, set], str]] = None) -> Dict[str, Any]:
    """What was picked, as the project's own. A pick is {"id", "version"?, "source"?, "name_taken"?}: without a
    version the newest, without a source the first hub that has it. `name_taken` says what to do when it is here
    already: "keep" what is here (default), add it "beside", or "replace" it (a character). All or none."""
    if not styles and not characters:
        raise ValueError("pick something to add")
    if len(styles) + len(characters) > PICKS_MAX:
        raise ValueError(f"at most {PICKS_MAX} at a time")
    npcs, own = st.npcs(project_id), st.templates(project_id)
    seen, plan = set(), []
    for kind, picks in (("style", styles), ("character", characters)):
        for p in picks:
            if (kind, p["id"]) in seen:
                raise ValueError("the same item is picked twice")
            seen.add((kind, p["id"]))
            x, taken = h.find(kind, p["id"], p.get("version"), p.get("source")), p.get("name_taken") or "keep"
            if taken not in TAKEN or taken == "replace" and kind == "style":
                raise ValueError("a style is kept or added beside" if kind == "style" else "keep, beside or replace")
            old = here(x, npcs, own)
            # A newer version of a style is a new style: portraits drawn with the old one keep naming it.
            newer = kind == "style" and old is not None and old["version"] < x.manifest.version
            how = "added" if old is None or newer or taken == "beside" else {"keep": "kept", "replace": "replaced"}[taken]
            plan.append({"listed": x, "kind": kind, "how": how, "here": old})
    coming = [p for p in plan if p["kind"] == "style" and p["how"] == "added"]
    if len(own) + len(coming) > pt.MAX_PER_PROJECT:
        raise ValueError(f"there's room for {max(0, pt.MAX_PER_PROJECT - len(own))} more portrait styles in this "
                         f"project (at most {pt.MAX_PER_PROJECT}); nothing was added")

    presets, notes = {t.id for t in st.presets()} | {pt.BUILT_IN_ID}, []
    names = {t.doc.get("name", "").lower() for t in own}
    for p in plan:                                     # all of it read and checked before any of it is saved
        if p["how"] == "kept":
            continue
        x = p["listed"]
        item = h.get(x.manifest.kind, x.manifest.id, x.manifest.version, x.source)
        if p["kind"] == "character":
            p["doc"], p["picture"] = _character(item, x.source)
            p["doc"]["tags"] = [*p["doc"]["tags"], *(t for t in tags if t not in p["doc"]["tags"])]
            continue
        doc = _style(item)
        if doc.get("fallback") and doc["fallback"] not in presets:
            notes.append(f"{doc['name']}: its fallback preset isn't on this npc_maker, so it has none")
            doc.pop("fallback")
        if unclash is not None:
            doc["name"] = unclash(doc["name"], names)
        names.add(doc["name"].lower())
        p["doc"] = {**doc, KEY: {"id": x.manifest.id, "version": x.manifest.version, "source": x.source}}
    if not dry_run:
        _save(st, project_id, plan, npcs)

    def said(p):
        old = p["here"]
        return {**about(p["listed"]), "how": p["how"], "here": old,
                ("npc_id" if p["kind"] == "character" else "template_id"):
                    p.get("made") or (old["id"] if old and p["how"] != "added" else ""),
                "added_as": p["doc"]["name"] if "doc" in p else old["name"]}
    return {"dry_run": dry_run, "notes": notes, "styles": [said(p) for p in plan if p["kind"] == "style"],
            "characters": [said(p) for p in plan if p["kind"] == "character"]}


def _save(st: CastStore, project_id: str, plan: List[Dict[str, Any]], npcs: List[Npc]) -> None:
    st.ensure_project(project_id)
    undo: List[Callable[[], Any]] = []
    try:
        for p in plan:
            if p["how"] == "kept":
                continue
            if p["kind"] == "style":
                tid = uuid.uuid4().hex
                st.put_template(project_id, tid, p["doc"], None)
                undo.append(lambda tid=tid: st.delete_template(project_id, tid))
                p["made"] = tid
            elif p["how"] == "added":
                n = st.create(project_id, p["doc"], p["picture"])
                undo.append(lambda n=n: st.delete(project_id, n.id))
                p["made"] = n.id
            else:
                old = next(n for n in npcs if n.id == p["here"]["id"])
                was = st.portrait(project_id, old.id)
                doc, theirs = dict(p["doc"]), _dict(old.doc.get("extensions")).get(NE)
                if theirs is not None:                 # it finds its own copy by this, and sees what changed
                    doc["extensions"] = {**doc["extensions"], NE: theirs}
                n = st.update(project_id, old.id, doc, old.revision, p["picture"] or cast_store.KEEP)
                undo.append(lambda n=n, old=old, was=was: st.update(project_id, old.id, old.doc, n.revision, was))
                p["made"] = old.id
    except BaseException:
        for back in reversed(undo):
            try:
                back()
            except Exception:  # noqa: BLE001 - the rest must still go back; the first failure is the one to tell
                log.exception("an add from a hub failed, and part of it couldn't be taken back")
        raise


# ---- a style as an item ---------------------------------------------------------------------
def published(t: Template) -> Dict[str, Any]:
    """The hub id it is published under, unless that is the style it was copied from (D-29)."""
    p = _mark(_dict(t.doc.get(KEY)).get("published"))
    return p if p.get("of") == t.id else {}


def style_item(t: Template, said: Dict[str, Any]) -> tuple[Item, bytes]:
    """The style's next version as an item and its file. `said`: by, basis, licence, rating, about, notes."""
    doc = {k: v for k, v in t.doc.items() if k != KEY}
    if doc.get("fallback") not in pt.presets():        # a preset of this install: nobody else has it
        doc.pop("fallback", None)
    p, notes = published(t), said.get("notes") or ""
    came = _mark(t.doc.get(KEY)).get("id")
    if came:                                           # someone else's, or an older one: named, with an id of its own (D-6)
        notes = f"{notes}\nMade from {came}.".strip()
    item = Item(Manifest(kind="style", id=p.get("id") or mint(doc["name"]), version=p.get("version", 0) + 1,
                         name=doc["name"], by=said["by"], basis=said["basis"], licence=said.get("licence") or "",
                         rating=said["rating"], about=said.get("about") or "", notes=notes), pt.check(doc))
    return item, write(item)


def make_style(st: CastStore, project_id: str, template_id: str, said: Dict[str, Any]) -> tuple[bytes, Manifest]:
    """The style's file, its next version. The id is saved first, so the next version uses it again; making the file
    uses up the version (D-30)."""
    t = st.template(project_id, template_id)
    item, data = style_item(t, said)
    m = item.manifest
    mark = {**_dict(t.doc.get(KEY)), "published": {"id": m.id, "version": m.version, "of": t.id}}
    st.put_template(project_id, template_id, {**t.doc, KEY: mark}, t.revision)
    return data, m


def preview(st: CastStore, project_id: str, template_id: str, said: Dict[str, Any]) -> Dict[str, Any]:
    """Every text `make_style` would send out (D-20). Saves nothing."""
    item, data = style_item(st.template(project_id, template_id), said)
    manifest = item.manifest.to_dict()
    for k in ("format", "format_version", "content"):
        manifest.pop(k)
    return {"manifest": manifest, "texts": [*_texts(manifest, "about the item"), *_texts(item.content, "")],
            "size": len(data)}


def _texts(v: Any, where: str) -> Iterator[Dict[str, str]]:
    if isinstance(v, str):
        if v.strip():
            yield {"where": where, "text": v}
    elif isinstance(v, dict):
        for k, x in v.items():
            yield from _texts(x, f"{where} › {k}" if where else k)
    elif isinstance(v, list):
        for x in v:
            yield from _texts(x, where)


# ---- publishing -----------------------------------------------------------------------------
def publish(h: Hub, data: bytes) -> Dict[str, Any]:
    """An item's file into the folder. Who may is the caller's to check (admins only). A version that is there is never
    replaced. What npc_maker can read itself is checked whole, so nothing it would refuse later gets in."""
    to, item = shelf(h), read(data)
    if item.manifest.kind == "style":
        _style(item)
    elif item.manifest.kind == "character":
        _character(item, to.name)
    return about(to.add(data))
