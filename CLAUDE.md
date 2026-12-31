# npc_maker — Project Context

A GM's tool for creating casts of NPCs (JotunheimPress, private). **`REQUIREMENTS.md`** says what it is to
become (agreed 2026-12-02); **`N1_PLAN.md`** is the plan being built, and its ticks are the progress record.

The code restarted from **Whimsy** (El-Iguana/companion `f19361b`) on 2026-12-02 as a merge commit, so the
two share history: fixes that apply to both come over by cherry-pick (jp-parent #17). While N1 is built,
parts of Whimsy are still here; the plan's steps say what goes. Internal `pantheon` names (the
`pantheon_web` package, `PANTHEON_*` variables, `/pantheon` paths) stay, as in Whimsy. Cards keep
their settings (People, Looks, the import source) in `extensions.whimsy` beside the RPG fields, as Whimsy and
narrative_engine do; `extensions.pantheon`, where they were before 2026-12-14, is still read (`card_text.settings`)
and emptied by the next save (PORTRAIT_API_PLAN.md D-7).

## Running

```bash
./run-podman.sh              # http://127.0.0.1:7865/ ; --rebuild after any code change
.venv/bin/python -m pytest -q tests/                        # the cast store on its in-memory version
NPC_PG_LIVE=1 .venv/bin/python -m pytest -q tests/test_cast_store.py   # also on a scratch podman Postgres
```

Port 7865, container and image `npc_maker`, on `ai-net`. `frontend.json` is what AI Ecosystem shows. The
repo is a fork of El-Iguana/companion on GitHub: pass `--repo JotunheimPress/npc_maker` to every `gh pr`
command, or it acts on the parent.

## Rules

- Tests never touch a real library or backend (`tests/conftest.py` sets a throwaway `PANTHEON_DATA_DIR`
  before any import, and a model call a test didn't stub raises).
- Ask before anything that changes running services, data or the GPU (KoboldCPP, ComfyUI, Postgres logins).
- No secrets in the repo; the first admin's password is made at first start, never a constant.

## Content hub

`services/hub.py` (jp-parent `docs/spec-content-hub.md` S-6; the file format is `bifrost.hub`): adds portrait styles and
characters from the hubs in `HUB_SOURCES`, makes a style into an item, and is **the only service that writes to the Halo's
folder** (`hub` beside the checkout, or `HUB_DIR`; mounted at `/hub`; `POST /api/v1/hub/items`, admins only). An added style's
origin is in its document's `hub`, which `main._template_view` shows beside the template, never in it. An added character's is in the
card's `extensions.hub`, which narrative_engine reads to connect secrets that waited for them.
