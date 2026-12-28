"""BFF: the character Studio — load a card for editing, save it, duplicate it.

**Saving takes a whitelist.** The page sends only the fields it edits (``EDITABLE``); they
are applied onto the card as stored and the result validated by the ``CharacterCard``
model, then written with ``main.update_card`` / ``create_card``. So spec fields this form
does not show (V3 extras, a system prompt, chat fields such as starters, scene buttons
and reply length) survive a save untouched, and a card goes back to a chat app whole.

**Saving needs the revision that was loaded** (D-5): another save in between answers
``{"stale": True}`` and the page keeps the edits. Every call names the project the page shows.

Holds nothing between calls.
"""
from __future__ import annotations

from pytincture.dataclass import backend_for_frontend, bff_stream


def _err(exc) -> dict:
    """main's HTTPException as a BFF answer: a missing card, a stale save, the database down."""
    code, detail = getattr(exc, "status_code", 0), str(getattr(exc, "detail", exc))
    if code == 404:
        return {"ok": False, "error": "that NPC (or its project) no longer exists"}
    if code == 409 and detail.startswith("stale"):
        return {"ok": False, "stale": True,
                "error": "this NPC was changed somewhere else since you opened it. Your edits are still "
                         "here: copy what you need, then reload it"}
    return {"ok": False, "error": detail, "unavailable": code == 503}

# Card fields the Studio edits, by name. Anything else on the card is preserved.
EDITABLE = (
    "name", "nickname", "creator", "character_version", "creator_notes",
    "description", "personality", "scenario", "first_mes", "mes_example",
    "alternate_greetings", "pronouns", "tags", "appearance",
)


