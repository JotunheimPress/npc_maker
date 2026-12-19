# npc_maker N1: the cast, standalone

Status: approved 2026-12-02

npc_maker starts again from current Whimsy (`REQUIREMENTS.md` D-16) and is cut down to a GM's cast tool: projects of NPCs in
Postgres, the Cast screen by project and tag, the Studio editor, card and any-file import, uploaded portraits.
After N1 a GM can build and export a project's cast on a standalone npc_maker. Clients, the API, the auth service and
the chat test console are N2; generated portraits and cast export files are N3 (`REQUIREMENTS.md` section 8).

## Today
- npc_maker is an older Pantheon: `master` is 3 commits past `f5a90ab` (2026-11-07), the point it shares with
  El-Iguana/companion: port 7865 and its own names (#1), Kokoro and Piper voices (#3), `REQUIREMENTS.md` (#4).
  It isn't running; its `data/` holds only `vrm/`.
- El-Iguana/companion (Whimsy) is 88 commits past that point, at `f19361b`: 202 files, ~40k lines of Python,
  72 test files. Cards are JSON files in `data/u/<uid>/characters/`, reached only through `main._load`,
  `_save` and `_list` on `cur.cards` (`main.py:76`-`87`; the Studio, Cast, media and creator code call these).
  A card's portrait is base64 inside it (`CharacterCard.image`).
- Whimsy's own fields travel in `extensions.whimsy` and `extensions.pantheon`; narrative_engine reads
  `extensions.whimsy` too (`campaign/worldinfo.py:88`).
- narrative_engine#29 set the Postgres pattern this follows (`narrative_engine/CAMPAIGN_POSTGRES_PLAN.md`):
  SQLAlchemy Core, Alembic, psycopg 3, whole records in `json` columns, a migration at startup under an
  advisory lock, the login file from `postgres/clients/<owner>.env`, live tests on a scratch podman Postgres.
- Postgres runs in AI Ecosystem; there is no `npc_maker` owner in `jotunheim` yet (`REQUIREMENTS.md` X-2).

Not touched: El-Iguana/companion (only read from), narrative_engine, Mythwarden, bifrost, ComfyUI, and the
running containers until S-8 asks.

## Decisions
- **D-1: The restart is a merge commit whose tree is Whimsy's** (`f19361b`), with npc_maker's `master` and
  Whimsy's `master` as parents, then npc_maker's identity restored on top. Both histories stay, and later fixes
  from Whimsy cherry-pick cleanly (jp-parent #17), since the merge base becomes `f19361b`. Cost: `git log` shows
  Whimsy's 88 commits in npc_maker's history. (Claude)
- **D-2: N1 keeps Whimsy's own accounts** (`data/auth/`), as `REQUIREMENTS.md` X-1 allows. A project belongs to
  the account that made it, and only that account sees it. Roles (owner, editor, viewer) come from the auth
  service in N2, so R-5's viewer and tester cases are tested then; N1 tests the export without secrets. Cost:
  N2 maps local projects to the auth service's. (Claude)
- **D-3: Project ids are text** (a UUID now, the auth service's id after N2), as in narrative_engine (its D-10).
  Every query names the project. (Claude)
- **D-4: An NPC is stored whole as a card, in a `json` column,** with name, tags and a revision beside it.
  The portrait is its own `bytea` column, not base64 in the card, so a Cast list never reads pictures. `json`,
  not `jsonb`: it keeps key order and accepts what imports contain (narrative_engine's D-1). (Claude)
- **D-5: Saving needs the revision that was loaded.** A stale one is refused, and the Studio says the NPC
  changed elsewhere and keeps the edits. Mythwarden and other clients will edit the same NPCs in N2. (Claude)
- **D-6: The store is an interface with two implementations:** Postgres for the service, and in memory for
  unit tests. One contract test suite runs on both, the Postgres run with `NPC_PG_LIVE=1`. The rest of the
  tests keep running without a database. (Claude)
- **D-7: Postgres is required.** Without `DATABASE_URL` the service refuses to start and names the command;
  while the database is down, pages say so and nothing is lost (`REQUIREMENTS.md` R-26). (Claude)
- **D-8: The chat goes in N1, all of it** (sessions, personas, narrator, memory, mood, relationships). N2 builds
  the test console (R-17) new: a scratch persona and nothing kept, which is little of today's chat. (Claude)
- **D-9: Create with AI stays, with only the `character` kind,** saving into the current project. Its
  interviews stay as files per account until N2 moves them with the API. The `world`, `campaign` and
  `player_character` kinds go (R-11). (Claude)
- **D-10: `extensions.whimsy` and `extensions.pantheon` keep their names,** so cards move between npc_maker,
  Whimsy and narrative_engine without losing fields (R-3). (Claude)
- **D-11: Names on the page say npc_maker;** internal `pantheon` names (package, env vars, paths) stay, as
  Whimsy deferred them. (Claude)
- **D-12: muninn stays a dependency** for `services/kobold.py` and `services/context.py`; dropping it is
  later. (Claude)

## Open questions
None.

## Schema (`npc_maker` in database `jotunheim`)

| Table | Key | Columns |
|---|---|---|
| `projects` | `id` | `name text`, `owner text` (account id), `created_at`, `updated_at` |
| `npcs` | `project_id, id` | `name text`, `name_key text` (for search), `tags text[]`, `doc json` (the card, no image), `portrait bytea`, `portrait_type text`, `revision int`, `created_at`, `updated_at`; index on `project_id, name_key` |

Deleting a project deletes its NPCs.

## Steps

### [x] S-1: npc_maker is Whimsy, under npc_maker's name
- Files: the merge commit (D-1); then `frontend.json`, `run-podman.sh`, `compose*.yaml`, `Containerfile`
  labels, `README.md`, `CLAUDE.md` (npc_maker's), keeping `REQUIREMENTS.md` and this plan
- Values: port 7865, container and image `npc_maker`, brand `npc_maker`, data in `data/`
- Check: `git merge-base HEAD <whimsy master>` is `f19361b`; `git diff f19361b HEAD --stat` lists only the
  identity files and the two documents; Whimsy's test suite passes here as it does in companion
- Needs: nothing
- Done 2026-12-02: merge `60995b1` (parents npc_maker `7deb151`, Whimsy `f19361b`); merge base `f19361b`; the
  suite → 853 passed, 1 skipped (companion's venv). `CLAUDE.md` and `README.md` are short npc_maker versions.

### [x] S-2: The server keeps only the cast
- Files: `main.py`, `services/`, `models/schema.py`, `manage.py`, `pantheon_web/`, `tests/`, `eval/` (gone),
  `models/embed/` (gone), `requirements.txt`
- Removed: campaigns, worlds, scenarios and presets, sessions and chat, narrator, Continue and Write for me,
  personas, memory and recall, relationships, mood and emotion, Fortuna, the guard, lore found by meaning,
  library and adventure packs, the creator kinds of D-9, and their tests
- Kept: accounts, settings (model and context window only), cards, card import and conversion, People,
  Create with AI (character), card export
- Check: `pytest` passes; `grep -rE "campaign|relationship|persona|fortuna|muninn.recall|adventure" main.py
  services pantheon_web appcode/bff` finds only what D-9 to D-12 keep; `python -c "import main"` with no
  model or database running
- Needs: S-1
- Done 2026-12-02: `pytest tests/` → 60 passed, 1 skipped (12 test files kept or rewritten, 60 removed with their
  features); `import main` with nothing running; the grep finds only words like "personality" and an NPC's own
  `relationships` field. `main.py` 3217 → 640 lines; 25 services removed. The Studio BFF dropped its chat-only
  fields here (S-3's work), so its tests could run.

### [x] S-3: The page keeps only the cast
- Files: `appcode/` (shell, rail, routes; `ui/` and `bff/` for campaigns, chat, chats, memory, people,
  adventure and worlds go), `pantheon_web/assets/help.html`, `pantheon_web/login_page.py`, `tests/smoke_web.py`
- Values: rail = Cast, Create with AI, Settings; home = Cast; page title and guide say npc_maker
- Check: `tests/smoke_web.py` on a scratch library visits every screen with no console error;
  `grep -ri whimsy appcode pantheon_web` finds only the extension keys (D-10)
- Needs: S-2
- Done 2026-12-02: `tests/smoke_web.py` against `scripts/web-dev.sh` on a scratch library (host-side, port 7875,
  companion's venv, a browser wheel built from the Containerfile's pinned wapyt commit) → 0 console errors: login,
  the three tiles, the guide, Studio create/edit/draft/duplicate/export/import/delete, profile, Cast search and tags,
  redirects, theme. The grep finds nothing (the keys are written `extensions.whimsy` only in services). `pytest
  tests/` → 53 passed, 1 skipped.

### [x] S-4: The cast store in Postgres
- Files: `services/cast_store.py` (interface, in-memory store), `services/cast_pg.py`, `migrations/`,
  `services/db_settings.py`, `tests/test_cast_store.py`, `tests/pgtest.py`
- Interfaces: `projects(owner)`, `create_project(owner, name)`, `rename_project`, `delete_project`;
  `npcs(project_id, *, search="", tags=())` (no portraits), `npc(project_id, id)`, `create`, `update(…,
  revision)` (raises `Stale`), `duplicate`, `delete`; `portrait(project_id, id)`, `set_portrait`; errors
  `NotFound`, `Stale`, `Unavailable`
- Values: the schema above; the login file, like jp-auth's: `NPC_MAKER_SETTINGS`, default
  `/run/npc_maker/npc_maker.env`, parsed, never sourced; 3 s to connect, 5 s a statement
- Check: the contract suite passes on the in-memory store, and with `NPC_PG_LIVE=1` on a scratch Postgres,
  including: a stale revision refused, a project's NPCs invisible from another project, a card with unknown
  keys and a `\u0000` stored and read back unchanged, the database stopped mid-test then back (`Unavailable`,
  then works)
- Needs: S-2
- Done 2026-12-02: `pytest tests/test_cast_store.py` → 12 passed, 13 skipped (memory); with `NPC_PG_LIVE=1` → 25
  passed on a scratch `pgvector` container (narrative_engine's pinned image), which is removed after: the stale
  revision, another project's NPC (not found on every call), unknown keys, key order and `\u0000` back unchanged,
  the database stopped mid-test (`Unavailable`, nothing half-written, then works), migrating twice, the settings
  file. Whole suite → 65 passed, 14 skipped.

### [x] S-5: The Cast, the Studio and import work by project
- Files: `main.py` (card handlers on the store), `appcode/bff/{library,studio,creator,shell}.py`,
  `appcode/ui/{discover,profile,studio,pantheon}.py`, `pantheon_web/media.py`, `services/creator_kinds.py`
- Interfaces: a project picker in the shell (create, rename, delete with its NPC count named); the last
  project per account in settings; Cast = the project's NPCs with search and tag pills (R-2); Studio save sends
  the revision (D-5)
- Check (tests on the in-memory store, smoke on a scratch library): create, edit, duplicate, delete (R-1);
  another account's project answers not found; a V2 and a V3 card imported then exported come back with every
  field and extension (R-3); an unstructured text file goes through conversion (R-4, model stubbed); a stale
  save shows the message and keeps the edits; Create with AI saves into the current project
- Needs: S-3, S-4
- Done 2026-12-02: `.venv/bin/python -m pytest -q tests/ --ignore=tests/smoke_web.py` → 74 passed, 14 skipped
  (`tests/test_cast_by_project.py` 9 passed: R-1, another account, V2 and V3 round trips, a stale save, a
  portrait, the database down; conversion in `test_card_convert.py`, Create with AI in `test_creator_kinds.py`);
  `tests/smoke_web.py` on a scratch Postgres (podman, 127.0.0.1:55433) → passed, 0 console errors, including
  two tabs saving the same NPC and the picker's new, rename and delete

### [x] S-6: Portraits: upload one, or none
- Files: `pantheon_web/media.py`, `appcode/ui/studio.py`, `main.py`
- Values: PNG, JPEG or WebP; at most 8 MiB; only the chunks needed to draw it are kept (Whimsy's
  `clean_image`); served only to the project's owner
- Check: upload, replace, remove; a 9 MiB file and a non-image are refused with a message; the V3 export
  embeds the portrait and reimports it; a card imported with a portrait keeps it
- Needs: S-5
- Done 2026-12-02: `.venv/bin/python -m pytest -q tests/ --ignore=tests/smoke_web.py` → 89 passed, 14 skipped
  (`tests/test_portraits.py` 15 passed); `tests/smoke_web.py` on the scratch Postgres → passed, 0 console errors,
  with upload, the 9 MiB and fake-PNG refusals, the served picture and its 304, and remove

### [x] S-7: An export without secrets
- Files: `main.py` (`export_card`), `appcode/ui/studio.py`, `tests/`
- Values: "Leave out secrets" in the export dialog, on by default; it drops the NPC's secrets and
  narrator-only lore entries and their ids
- Check: an NPC with two secrets and narrator-only lore exported without secrets contains none of their text
  (searched for in the whole PNG and JSON); with secrets, all of it (R-5 for exports)
- Needs: S-5
- Done 2026-12-02: `.venv/bin/python -m pytest -q tests/ --ignore=tests/smoke_web.py` → 93 passed, 14 skipped
  (`tests/test_export_secrets.py` 4 passed: two secrets, narrator-only and undiscovered lore, searched for in
  the PNG and its decoded V2/V3 JSON, with their ids); `tests/smoke_web.py` → passed, 0 console errors, both
  downloads from the profile's export panel checked

### [x] S-8: npc_maker runs on this machine (changes running services: ask first)
- Files: `run-podman.sh` (mounts `postgres/clients/npc_maker.env` read-only), `README.md`
- Does: `stack db add npc_maker --in jotunheim`, then `./run-podman.sh` (container `npc_maker` on ai-net,
  127.0.0.1:7865). Undo: `podman rm -f npc_maker`, `stack db drop npc_maker` (it backs up first and asks for the name)
- Check: `stack status` shows it healthy; in the browser, sign in, make a project, three NPCs (one by hand,
  one imported card, one converted text file), tag and find them, upload a portrait, export one with and
  without secrets
- Needs: S-6, S-7, and the user's OK
- Done 2026-12-02 (the user's OK given): `stack db add npc_maker --in jotunheim`, `./run-podman.sh --rebuild` →
  `/api/health` ok, `stack status` shows npc_maker up beside postgres, schema `npc_maker` migrated (projects,
  npcs, alembic_version). In the browser (a Playwright script, in a project "S-8 check" it deleted after):
  signed in, made the project, an NPC by hand with a narrator-only secret and a portrait (served back
  byte for byte), an imported V2 card; search and a tag pill found each; the V3 export without secrets
  had none of the secret's text, the V2 with secrets had it; deleting the project named its 2 NPCs; 0 console
  errors. Not run here: converting a text file, which needs the model on the GPU (S-8 was approved as no
  GPU use); `tests/test_card_convert.py` covers it with the model stubbed

## Likely failures
1. A card with fields this version doesn't know → kept in its extensions and exported unchanged → S-5's round
   trip, S-4's unknown keys
2. The database is down or restarts while someone edits → the page says it can't save, the Studio keeps the
   edits, saving again works once it is back → S-4 (store), S-5 (page)
3. The cut leaves a handler or page calling something removed (an import inside a BFF method fails only when
   called) → every BFF method is called once in `tests/test_bff_signatures.py` or the smoke test → S-2, S-3
4. A huge or crafted portrait → refused before it is stored → S-6
5. Two tabs, or later Mythwarden and the Studio, save the same NPC → the second gets "changed elsewhere" →
   S-4, S-5

## Not doing
The auth service, roles and the API (N2) · the chat test console (N2) · interviews in Postgres (N2) ·
generated portraits and templates (N3) · cast export and import files (N3) · bringing the user's Whimsy cast
over (card import covers one at a time) · renaming internal `pantheon` names · dropping muninn

## Decided while building
- **D-13: The context window and "disable thinking" settings go too.** Nothing budgets a prompt by the window
  once the chat is gone, and Create with AI and conversion never read either. Settings keeps the theme, your
  password and (admin) the accounts. `services/context.py` went with them, so muninn is used only by
  `services/kobold.py`. (Claude)
- **D-14: compose files, `INSTALL.md`, `backends/` and `examples/` go.** Postgres is required (D-7) and none of
  them start it; npc_maker installs through AI Ecosystem (`run-podman.sh`). Whimsy's feature docs (memory,
  relationships, RPG, prompt budget, adventure packs) went with their code. (Claude)
- **D-15: Card conversion still fills the writing reminder and reply length,** and the Studio no longer shows
  them or the starters and scene buttons: they stay on the card for narrative_engine to use in play, and a save
  keeps them. R-1's NPC fields (speech, goals, secrets) aren't in Whimsy's Studio; S-5 adds them. (Claude)
- **D-16: A lorebook entry's row shows its visibility instead of Whimsy's relationship-stage gate.** Nothing
  stage-gates without the chat, and visibility (anyone, family, some people, narrator only, hidden until found) is
  what a GM sets on a secret; it round-trips through a V2 export. A stored `min_stage` stays on the entry. (Claude)
- **D-17: The profile is a GM's read, not a chat launcher:** about, personality, looks, how they talk, goals,
  people and the opening lines, with Edit, Export and Delete. The card's corner pill is "Edit →". Admin "Copy to
  user" and the library export/import went with Whimsy's library zip (S-4 replaces the store). (Claude)
- **D-18: `scripts/web-dev.sh` is npc_maker's own:** port 7875, its own pidfile folder, and `PYTHON` to pick the
  venv, so it can't stop a Whimsy dev server. (Claude)
- **D-19: npc_maker has its own `.venv`.** Companion's has no SQLAlchemy, and adding packages to Whimsy's venv
  would change it under Whimsy. `requirements.txt` gains SQLAlchemy, Alembic and psycopg 3. (Claude)
- **D-20: Store details S-4 settled.** `create` always gives a new id (an imported card's own id is replaced, so
  two imports can't collide); a card's `image` is dropped (the portrait is the `bytea` column); setting a
  portrait doesn't add a revision (a Studio save sends the card and the picture together); NUL is taken out of
  the name and of the text columns (`name`, `name_key`, `tags`), while the card itself keeps it. Two calls beyond
  the plan's list: `project(owner, id)`, which S-5's handlers use to check a project is yours, and
  `npc_count(project_id)` for the delete dialog. Search matches every word against the name or a tag. (Claude)
- **D-21: An account with no project gets "My cast" made on first use.** The shell, Create with AI and import
  all need a current project, and an empty picker with nothing to save into helps no one. Costs a project the
  GM may rename or delete; deleting the last one makes a fresh "My cast". (Claude)
- **D-22: The project a tab shows is kept per tab, the last one used per account.** `sessionStorage` holds the
  tab's project, so two tabs can show two projects; `AppSettings.last_project` is what a new tab or a sign-in
  opens. A tab opened on a link (`#/create/<id>`) learns its project from the shell before it routes. After a
  delete, the page opens the account's first project by name. (Claude)
- **D-23: Routes carry the project.** The REST handlers are under `/api/projects/{project_id}/cards`, and the
  plain routes under `/pmedia/p/{project_id}/...` (portrait, export, import); another account's project is 404
  everywhere. The portrait's ETag comes from the NPC's `updated_at`, which a new portrait moves. (Claude)
- **D-24: A stale save keeps the edits and offers a reload.** The Studio shows a note at the top (with "Reload
  it (drops your edits)") and a toast, and its local draft stays; nothing is merged. Costs a GM copying their
  edits by hand in the rare two-tab case. (Claude)
- **D-25: The service won't start without the settings file (D-7).** `service.py` names
  `stack db add npc_maker --in jotunheim` and exits; a database that is set up but down still starts, and the
  page says the cast can't be reached until it is back. `Containerfile` copies `migrations/`. (Claude)
- **D-26: A portrait is kept as it was uploaded, less its metadata.** `services/portraits.py` is the one check
  (Studio upload and an imported card's picture): PNG, JPEG or WebP by its bytes, at most 8 MiB, Whimsy's PNG
  and JPEG cleaners plus a WebP one (EXIF and XMP go), and it must decode. Whimsy redrew every upload as a PNG
  of at most 1024 px; that is gone, so nothing is recompressed. Costs serving pictures of up to 8 MiB where a
  smaller copy would do. A PNG card's embedded card data is dropped from its stored portrait. (Claude)
- **D-27: A card whose picture isn't a valid portrait is not imported.** The import answers why (not a
  picture, damaged, or over 8 MiB) and writes nothing, rather than importing the card without its picture.
  Costs a GM shrinking an oversized card picture before importing it. (Claude)
- **D-28: The export choice lives in the profile, as a panel.** Export was the profile's menu, not the
  Studio's (the step named `studio.py`), so the menu became a panel there: "Leave out secrets", ticked, with
  how many hidden entries it leaves out, then V2 and V3. A second modal over the profile was the other way.
  The route takes `secrets=1` for a full copy; anything else leaves them out. (Claude)
- **D-29: "Secrets" means narrator-only and undiscovered lore, and every id listed in `secret_ids`.**
  Undiscovered lore is hidden from the players as well, so it goes too, and every mention of a removed
  entry's id (an entry's `access`, a knowledge record, `secret_ids`) goes with it. Costs a GM who wanted
  undiscovered lore in a shared file ticking the box off. (Claude)
- **D-30: `run-podman.sh` needs ai-net and the database file, as bifrost's does.** It mounts
  `postgres/clients/npc_maker.env` read-only at `/run/npc_maker/npc_maker.env` and stops, naming
  `stack db add npc_maker --in jotunheim`, when the file is missing. The host-network fallback is gone: the
  database is reached by its ai-net name. Prepared before S-8 is run; running it waits for the user's OK. (Claude)
- **D-31: A card and its picture are one write (review).** `create` and `update` take the portrait too
  (`update`'s `KEEP` leaves it; `None` removes it), so a failure between two writes can't leave an NPC
  without its picture, or a saved card with the page holding an old revision. A picture saved with a card
  adds the card's one revision; `set_portrait` alone still adds none (D-20). (Claude)
- **D-32: A photo whose EXIF says to rotate it is redrawn upright before cleaning (review).** Cleaning drops
  the EXIF that carried the rotation, so a phone photo would otherwise show sideways. Only those photos are
  re-encoded (quality 95, colour profile kept); everything else is kept byte for byte (D-26). (Claude)

