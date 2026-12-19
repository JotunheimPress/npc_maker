"""npc_maker's sign-in cookies have their own names. Browsers share cookies across ports, so with Whimsy's
"pantheon" namespace (:7861) signing in to one app signed the other out (2026-12-04: "Could not open the
studio" after switching between them).

    .venv/bin/python -m pytest -q tests/test_cookie_namespace.py
"""
import ast
from pathlib import Path


def test_npc_maker_does_not_share_whimsys_cookie_names():
    tree = ast.parse((Path(__file__).resolve().parent.parent / "service.py").read_text())
    names = [kw.value.value for node in ast.walk(tree) if isinstance(node, ast.Call)
             for kw in node.keywords if kw.arg == "cookie_namespace" and isinstance(kw.value, ast.Constant)]
    assert names == ["npc-maker"]
