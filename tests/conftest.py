"""Shared test setup: no test may touch the real library or a real KoboldCPP.

The throwaway library is set HERE, before pytest imports any test module. Each
module used to set it itself, before its own `import main`; a module that imported
main first (or a helper module that did) bound main to ./data, the live library
the container mounts, and its fixtures created accounts there (44 of them, found
2026-11-04). `main` reads PANTHEON_DATA_DIR once, at import.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_data = os.environ.get("PANTHEON_DATA_DIR") or tempfile.mkdtemp(prefix="pantheon-test-")
if Path(_data).resolve() == (ROOT / "data").resolve():
    raise pytest.UsageError("tests must not run against the real library (PANTHEON_DATA_DIR=./data)")
os.environ["PANTHEON_DATA_DIR"] = _data
# ComfyUI: a name that never resolves, so a drawing a test didn't point at tests/fake_comfy_server.py
# fails as ComfyUnreachable instead of reaching the real one (N3_PLAN.md S-3).
os.environ["COMFYUI_URL"] = "http://comfyui.invalid"


def pytest_sessionstart(session):
    import main
    if Path(main.DATA).resolve() == (ROOT / "data").resolve():
        raise pytest.UsageError(f"main was bound to the real library {main.DATA}")


@pytest.fixture(autouse=True)
def _backend_context(monkeypatch, request):
    from services.kobold import KoboldClient

    async def limit(self):
        return 8192

    monkeypatch.setattr(KoboldClient, "context_limit", limit)

    async def abort(self, genkey):
        return None

    monkeypatch.setattr(KoboldClient, "abort", abort)

    async def status(self):
        return {"online": False, "error": "no KoboldCPP in tests"}

    monkeypatch.setattr(KoboldClient, "check_status", status)

    # A model call a test didn't stub fails at once, as a dead backend would,
    # instead of trying the network. Tests stub the instance (main.kobold), which wins.
    # test_generate_answer tests those methods themselves, over a stubbed HTTP client.
    if request.node.module.__name__.endswith("test_generate_answer"):
        return

    async def no_backend(self, *a, **k):
        raise RuntimeError("no KoboldCPP in tests")

    monkeypatch.setattr(KoboldClient, "generate_answer", no_backend)
    monkeypatch.setattr(KoboldClient, "generate_answer_full", no_backend)

    async def no_stream(self, *a, **k):
        raise RuntimeError("no KoboldCPP in tests")
        yield ""                                  # an async generator, as the real ones are

    monkeypatch.setattr(KoboldClient, "chat_generate_stream", no_stream)
    monkeypatch.setattr(KoboldClient, "generate_stream", no_stream)


@pytest.fixture(autouse=True)
def _cast_in_memory(request, monkeypatch):
    """Every test gets an empty in-memory cast store, and the app can't reach a database.
    tests/test_cast_store.py is the exception: it runs `cast_pg` itself, on a scratch
    container only and only with NPC_PG_LIVE=1 (tests/pgtest.py)."""
    import main
    from services import cast_pg
    from services.cast_store import MemoryStore

    def no_database(*a, **k):
        raise RuntimeError("no PostgreSQL in tests")

    if request.module.__name__.rpartition(".")[2] != "test_cast_store":
        monkeypatch.setattr(cast_pg, "connect", no_database)
    monkeypatch.setattr(main, "STORE", MemoryStore())


@pytest.fixture()
def project(cur):
    """The account's current project (made on first use), as a dict with its id."""
    import asyncio

    import main
    return asyncio.run(main.current_project(cur))


@pytest.fixture(autouse=True)
def jp_auth(monkeypatch):
    """Every test has its own jp-auth (tests/fake_auth.py) and nothing cached from another test."""
    from pantheon_web import auth
    from tests.fake_auth import FakeAuth

    fake = FakeAuth()
    monkeypatch.setattr(auth, "CLIENT", fake.client())
    for cache in (auth._tokens, auth._checked, auth._locks):
        cache.clear()
    yield fake
    for cache in (auth._tokens, auth._checked, auth._locks):
        cache.clear()


@pytest.fixture()
def cur(jp_auth):
    """A new account's context, signed in through jp-auth as the page does; `cur.claims` for BFFs."""
    from tests.fake_auth import signed_in
    return signed_in(jp_auth, f"t{os.urandom(4).hex()}")
