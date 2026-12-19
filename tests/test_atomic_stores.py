"""Every file npc_maker writes goes through services.atomic.write_text (#74): a crash mid-write
leaves the old file or the new one, never a torn JSON that fails the next read. (Cards are
in the database since N1_PLAN.md S-4; settings, accounts and interviews are still files.)

    .venv/bin/python -m pytest -q tests/test_atomic_stores.py
"""
from __future__ import annotations

from pathlib import Path

import pytest

import main
from models.schema import AppSettings


@pytest.fixture
def no_plain_writes(monkeypatch):
    def refuse(self, *a, **k):
        raise AssertionError(f"plain write_text to {self}")
    monkeypatch.setattr(Path, "write_text", refuse)


def test_settings_are_written_atomically(cur, no_plain_writes):
    main._save_settings(cur, AppSettings(ui_theme="moss"))
    assert main._load_settings(cur).ui_theme == "moss"


def test_a_failed_write_keeps_the_old_file(cur, monkeypatch):
    main._save_settings(cur, AppSettings(ui_theme="moss"))

    def crash(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(main.atomic.os, "replace", crash)
    with pytest.raises(OSError):
        main._save_settings(cur, AppSettings(ui_theme="dusk"))
    monkeypatch.undo()
    assert main._load_settings(cur).ui_theme == "moss"          # old file intact
    assert not [p for p in cur.settings.iterdir() if p.name.endswith(".tmp")]   # no leftovers
