"""Writes that a crash or a full disk can't leave half-done.

`write_text` writes a temporary file beside the target, flushes it to disk, then renames
it over the target (`os.replace` is atomic on one filesystem). A reader sees the old file
or the new one, never a torn mix. Every JSON file npc_maker writes goes through it: main's
stores (cards, settings, users), Create with AI and manage.py. The file is created owner-only
(mkstemp's 0600) and keeps that mode.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path


def _fsync_dir(folder: Path) -> None:
    # Makes the rename itself durable. Not every platform can open a directory.
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def write_text(path: Path, text: str) -> None:
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _fsync_dir(path.parent)


def append_lines(path: Path, lines: list[str]) -> None:
    """Append whole lines and flush them to disk before returning."""
    if not lines:
        return
    with open(path, "a", encoding="utf-8") as f:
        f.write("".join(line.rstrip("\n") + "\n" for line in lines))
        f.flush()
        os.fsync(f.fileno())
