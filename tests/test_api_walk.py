"""Every /api/v1 project route, walked (N3_PLAN.md S-7): each has a rule, and each is tried with no role,
another project's token, an expired token and the first role that may not use it. What a tester or viewer
may read (the NPC routes are in test_api_v1; here the templates and the cast export) carries no secret.

    .venv/bin/python -m pytest -q tests/test_api_walk.py
"""
from __future__ import annotations

import io
import json
import re
import zipfile

import pytest

from pantheon_web import api_v1
from services import access
from tests.test_api_v1 import _h, _problem, _secret_free, api, run, town  # noqa: F401 - fixtures
from tests.test_cast_io import _cards

ROLES_LOW_FIRST = ("viewer", "tester", "editor", "owner")
ROUTES = sorted(api_v1.RULES)
BODY = {"POST": {"json": {}}, "PUT": {"json": {}}}


def _path(path: str, pid: str, mara: str) -> str:
    path = path.replace("{project_id}", pid).replace("{npc_id}", mara)
    return re.sub(r"\{[a-z_]+\}", "x0", path)


def test_the_walk_sees_every_route():
    served = {(m, r.path) for r in api_v1.router.routes if r.path.startswith("/api/v1/projects/") for m in r.methods}
    assert served == set(ROUTES)
    n3 = [p for _, p in ROUTES if any(k in p for k in ("portrait-", "/jobs/", "cast-from", "/export", "/imports"))]
    assert len(n3) >= 17, n3                     # templates, prompt, jobs, candidates, cast, export, imports


@pytest.mark.parametrize("method, path", ROUTES, ids=[f"{m} {p[len('/api/v1/projects/{project_id}'):]}"
                                                      for m, p in ROUTES])
def test_each_route_turns_away_who_may_not_use_it(api, town, method, path):
    url = _path(path, town["pid"], town["mara"])
    tokens = town["tokens"]

    def call(who):
        return api.request(method, url, headers=_h(tokens[who]), **BODY.get(method, {}))
    _problem(call("expired"), 401, "unauthenticated")
    _problem(call("nobody"), 404, "not-found")
    _problem(call("other project"), 404, "not-found")
    need = api_v1.RULES[(method, path)]
    lacking = next((r for r in ROLES_LOW_FIRST if not access.can(r, need)), None)
    if lacking:
        _problem(call(lacking), 403, "forbidden")
    assert api.request(method, url, headers={}, **BODY.get(method, {})).status_code == 401


def test_what_tester_and_viewer_read_holds_no_secret(api, town):
    pid, tokens = town["pid"], town["tokens"]
    for who in ("tester", "viewer"):
        h = _h(tokens[who])
        listed = api.get(f"/api/v1/projects/{pid}/portrait-templates", headers=h)
        assert listed.status_code == 200
        _secret_free(listed.text, town["ids"])
        one = api.get(f"/api/v1/projects/{pid}/portrait-templates/{listed.json()['default']}", headers=h)
        assert one.status_code == 200
        _secret_free(one.text, town["ids"])
        zipped = api.get(f"/api/v1/projects/{pid}/export", headers=h)
        assert zipped.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zipped.content)) as zf:
            _secret_free(zf.read("manifest.json").decode(), town["ids"])
        _secret_free(json.dumps(_cards(zipped.content)), town["ids"])


# The app-wide preset library (PRESETS_PLAN.md S-4): not under a project, so walked on its own.
PRESET_ROUTES = sorted(api_v1.PRESET_ROUTES)


def test_the_walk_sees_every_preset_route():
    served = {(m, r.path) for r in api_v1.router.routes if r.path.startswith("/api/v1/portrait-presets")
              for m in r.methods}
    assert served == set(PRESET_ROUTES) and len(served) == 5


@pytest.mark.parametrize("method, path", PRESET_ROUTES, ids=[f"{m} {p}" for m, p in PRESET_ROUTES])
def test_each_preset_route_turns_away_who_may_not_use_it(api, town, method, path):
    url = path.replace("{preset_id}", "builtin.cinematic_aristocratic_fantasy_sdxl")
    body = {"json": {"revision": 1, "template": {}}} if method == "PUT" else BODY.get(method, {})
    _problem(api.request(method, url, headers=_h(town["tokens"]["expired"]), **body), 401, "unauthenticated")
    assert api.request(method, url, headers={}, **body).status_code == 401
    r = api.request(method, url, headers=_h(town["tokens"]["owner"]), **body)
    if api_v1.PRESET_ROUTES[(method, path)] == "admin":
        _problem(r, 403, "forbidden")                     # an owner of a project isn't an admin
    else:
        assert r.status_code == 200, r.text


def test_the_walk_sees_every_hub_route(api, town):
    served = {(m, r.path) for r in api_v1.router.routes if r.path.startswith("/api/v1/hub/") for m in r.methods}
    assert served == set(api_v1.HUB_ROUTES)
    for (method, path), need in api_v1.HUB_ROUTES.items():
        assert api.request(method, path).status_code == 401
        _problem(api.request(method, path, headers=_h(town["tokens"]["expired"])), 401, "unauthenticated")
        r = api.request(method, path, headers=_h(town["tokens"]["owner"]))
        if need == "admin":
            _problem(r, 403, "forbidden")                     # an owner of a project isn't an admin
        else:
            assert r.status_code == 200, r.text
