"""A hub folder with two characters in it, for the browser smoke test (which publishes a style itself).

    .venv/bin/python -m tests.seed_hub DIR
"""
from __future__ import annotations

import sys
from pathlib import Path

from bifrost.hub import Folder, Item, Manifest, write


def main(argv: list[str]) -> int:
    to = Path(argv[0])
    to.mkdir(parents=True, exist_ok=True)
    for name, hub_id in (("Smoke Tester", "smoke-tester-00000001"), ("Smoke Stranger", "smoke-stranger-00000002")):
        Folder("Halo", to).add(write(Item(Manifest(
            kind="character", id=hub_id, version=1, name=name, by="Smoke", basis="original", licence="CC0",
            rating="everyone", about="From the hub <b>unescaped</b>"), {"name": name, "description": "From the hub."})))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
