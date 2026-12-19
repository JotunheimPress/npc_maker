"""The cast file (N3_PLAN.md S-6, D-9; requirements D-14): NPCs out of a project and into another.

`npc_maker_cast` version 1 is a zip:

    manifest.json            {"format": "npc_maker_cast", "version": 1, "exported_at": "...", "secrets": false,
                              "npcs": [{"file": "cards/1-mara-vell.png", "id": "...", "revision": 3,
                                        "name": "Mara Vell", "portrait": true}, ...]}
    cards/<n>-<slug>.png     one V3 card each, drawn on its portrait (a plain picture when it has none)

No account or project id is written. Without secrets (the default) each card goes through
`card_io.without_secrets`. `read` treats the archive as untrusted, as Whimsy's library import does
(`companion/services/library_io.py`): only these names, no `..`, no links, caps on entries, sizes and
compression ratio, every card a card; it refuses before anything is written.
"""
from __future__ import annotations

import base64
import json
import re
import stat
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import BinaryIO, Iterable, List, Optional

from models.schema import CharacterCard
from services import card_io

FORMAT = "npc_maker_cast"
VERSION = 1
MAX_NPCS = 500
MAX_FILE = 16 * 1024 ** 2            # one card: an 8 MiB portrait and its text, with room
MAX_TOTAL = 1024 ** 3                # the whole archive, uncompressed (and the upload)
MAX_RATIO = 400                      # uncompressed / compressed, for files over 1 MiB
MANIFEST_MAX = 4 * 1024 ** 2
_CARD = re.compile(r"^cards/[0-9]{1,4}-[a-z0-9-]{0,60}\.png$")


class CastFileError(ValueError):
    """The file isn't a cast this npc_maker can read; nothing was written."""


@dataclass
class OutNpc:
    id: str
    revision: int
    card: CharacterCard               # its `image` unset
    portrait: Optional[bytes] = None


@dataclass
class InNpc:
    card: CharacterCard               # `image` is the portrait (base64), or None
    source_id: str = ""


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:40]


def export(npcs: Iterable[OutNpc], secrets: bool, out: BinaryIO) -> dict:
    """Write the cast file to `out`; its manifest is returned. Cards go in as stored (PNG data is already
    compressed); the manifest is deflated."""
    listed = []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as zf:
        for n, npc in enumerate(npcs, 1):
            if n > MAX_NPCS:
                raise CastFileError(f"a cast file holds at most {MAX_NPCS} NPCs")
            card = npc.card if secrets else card_io.without_secrets(npc.card)
            card = card.model_copy(update={"image": base64.b64encode(npc.portrait).decode("ascii")
                                           if npc.portrait else None})
            name = f"cards/{n}-{slug(card.name) or 'npc'}.png"
            zf.writestr(name, card_io.export_card_png(card, version=3))
            listed.append({"file": name, "id": npc.id, "revision": npc.revision, "name": card.name,
                           "portrait": bool(npc.portrait)})
        manifest = {"format": FORMAT, "version": VERSION,
                    "exported_at": datetime.now(timezone.utc).isoformat(), "secrets": bool(secrets),
                    "npcs": listed}
        zf.writestr(zipfile.ZipInfo("manifest.json"), json.dumps(manifest, ensure_ascii=False, indent=1),
                    compress_type=zipfile.ZIP_DEFLATED)
    return manifest


def _check_headers(infos: List[zipfile.ZipInfo]) -> None:
    """Links, sizes and compression, from the headers alone (Whimsy's `library_io.check_sizes`)."""
    total = 0
    for info in infos:
        name = info.filename
        if stat.S_ISLNK(info.external_attr >> 16):
            raise CastFileError(f"{name}: links aren't allowed")
        if info.file_size > (MANIFEST_MAX if name == "manifest.json" else MAX_FILE):
            raise CastFileError(f"{name} is too large")
        if info.file_size > 1024 ** 2 and info.file_size > MAX_RATIO * max(info.compress_size, 1):
            raise CastFileError(f"{name}: suspicious compression")
        total += info.file_size
        if total > MAX_TOTAL:
            raise CastFileError("too large to import")


class CastFile:
    """An uploaded cast file, opened and checked from its headers and manifest; its cards are read one at a
    time (`card(entry)`), so a large file is never all in memory at once.

        with CastFile(path) as cf:
            for entry in cf.entries:
                npc = cf.card(entry)          # CastFileError for one that isn't a card
    """

    def __init__(self, source):
        try:
            self._zf = zipfile.ZipFile(source)
        except (zipfile.BadZipFile, OSError):
            raise CastFileError("that isn't a zip file") from None
        try:
            self.entries = self._check()
        except BaseException:
            self._zf.close()
            raise

    def __enter__(self) -> "CastFile":
        return self

    def __exit__(self, *_exc) -> None:
        self._zf.close()

    def _check(self) -> List[dict]:
        zf = self._zf
        infos = zf.infolist()
        if len(infos) > MAX_NPCS + 1:
            raise CastFileError(f"too many files ({len(infos)}); a cast holds at most {MAX_NPCS} NPCs")
        names = [i.filename for i in infos]
        if len(set(names)) != len(names):
            raise CastFileError("a file is in it twice")
        for name in names:
            if name != "manifest.json" and ("\\" in name or ".." in name or not _CARD.match(name)):
                raise CastFileError(f"{name}: not a cast file")
        _check_headers(infos)
        try:
            manifest = json.loads(zf.read("manifest.json"))
        except KeyError:
            raise CastFileError("no manifest.json: not an npc_maker cast") from None
        except ValueError:
            raise CastFileError("manifest.json is unreadable") from None
        if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
            raise CastFileError("not an npc_maker cast")
        version = manifest.get("version")
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise CastFileError("its manifest has no valid version")
        if version > VERSION:
            raise CastFileError(f"it was made by a newer npc_maker (format {version}); update this one first")
        listed = manifest.get("npcs")
        if not isinstance(listed, list) or not all(isinstance(x, dict) for x in listed):
            raise CastFileError("its manifest doesn't list the NPCs")
        files = {x.get("file") for x in listed}
        if files != set(names) - {"manifest.json"} or len(files) != len(listed):
            raise CastFileError("its manifest and its cards don't match")
        return listed

    def card(self, entry: dict) -> InNpc:
        raw = self._zf.read(entry["file"])
        try:
            card = card_io.import_card_bytes(raw, entry["file"])
        except Exception:  # noqa: BLE001 - any failure is "not a card"
            raise CastFileError(f"{entry['file']}: not a character card") from None
        if not (card.name or "").strip():
            raise CastFileError(f"{entry['file']}: a card with no name")
        if entry.get("portrait") is not True:
            card.image = None
        return InNpc(card, str(entry.get("id") or ""))


def read(source) -> List[InNpc]:
    """Every NPC in a small cast file, checked (tests and tools; an import goes card by card)."""
    with CastFile(source) as cf:
        return [cf.card(e) for e in cf.entries]


def free_name(name: str, taken: set) -> str:
    """The name as it will be stored (`cast_store.clean_name`), or with " (2)", " (3)"… if one in `taken`
    (`cast_store.name_key`s) has it; the name is shortened to leave room for the number."""
    from services.cast_store import NAME_MAX, clean_name, name_key
    name = clean_name(name, "an NPC")
    if name_key(name) not in taken:
        return name
    n = 2
    while True:
        tail = f" ({n})"
        out = name[:NAME_MAX - len(tail)].rstrip() + tail
        if name_key(out) not in taken:
            return out
        n += 1
