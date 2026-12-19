"""The fake jp-auth (tests/fake_auth.py) as a process on a loopback port, for the browser smoke test.

    FAKE_ADMIN=Smoke FAKE_ADMIN_PASSWORD=… .venv/bin/python -m tests.fake_auth_server 18080

Holds everything in memory: stop it and every account is gone. Never for anything but tests.
"""
from __future__ import annotations

import os
import sys

import uvicorn

from tests.fake_auth import FakeAuth


def main(argv: list[str]) -> int:
    port = int(argv[0]) if argv else 18080
    fake = FakeAuth()
    name, password = os.environ.get("FAKE_ADMIN", ""), os.environ.get("FAKE_ADMIN_PASSWORD", "")
    if name and password:
        admin = fake.store.create_admin(name, password)
        fake.store.update_account(admin.id, admin.id, can_create_projects=True)   # the smoke test makes projects
    print(f"fake jp-auth on http://127.0.0.1:{port}", flush=True)
    uvicorn.run(fake.app, host="127.0.0.1", port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
