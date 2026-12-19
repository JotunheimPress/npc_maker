"""A client's manifest for a project (N2_PLAN.md S-6, D-7; REQUIREMENTS.md R-18).

A project's owner says, per client, what that client may do there and which tags it puts on the NPCs it
makes. A request names its client in the header ``Jotunheim-Client``. The manifest only narrows the
caller's role, never widens it: a viewer's client can't write whatever its manifest says. No header, or
no manifest for that client, and the role alone decides.

    {"schema": "npc_maker.manifest", "version": 1, "world_id": null, "tags": ["harbour"],
     "allow": ["read", "export"]}

`openapi/manifest.v1.schema.json` is the same rules as JSON Schema, for clients; ``check`` is what
npc_maker applies, and a test keeps the two in step.
"""
from __future__ import annotations

import re
from typing import Any, Optional

SCHEMA = "npc_maker.manifest"
VERSION = 1
ALLOW = ("read", "write", "create", "import", "export", "test")
CLIENT = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")       # a client's name, in the header and the path
MAX_TAGS, MAX_TAG = 32, 64
FIELDS = ("schema", "version", "world_id", "tags", "allow")
HEADER = "Jotunheim-Client"


class ManifestError(ValueError):
    """`field` is the part of the document that is wrong."""

    def __init__(self, field: str, message: str):
        super().__init__(f"{field}: {message}")
        self.field = field


def check(doc: Any) -> dict:
    """The manifest as kept: checked, tags trimmed and without repeats. ManifestError names the field."""
    if not isinstance(doc, dict):
        raise ManifestError("(document)", "a manifest is a JSON object")
    extra = sorted(set(doc) - set(FIELDS))
    if extra:
        raise ManifestError(extra[0], "not a manifest field")
    if doc.get("schema") != SCHEMA:
        raise ManifestError("schema", f'must be "{SCHEMA}"')
    if doc.get("version") != VERSION or isinstance(doc.get("version"), bool):
        raise ManifestError("version", f"must be {VERSION}")
    world = doc.get("world_id")
    if world is not None and (not isinstance(world, str) or not world.strip() or len(world) > 64):
        raise ManifestError("world_id", "null, or a world's id")
    tags = doc.get("tags", [])
    if not isinstance(tags, list) or len(tags) > MAX_TAGS:
        raise ManifestError("tags", f"a list of up to {MAX_TAGS} tags")
    clean: list[str] = []
    for i, t in enumerate(tags):
        if not isinstance(t, str) or not t.strip() or len(t.strip()) > MAX_TAG:
            raise ManifestError(f"tags[{i}]", f"a tag is 1–{MAX_TAG} characters")
        if t.strip() not in clean:
            clean.append(t.strip())
    allow = doc.get("allow")
    if not isinstance(allow, list):
        raise ManifestError("allow", f"a list, out of {', '.join(ALLOW)}")
    for i, a in enumerate(allow):
        if a not in ALLOW:
            raise ManifestError(f"allow[{i}]", f"one of {', '.join(ALLOW)}")
    return {"schema": SCHEMA, "version": VERSION, "world_id": world.strip() if world else None, "tags": clean,
            "allow": [a for a in ALLOW if a in allow]}


def client_name(value: Optional[str]) -> Optional[str]:
    """The header's client, or None for none. ManifestError if it isn't a client name."""
    if value is None or value == "":
        return None
    name = value.strip().lower()
    if not CLIENT.match(name):
        raise ManifestError(HEADER, "a client name: lowercase letters, digits, '.', '_' or '-', up to 64")
    return name


def json_schema() -> dict:
    """The JSON Schema committed as openapi/manifest.v1.schema.json."""
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "urn:jotunheim:npc_maker:manifest:v1",
        "title": "npc_maker client manifest, version 1",
        "description": "What one client may do in one project, and the tags it puts on the NPCs it makes. "
                       "It narrows the caller's role in the project; it never widens it.",
        "type": "object",
        "additionalProperties": False,
        "required": ["schema", "version", "allow"],
        "properties": {
            "schema": {"const": SCHEMA},
            "version": {"const": VERSION},
            "world_id": {"type": ["string", "null"], "minLength": 1, "maxLength": 64},
            "tags": {"type": "array", "maxItems": MAX_TAGS,
                     "items": {"type": "string", "minLength": 1, "maxLength": MAX_TAG}},
            "allow": {"type": "array", "items": {"enum": list(ALLOW)}},
        },
    }


if __name__ == "__main__":
    import json
    import sys
    sys.stdout.write(json.dumps(json_schema(), indent=2) + "\n")