@backend_for_frontend
class Studio:
    def __init__(self, _user: dict = None) -> None:
        self._user = _user or {}

    async def _cur(self):
        from pantheon_web.auth import ctx_for

        return await ctx_for(self._user)

    # --- load / save -----------------------------------------------------------
    async def _stored(self, project_id: str, card_id: str, cur):
        """(card, revision, has_portrait) as stored; raises main's HTTPException."""
        import main

        await main._project_access(project_id or "", cur, "write")      # editing needs a role that writes
        n = await main.get_card(project_id or "", card_id or "", cur=cur)
        return main.CharacterCard(**{k: v for k, v in n.items()
                                     if k not in ("revision", "has_portrait", "archived_at")}), \
            n["revision"], n["has_portrait"]

    async def load(self, project_id: str, card_id: str = "") -> dict:
        """A card for editing (blank for a new one), with the revision a save must send."""
        import main
        from fastapi import HTTPException
        from models.schema import CharacterCard
        from services.card_text import card_people

        cur = await self._cur()
        if cur is None:
            return {"ok": False, "error": "not signed in", "signed_out": True}
        try:
            if card_id:
                card, revision, has_portrait = await self._stored(project_id, card_id, cur)
            else:
                await main._project_access(project_id or "", cur, "write")
                card, revision, has_portrait = CharacterCard(name=""), 0, False
        except HTTPException as exc:
            return _err(exc)
        data = card.model_dump(exclude={"image"})
        data["people"] = card_people(card)
        from services.card_text import look_of
        data["look"] = look_of(card)
        data["has_portrait"] = has_portrait
        data["revision"] = revision
        return {"ok": True, "card": data, "is_new": not card_id}

    async def portrait_prompt(self, project_id: str, fields: dict, look: dict | None = None,
                              template_id: str = "") -> dict:
        """The portrait prompt the form as it stands would give, in that style, or the project's default (N3 S-2).
        Nothing is saved."""
        import main
        from fastapi import HTTPException
        from models.schema import CharacterCard
        from services.card_text import clean_look

        cur = await self._cur()
        if cur is None:
            return {"ok": False, "error": "not signed in", "signed_out": True}
        try:
            await main._project_access(project_id or "", cur, "write")
            f = {k: str((fields or {}).get(k) or "") for k in
                 ("name", "pronouns", "creator_notes", "appearance", "personality")}
            card = CharacterCard(**f, extensions={"whimsy": {"look": clean_look(look)}})
            return {"ok": True, **await main.portrait_prompt(project_id, card, template_id or None)}
        except HTTPException as exc:
            return _err(exc)
        except Exception:  # noqa: BLE001 - the preview is a nicety; say so plainly
            return {"ok": False, "error": "The portrait style can't be read right now."}

    async def save(self, project_id: str, card_id: str, fields: dict, portrait: str = "",
                   remove_portrait: bool = False, lorebook: list | None = None,
                   import_source: dict | None = None, people: list | None = None,
                   revision: int = 0, look: dict | None = None) -> dict:
        """Apply the edited fields onto the stored card (or a new one) and save it."""
        import main
        from fastapi import HTTPException
        from models.schema import CharacterBook, CharacterCard, LorebookEntry
        from pydantic import ValidationError

        cur = await self._cur()
        if cur is None:
            return {"ok": False, "error": "not signed in", "signed_out": True}
        try:
            if card_id:
                base, _, _ = await self._stored(project_id, card_id, cur)
            else:
                await main._project_access(project_id or "", cur, "write")
                base = CharacterCard()
        except HTTPException as exc:
            return _err(exc)
        data = base.model_dump()
        for key in EDITABLE:
            if key in (fields or {}):
                data[key] = fields[key]
        if not str(data.get("name") or "").strip():
            return {"ok": False, "error": "a character needs a name", "field": "name"}
        if people is not None:
            from services.card_text import clean_people

            if any(isinstance(p, dict) and not str(p.get("name") or "").strip()
                   and (str(p.get("relation") or "").strip() or str(p.get("about") or "").strip())
                   for p in people):
                return {"ok": False, "field": "people", "error": "each person needs a name"}
            from services.card_text import with_settings

            data["extensions"] = with_settings(data.get("extensions"), people=clean_people(people))
        if look is not None:
            from services.card_text import clean_look, with_settings

            data["extensions"] = with_settings(data.get("extensions"), look=clean_look(look) or None)
        if import_source and not card_id:
            # A converted file (#26): the original stays with the card, for reference.
            from services.card_text import with_settings

            data["extensions"] = with_settings(data.get("extensions"), import_source={
                "file": str(import_source.get("file") or "")[:200], "text": str(import_source.get("text") or "")[:65536]})
        if lorebook is not None:
            try:
                entries = [LorebookEntry(**e).model_dump() for e in lorebook
                           if str(e.get("content") or "").strip() or e.get("keys")]
            except (ValidationError, TypeError) as exc:
                return {"ok": False, "error": f"lorebook: {exc}"}
            if entries:
                book = dict(data.get("character_book") or CharacterBook().model_dump())
                book["entries"] = entries
                book["name"] = book.get("name") or data["name"]
                data["character_book"] = book
            else:
                data["character_book"] = None
        import base64

        picture = None                              # the picked file's bytes, checked here first (S-6)
        if portrait and not remove_portrait:
            import binascii

            from services.portraits import PortraitError
            from services.portraits import portrait as check_portrait

            try:
                picture = base64.b64decode(portrait.partition(",")[2] if portrait.startswith("data:") else portrait)
                check_portrait(picture)
            except (binascii.Error, ValueError, PortraitError) as exc:
                msg = str(exc) if isinstance(exc, PortraitError) else "that picture couldn't be read"
                return {"ok": False, "error": msg, "field": "portrait"}
        data["image"] = None
        try:
            card = CharacterCard(**data)
        except ValidationError as exc:
            first = exc.errors()[0]
            return {"ok": False, "error": f"{'.'.join(map(str, first['loc']))}: {first['msg']}",
                    "field": str(first["loc"][0])}
        from services.cast_store import KEEP

        try:
            # The card and its picture in one write: a failure leaves neither (S-6).
            if card_id:
                pic = picture if picture else (None if remove_portrait else KEEP)
                saved = await main.save_card(project_id, card_id, card, int(revision or 0), pic, cur=cur)
            else:
                if picture:
                    card.image = base64.b64encode(picture).decode("ascii")
                saved = await main.create_card(project_id, card, cur=cur)
        except HTTPException as exc:
            return _err(exc)
        return {"ok": True, "id": saved["id"], "revision": saved["revision"], "updated_at": saved["updated_at"],
                "has_portrait": saved["has_portrait"]}

    @bff_stream()
    async def convert(self, text: str, filename: str = ""):
        """A character file that is not a standard card, rewritten by the model as an
        unsaved card for the Studio to open (#26). Yields ``{"progress": seconds}`` while
        the model works (30-90 s), then ``{"done": True, "card": …}`` or ``{"error": …}``."""
        import asyncio

        import main
        from services import card_convert
        from services.card_text import card_people

        if await self._cur() is None:
            yield {"error": "not signed in"}
            return
        try:
            card_convert.prepare(text)              # too long or empty: say so at once
        except card_convert.ConvertError as exc:
            yield {"error": str(exc)}
            return
        task = asyncio.ensure_future(card_convert.convert(main.kobold, text, filename))
        waited = 0
        try:
            while not task.done():
                await asyncio.sleep(1)
                waited += 1
                if waited % 3 == 0:
                    yield {"progress": waited}
            card = task.result()
        except card_convert.ConvertError as exc:
            yield {"error": str(exc)}
            return
        except Exception as exc:  # noqa: BLE001 - the backend down, mostly
            yield {"error": f"the model could not be reached ({exc})"}
            return
        finally:
            if not task.done():
                task.cancel()                       # the page went away: stop the call
        from services.card_text import settings, with_settings

        source = settings(card).get("import_source") or {}
        card.extensions = with_settings(card.extensions, import_source=None)
        data = card.model_dump(exclude={"image"})
        data["people"] = card_people(card)
        data["has_portrait"] = False
        yield {"done": True, "card": data, "source": source}

    async def duplicate(self, project_id: str, card_id: str) -> dict:
        """A full copy — portrait, lorebook — under a new id, named "(copy)"."""
        import main
        from fastapi import HTTPException

        cur = await self._cur()
        if cur is None:
            return {"ok": False, "error": "not signed in", "signed_out": True}
        try:
            saved = await main.duplicate_card(project_id or "", card_id or "", cur=cur)
        except HTTPException as exc:
            return _err(exc)
        return {"ok": True, "id": saved["id"]}
