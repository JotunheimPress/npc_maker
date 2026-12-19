"""Who may do what in a project (N2_PLAN.md D-4): one table, for the page and the API alike.

The role comes from a jp-auth token for that project. No role means the project isn't there for the
caller (404, never 403), and an admin opens no project unless they also have a role in it.
"""
from __future__ import annotations

from typing import Optional

ROLES = ("owner", "editor", "tester", "viewer")
ACTIONS = ("read", "read_secrets", "write", "test", "manage")

_RULES = {
    "owner": {"read", "read_secrets", "write", "test", "manage"},
    "editor": {"read", "read_secrets", "write", "test"},
    "tester": {"read", "test"},
    "viewer": {"read"},
}


def can(role: Optional[str], action: str) -> bool:
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r}")
    return action in _RULES.get(role or "", set())


def visible(role: Optional[str]) -> bool:
    """The project exists for this caller."""
    return can(role, "read")
