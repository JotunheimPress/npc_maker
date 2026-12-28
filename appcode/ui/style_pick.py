"""The Style picker beside Generate portraits (ui/studio.py): its words and options, without a browser."""
from __future__ import annotations

from html import escape

DRAFT = "draft"                     # a picture drawn by a portrait style's Try it


def _name(t: dict) -> str:
    return str((t.get("template") or {}).get("name") or "").strip() or "Unnamed style"


def style_name(listed: dict, style_id: str) -> str:
    """What a style is called, "" when it isn't there (deleted since, or the list isn't read yet)."""
    if style_id == DRAFT:
        return "A style being tried"
    return next((_name(t) for t in listed.get("templates") or [] if t["id"] == style_id), "")


def still_there(listed: dict, style_id: str) -> str:
    """The choice, or "" (the project's default) when that style is gone or is the default itself."""
    ids = {t["id"] for t in listed.get("templates") or []}
    return style_id if style_id in ids and style_id != listed.get("default") else ""


def style_options(listed: dict, chosen: str = "") -> str:
    """The project's default first, as "" so it follows a change of default; then its own styles, then the presets."""
    default = listed.get("default") or ""
    first = style_name(listed, default)
    first = f"{first} (the default)" if first else "The project's default"
    out = f'<option value="">{escape(first)}</option>'
    rest = [t for t in listed.get("templates") or [] if t["id"] != default]
    for label, group in (("This project", [t for t in rest if not t.get("preset")]), ("Presets", [t for t in rest if t.get("preset")])):
        if group:
            out += f'<optgroup label="{label}">' + "".join(
                f'<option value="{escape(t["id"])}"{" selected" if t["id"] == chosen else ""}>{escape(_name(t))}</option>'
                for t in group) + "</optgroup>"
    return out
