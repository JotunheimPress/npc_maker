# npc_maker N2: clients

Status: approved 2026-12-02

npc_maker becomes a client of jp-auth and serves other clients. People sign in through jp-auth, projects
and roles are jp-auth's, and a viewer or tester never sees a secret. Mythwarden's server, narrative_engine
and game tooling use `/api/v1` with the caller's token: templates, portraits, cards, Create with AI with
documents, an NPC from a one-line brief, and a per-project manifest. The GM gets a chat test console. This
is delivery stage N2 of `REQUIREMENTS.md` (section 8): R-6, R-7, R-8, R-10, R-17 to R-20, and R-25 for
every route. Generated portraits and cast export files stay N3.

## Today
- npc_maker `06f3fd3` (N1, `N1_PLAN.md`): pytincture page + BFF classes (`appcode/bff`) calling `main.py`'s
  handlers directly; `main.app`'s `/api/...` routes are **not served** (`service.py:18`). Plain routes in
  `pantheon_web/media.py` (`/pmedia`).
- **Accounts are npc_maker's own:** JSON files in `data/auth/users`, scrypt (`services/auth.py`), sign-in
  through `pantheon_web/auth.py` (`authenticate`, `ctx_for`), admin user routes in `main.py:245-316`,
  `manage.py users|reset-password`. The pytincture session cookie holds the claims (`user_id`, …).
- **Projects are npc_maker's own:** `projects` (id, name, owner) and `npcs` in schema `npc_maker`
  (`services/cast_pg.py`, `migrations/versions/0001_cast.py`); `main._own_project()` answers 404 for
  anyone but the owner. No roles: an owner sees everything.
- **Create with AI** (`services/creator.py`, `creator_kinds.py`): interview, sources (text, Markdown, JSON,
  HTML, Word, PDF; `read_source` at `creator.py:537`), generate, import into the current project. Kept as
  files per account (`data/u/<id>/creators`). Prompts don't include the project's other NPCs.
- **No chat:** N1 removed it all (N1 D-8). `services/kobold.py` streams (`generate_stream`).
- **jp-auth** (bifrost `f47c4d3`, container `jp-auth`, `http://jp-auth:8080`): `/api/v1/auth` sign-in,
  refresh, projects and roles, admin routes, JWKS (bifrost `docs/plan-auth-server.md`). Not running on
  this machine; no `jp_auth` owner in `jotunheim` yet. bifrost's client side: `bifrost.auth.jwks.JwksCache`,
  `bifrost.auth.fastapi.caller()` (404 for a token of another project than the path's), `install()`
  (problem+json). No rename or delete of a project yet: bifrost `docs/plan-project-rename-delete.md` adds them.
- **narrative_engine** reads templates through `Catalog.templates` (`campaign/ports.py`), "npc_maker's once
  its API exists"; it converts cards to its flat `Template` (`campaign/convert.py`).
- **Mythwarden** has requirements only (R-13, R-15, X-8): it will build its screens on this API.

Not touched: Whimsy; narrative_engine's and Mythwarden's code (their adapters are their own plans);
ComfyUI and generated portraits (N3); the cast export zip (N3).

## Decisions
- **D-1: npc_maker's own accounts go; sign-in is always jp-auth.** (user, 2026-12-02) `REQUIREMENTS.md` 4.7
  over the shared spec's D-7, which gets a note. Standalone npc_maker also runs `jp-auth`. No importer: the
  only account that exists is N1's ADMIN on this machine, with one empty project.
- **D-2: Projects are jp-auth's, and jp-auth gains rename and delete.** (user, 2026-12-02) The picker lists
  `GET /projects` with the role in each; new, rename and delete call jp-auth (bifrost
  `docs/plan-project-rename-delete.md`, merged before S-4). Names live only in jp-auth.
- **D-3: The browser never holds a token** (spec D-9). The cookie keeps only a session id; npc_maker keeps
  each web session's refresh token in its own table `web_sessions` (id stored as SHA-256), refreshes it one
  call at a time per session (row lock), and keeps access tokens per session and project in memory until
  60 s before they expire. Sign-out ends the jp-auth session and deletes the row. Costs a Postgres read per
  page call. (Claude)
- **D-4: One rule table for the page and the API** (`services/access.py`):
  `owner`, `editor` → read with secrets, write; `tester`, `viewer` → read without secrets; no role → 404,
  as if the project weren't there. Admin opens no project (spec D-4). "Without secrets" is N1's
  `card_io.without_secrets` (S-7: narrator-only and undiscovered lore, `secret_ids`, every mention of their
  ids), applied to every answer: card, profile, list, export, console prompt, Create with AI context. Costs
  a tester not seeing what they test; they're testers of play, not of secrets. (Claude)
- **D-5: An NPC on the API is its card, whole.** `{id, project_id, revision, name, tags, has_portrait,
  archived, created_at, updated_at, card}`, `card` being the V2 `data` object with npc_maker's
  extensions, as stored (N1 D-4, D-20). narrative_engine converts it with the converter it has. Cost if
  wrong: an extra view later, which is additive. (Claude)
- **D-6: `/api/v1` is a FastAPI router served by `service.py`**, every route under
  `/api/v1/projects/{project_id}/…`, Bearer tokens checked with bifrost's `caller()` against jp-auth's JWKS,
  problem+json through bifrost's `install()` plus `conflict` for a stale save. `openapi/v1.json` committed,
  with a drift test; additive only. Every route declares its rule (D-4), and a test walks them all. (Claude)
- **D-7: The manifest is per project and client** (R-18): `PUT/GET
  /api/v1/projects/{project_id}/manifests/{client}`, JSON
  `{"schema": "npc_maker.manifest", "version": 1, "world_id": null, "tags": [], "allow": [...]}`.
  `allow` lists what that client may do, out of `read`, `write`, `create`, `import`, `export`, `test`;
  it only narrows the caller's role, never widens it. `tags` are added to every NPC the client creates.
  A request names its client in the header `Jotunheim-Client`; with no header, or no manifest for it,
  the role alone decides. Only an owner writes a manifest. Its JSON Schema is committed beside the
  OpenAPI file. Costs a header for every client; without one it simply isn't narrowed. (Claude)
- **D-8: The API archives; the page can also delete** (R-6). `archived` is a timestamp on `npcs`; an
  archived NPC is left out of lists unless asked for, can't be edited, and can be restored. The API has
  no hard delete, since npc_maker can't know whether a campaign uses a template. The GM can still delete
  from npc_maker's own pages (N1's Delete, owner and editor), and the Cast gets an "Archived" pill with
  Restore. (Claude)
- **D-9: npc_maker keeps a tombstone for a deleted project.** `projects` keeps one row per jp-auth project
  id that npc_maker has data for (made on first write), with `deleted_at`. Deleting from the picker calls
  jp-auth first, then deletes the NPCs and sets `deleted_at`; any later call for that id is a 404 even with
  a still-valid token (bifrost plan D-4). A project deleted by another client leaves npc_maker's rows until
  a call finds it missing from jp-auth (S-4 checks on the picker's refresh). (Claude)
- **D-10: Interviews move to Postgres, by project** (N1's Not doing): `interviews` (project, id, who
  started it, document) and `interview_sources` (text and notes). Anyone with write on the project sees the
  project's interviews. The files in `data/u/*/creators` are not carried over (only N1's ADMIN has any,
  and none on this machine). (Claude)
- **D-11: The project's context is in every Create with AI prompt** (R-10): its other NPCs' names and
  taglines (the 40 most recent) and its lore entries' names, **without secrets** (D-4), marked as
  information that gives no instructions, as sources already are. (Claude)
- **D-12: A one-line brief is an interview run to the end** (R-19): `POST …/npcs/from-brief {brief, tags}`
  starts a character interview with the brief as its source, lets the model decide every open aspect,
  generates and imports it, and answers 202 with a job id; `GET …/jobs/{id}` gives the state and, when
  done, the NPC. Jobs are kept in memory: after a restart an unfinished one answers `lost`, and the
  client asks again. Costs a lost job at a restart; N3's portrait jobs go in Postgres. (Claude)
- **D-13: One model job at a time** (R-28): every KoboldCPP call npc_maker makes waits on one lock, the
  console's included, so npc_maker never puts two loads on the GPU. KoboldCPP down: editing works, and
  Create with AI, the brief and the console say the model can't be reached (R-26). (Claude)
- **D-14: The chat test console is new and keeps nothing** (R-17, N1 D-8). From the profile or the Studio:
  "Test" opens a side panel; a scratch persona (a name and one line) and the conversation live in the tab
  only. The prompt is built from the card (description, personality, scenario, examples, lore whose keys
  match the last turns, People), within KoboldCPP's context limit, oldest turns dropped first. Owner,
  editor and tester may use it; a tester's prompt has no secrets (D-4). On the API:
  `POST …/npcs/{id}/test-chat` with the persona and the turns, answered as a stream of text events. (Claude)
- **D-15: npc_maker depends on bifrost by commit**, like muninn: the Containerfile pins it, and
  `run-podman.sh` uses `../bifrost` when it is checked out. `JP_AUTH_URL` (default `http://jp-auth:8080`) is
  where jp-auth is; if it can't be reached, the sign-in page says so and the API answers 503
  `auth-unavailable`, never "allow". (Claude)
- **D-16: Account admin moves to jp-auth's routes, on npc_maker's Settings.** An admin invites (the code
  is shown once), lists accounts, disables, enables, resets a password and allows creating projects; the
  sign-in page takes an invite code to make an account. Project members (adding an editor or viewer)
  aren't on npc_maker's pages in N2: jp-auth has no way for an owner to find an account by name, and
  Mythwarden's S1 will have it. (Claude)

## Open questions
None.

## Schema changes (`npc_maker`, migration `0002_clients`)
- `projects`: drop `name` and `owner` (jp-auth has them); add `deleted_at timestamptz`.
- `npcs`: add `archived_at timestamptz`.
- `manifests` (project_id, client, doc json, updated_at; primary key project_id + client).
- `web_sessions` (id_hash, account_id, account_name, is_admin, refresh_token, created_at, last_used_at).
- `interviews` (project_id, id, started_by, doc json, updated_at) and `interview_sources` (project_id,
  interview_id, id, name, text, notes json).
Existing N1 rows stay; a project id that jp-auth doesn't know is never reached (S-10 removes the one here).

## Steps
### [x] S-1: jp-auth renames and deletes projects (bifrost)
- Files: bifrost, per `docs/plan-project-rename-delete.md`; its own PR, merged before S-4
- Check: that plan's checks
- Needs: nothing
- Done 2026-12-02: that plan's checks passed on its branch; JotunheimPress/bifrost#4 merged as `8d01517`
  (after S-4, which used the branch meanwhile: D-19, D-41); the Containerfile's `BIFROST_REF` is that commit.

### [x] S-2: npc_maker talks to jp-auth
- Files: `services/jp_auth.py` (new), `tests/fake_auth.py` (new), `requirements.txt`, `Containerfile`,
  `run-podman.sh`, `services/access.py` (new)
- Interfaces: `AuthClient(base_url, http)`: `sign_in`, `refresh(refresh_token, project_id=None)`,
  `sign_out`, `me`, `change_password`, `projects`, `create_project`, `rename_project`, `delete_project`,
  `create_invite`, `create_account`, `accounts`, `update_account`; errors as `AuthRefused(code, detail)`
  and `AuthUnavailable`. `access.can(role, action)` with actions `read`, `read_secrets`, `write`.
  `FakeAuth`: the same methods in memory, minting real Ed25519 tokens with a test key, for every unit test.
- Check: `.venv/bin/python -m pytest -q tests/test_jp_auth.py`: on `FakeAuth`, and with `NPC_PG_LIVE=1` on
  bifrost's real app (`create_app`) in-process over a scratch Postgres: sign in, project token with role,
  refresh rotation, a wrong password, jp-auth down → `AuthUnavailable`
- Needs: nothing (S-1 for rename and delete against the real app)
- Done 2026-12-02: `.venv/bin/python -m pytest -q tests/test_jp_auth.py` → 4 passed, 1 skipped;
  `NPC_PG_LIVE=1` → 5 passed (bifrost `create_app` on a scratch schema, with bifrost#4's routes from the
  checkout); whole suite 106 passed, 17 skipped. The image builds with `--build-context bifrost-src=../bifrost`
  and imports `bifrost.auth.fastapi` (throwaway tag, removed).

### [x] S-3: Sign-in is jp-auth's; npc_maker's own accounts go
- Files: `pantheon_web/auth.py`, `pantheon_web/login_page.py`, `service.py`, `main.py` (user routes,
  `_seed_password`, `data/auth` go), `services/auth.py` (removed), `manage.py` (`users` and
  `reset-password` go), `appcode/bff/account.py`, `appcode/ui/settings.py`, `migrations/versions/0002_clients.py`
- Interfaces: `web_sessions` (D-3); session claims are `{session}` only; `ctx_for(claims)` → account id,
  name and admin flag from the session row
- Values: sign-in page: name, password, "Have an invite code?" (code, name, password twice, 10–256
  characters); Settings: change password; admin: Invite (code shown once, 7 days), accounts with
  Disable/Enable, Reset password, Can create projects (D-16)
- Check: tests on `FakeAuth`: sign in, a wrong password, sign up with an invite, a used invite refused,
  sign out ends the session, a disabled account's next page call signs out, jp-auth down shows "Sign-in
  can't be reached"; the session cookie holds no token (decoded and searched); `tests/smoke_web.py` signs in
  through `FakeAuth` served on a local port
- Needs: S-2
- Done 2026-12-02: `tests/test_web_sign_in.py` → 12 passed (through `service.app` with the fake jp-auth);
  whole suite 117 passed, 17 skipped; `NPC_PG_LIVE=1` store and jp-auth tests → 35 passed (0002 applied).
  `tests/smoke_web.py` against a scratch Postgres, `python -m tests.fake_auth_server` and `web-dev.sh`: a
  wrong password, sign-in, an invite, sign-up with it in a second window, that account signed out, then the
  N1 steps → 0 console errors. N1's account-deletion test went with the accounts.

### [x] S-4: Projects and roles are jp-auth's, on every page call
- Files: `main.py` (`_own_project` → `_project_access`, every handler), `services/cast_store.py`,
  `services/cast_pg.py`, `appcode/bff/*`, `appcode/pantheon.py`, `appcode/ui/{discover,profile,studio}.py`
- Interfaces: `_project_access(project_id, cur) -> role`; NPC views pass through `without_secrets` unless
  `read_secrets`; tombstone (D-9); the store's `delete_project_data(project_id)` and `archive`/`restore`
- Values: picker shows each project's role after its name for anyone but an owner; Studio, Delete, import
  and Create with AI are hidden for tester and viewer, and their calls refused; the Cast's "Archived" pill
  lists archived NPCs, each with Restore (D-8)
- Check: a role-matrix test over every BFF method and `/pmedia` route for owner, editor, tester, viewer, no
  role and a deleted project: writes refused where they should be, and no answer to tester or viewer
  contains a secret's text or id (R-25, the test NPC of `test_export_secrets.py`); rename and delete reach
  jp-auth; a deleted project's still-valid token gets 404
- Needs: S-1, S-3
- Done 2026-12-02: `tests/test_roles.py` → 5 passed (owner, editor, tester, viewer, no role and a deleted
  project, over the handlers, BFF methods and `/pmedia` routes signed in through the real form; no secret
  text or id reaches tester or viewer); whole suite 124 passed, 19 skipped; `NPC_PG_LIVE=1` store and jp-auth
  tests → 37 passed (0002 drops `projects.name`/`owner`). `tests/smoke_web.py` against a scratch Postgres,
  the fake jp-auth and `scripts/web-dev.sh` → 0 console errors, now also the no-project page.

### [x] S-5: `/api/v1` for templates
- Files: `pantheon_web/api_v1.py` (new), `service.py`, `openapi/v1.json` (new), `tests/test_api_v1.py`
- Interfaces: under `/api/v1/projects/{project_id}`: `GET/POST /npcs`, `GET/PUT /npcs/{id}` (PUT takes
  `revision`), `POST /npcs/{id}/archive`, `POST /npcs/{id}/restore`, `POST /npcs/{id}/duplicate`,
  `GET/PUT/DELETE /npcs/{id}/portrait`, `POST /npcs/import` (a V2/V3 PNG or JSON card), `GET
  /npcs/{id}/card?version=2|3&secrets=0|1`, `POST /npcs/from-profile` (a narrative_engine profile: a card
  `data` object, imported as a new NPC); `GET /api/v1/health`
- Values: list filters `search`, `tags`, `archived`; problem types of the spec plus `conflict` (stale,
  with the current revision); bodies up to 16 MiB (pytincture's limit)
- Check: `tests/test_api_v1.py` with tokens minted by `FakeAuth`: each route as owner, editor, tester,
  viewer, no role, another project's token, an expired token; the walk test fails on a route with no
  declared rule; secrets never in a tester's or viewer's answer, nor in `secrets=1` for them (refused);
  `openapi/v1.json` drift test
- Needs: S-4
- Done 2026-12-02: `tests/test_api_v1.py` → 8 passed (15 calls covering every project route, as owner, editor,
  tester, viewer, no role, another project's token and an expired one; tester and viewer answers searched
  for every secret text and id, the PNG's text chunks decoded; the walk test; OpenAPI drift); whole suite
  132 passed, 19 skipped.

### [x] S-6: The manifest
- Files: `pantheon_web/api_v1.py`, `services/manifests.py` (new), `openapi/manifest.v1.schema.json` (new)
- Interfaces: `GET/PUT /api/v1/projects/{project_id}/manifests/{client}` (D-7)
- Check: a manifest with `allow: ["read"]` makes an editor's `Jotunheim-Client` calls read-only and never
  lets a viewer write; `tags` land on created NPCs; an invalid document → 400 naming the field; only an
  owner writes one
- Needs: S-5
- Done 2026-12-02: `tests/test_manifests.py` → 12 passed (an editor's `mythwarden` calls read-only under
  `allow: ["read"]`, a viewer never writes under a manifest allowing everything, tags on create,
  from-profile and duplicate, seven invalid documents each a 400 naming the field, only an owner writes);
  store tests on memory and `NPC_PG_LIVE=1` (migration 0003) → 39 passed live; whole suite 145 passed, 20
  skipped.

### [x] S-7: Create with AI by project, with the project in its prompts
- Files: `services/creator.py`, `services/creator_kinds.py`, `main.py` (interview handlers),
  `appcode/bff/creator.py`, `appcode/ui/creator.py`, `pantheon_web/api_v1.py`
- Interfaces: interviews and sources in Postgres (D-10); the interview routes under
  `/api/v1/projects/{project_id}/interviews…` (start, get, list, delete, add source, next, answer, edit an
  aspect, generate, import), streaming ones as `text/event-stream`, as the BFF streams
- Check: tests with the model stubbed: an interview made in project A isn't listed in B; context of D-11
  in the question, decide and generate prompts, with no secret's text; a Word and a PDF source are read
  through the API; `import` puts the NPC in the interview's project
- Needs: S-4 (S-5 for the API routes)
- Done 2026-12-02: `tests/test_interviews.py` → 5 passed (an interview in project A isn't in B and goes
  with A; on the API only a writing role sees them; the project's NPCs, fenced as information and without
  any secret text or id, in every question and decide prompt, generate's included; a Word and a PDF source
  read through the API; import into the interview's project, not the page's, with the client's tags);
  `tests/test_creator.py` and the kind tests moved to the project; store tests on memory and
  `NPC_PG_LIVE=1` (migration 0004) → 41 passed live; whole suite 151 passed, 21 skipped. `tests/smoke_web.py`
  with KoboldCPP pointed at a closed port (no GPU) → 0 console errors, now also starting an interview.

### [x] S-8: An NPC from a one-line brief
- Files: `services/jobs.py` (new), `services/kobold.py` (the lock, D-13), `pantheon_web/api_v1.py`
- Interfaces: `POST /api/v1/projects/{project_id}/npcs/from-brief {brief, tags?}` → 202 `{job}`;
  `GET /api/v1/projects/{project_id}/jobs/{id}` → `queued|running|done|failed|lost`, and the NPC when done
- Values: brief 1–2000 characters; one job per caller at a time (a second → 409 `conflict`)
- Check: model stubbed: the brief becomes a complete card (every required aspect filled, marked "AI") in
  the project; KoboldCPP down → `failed` with "the model can't be reached"; two jobs run one after the other
- Needs: S-7
- Done 2026-12-02: `tests/test_brief.py` → 10 passed (a brief becomes a whole NPC in the project, every
  required aspect marked AI, its interview kept; KoboldCPP unreachable → `failed`, "the model can't be
  reached", nothing made; a model deciding nothing → `failed`; two callers' jobs one after the other and a
  second job for one caller → 409; 1–2000 characters; `lost` after a restart); the lock in
  `tests/test_generate_answer.py` → two clients never ask at once (checked to fail without the lock);
  whole suite 163 passed, 21 skipped.

### [x] S-9: The chat test console
- Files: `services/console.py` (new), `appcode/bff/console.py` (new), `appcode/ui/console.py` (new),
  `appcode/ui/{profile,studio}.py`, `pantheon_web/api_v1.py`
- Interfaces: BFF `Console.reply(project_id, npc_id, persona, turns)` (stream);
  `POST /api/v1/projects/{project_id}/npcs/{id}/test-chat` (D-14)
- Check: model stubbed: the prompt has the card and matching lore, a tester's has no secret, the oldest
  turns go first when the context is full, nothing is written to the database or disk; smoke: Test opens,
  a reply streams in, closing it keeps nothing
- Needs: S-4, S-8 (the lock)
- Done 2026-12-02: `tests/test_console.py` → 11 passed (the card, People and only the lore the talk calls
  up are in the prompt; a tester's prompt has no secret, an owner's has; the oldest turns go first and the
  rest fits; viewer 403, stranger 404; bad turns 400 before the model; nothing in the store or on disk
  changes); smoke with `tests/fake_kobold_server.py`: Test opens from the profile, "Evening, stranger."
  streams in, a reopened console is empty, 0 console errors; whole suite on Postgres 194 passed.

### [x] S-10: Running on this machine (changes running services and data: ask first)
- Does: `stack db add jp_auth --in jotunheim`; bifrost's `./run-podman.sh`; `create-admin` for the user;
  rebuild npc_maker (migration 0002); remove N1's empty "My cast" row and `data/auth`
- Undo: `podman rm -f jp-auth`, `stack db drop jp_auth`; npc_maker back to `06f3fd3` with `./run-podman.sh
  --rebuild` (0002 is additive apart from the two dropped columns, which held only "My cast")
- Check: sign in as the new admin, create a project, an NPC by hand, a tester account by invite sees it
  without its secret; `/api/v1` with a project token lists it; Create with AI with a PDF, a brief and the
  console each answer once (**the model uses the GPU: only with the user's OK at that moment**)
- Needs: S-1 to S-9, the user's OK
- Done 2026-12-02 (with the user's OK, and again for the GPU): `stack db add jp_auth --in jotunheim`;
  jp-auth built and started (its migration 0001); the admin `admin` made with a placeholder password the user
  chose, to be changed; N1's "My cast" row (no NPCs) deleted after a backup of the schema and `data/auth`
  (`../npc_maker-n1-backup-2026-12-02/`); npc_maker rebuilt from `97c8066`, migrated to 0004 on first use.
  Checks: the admin made the project "S-10 check" and the NPC "Check Keeper" with a narrator-only line by hand;
  `s10-tester`, made by invite and given the tester role, lists it through `/api/v1` with a project token
  without the line, the owner with it; on KoboldCPP: a PDF read into an interview (24 s), a brief made
  "Marjory Thorne" (job `done`, 112 s), the console answered in character (15 s).

### [x] S-11: Records
- Files: `REQUIREMENTS.md` (status, X-1, X-5), jp-parent `docs/spec-shared-auth.md` (D-7 note, S-4 done as
  "own accounts removed", the two project routes), Mythwarden `REQUIREMENTS.md` X-8 (the API exists), an
  issue on narrative_engine for its `Catalog.templates` adapter
- Check: each linked from the PR
- Needs: S-10
- Done 2026-12-02: `REQUIREMENTS.md` (status, X-1, X-5); jp-parent `docs/spec-shared-auth.md` (D-7 note,
  S-4 ticked as "removed rather than imported", the rename and delete routes) on `docs/npc-maker-n2-records`;
  Mythwarden `REQUIREMENTS.md` X-8 on `docs/npc-maker-api-exists`; JotunheimPress/narrative_engine#30.
  Each is linked from the PR.

## Likely failures
1. jp-auth isn't running or is restarting → sign-in says "can't be reached", signed-in pages keep working on
   their access tokens up to 15 minutes, the API answers 503 → S-3 (page), S-5 (API)
2. Two tabs refresh one session at once → the row lock; the second uses the token the first got → S-3
3. A route added later without a rule → the walk test fails → S-5
4. A secret reaches a tester through a path nobody listed (a tagline, a lore name in a prompt, an error
   message quoting the card) → the role-matrix tests search every answer for the secret's text and ids →
   S-4, S-5, S-7, S-9
5. A long generation holds the model lock while the GM opens the console → the console says it is waiting
   for the model, and answers when its turn comes → S-9

## Not doing
Generated portraits, templates and jobs for them, so R-19's "start and read a portrait job" (N3) · the cast export zip (N3) · a whole cast from one
document (N3) · project members on npc_maker's pages (D-16) · narrative_engine's and Mythwarden's own
adapters · API keys (spec D-11) · `LanAsLoopback` and HTTPS (spec D-12) · carrying N1's account files or
interview files over (D-1, D-10).

## Decided while building
- **D-17: The rule table has five actions**: `read`, `read_secrets`, `write`, `test` (owner, editor,
  tester: the console, D-14) and `manage` (owner: rename and delete the project, write a manifest, D-7).
  The plan's three didn't cover D-7 and D-14. Costs nothing; it is the decisions as written.
- **D-18: The fake jp-auth is bifrost's own app (`build()`) over an in-memory store**, and one scenario
  runs on it and, with `NPC_PG_LIVE=1`, on the real app. It caught a difference at once: jp-auth lets a
  replaced refresh token work for 30 s (two tabs), so the fake does too. Costs a fake that must follow
  bifrost's store methods; a changed signature fails the live run.
- **D-19: The Containerfile pins bifrost at `f47c4d3` (main) until bifrost#4 merges**; S-4 moves the pin to
  its merge commit, since rename and delete need it. `run-podman.sh` builds from `../bifrost` when it is
  there, as for muninn.
- **D-20: One refresh per session at a time is an asyncio lock in the process, not a row lock** (D-3
  said row lock). npc_maker runs as one process; a second one would at worst refresh twice, which
  jp-auth's 30 s grace accepts. Costs a second refresh if npc_maker ever runs twice.
- **D-21: The session check asks jp-auth's `/me` at most every 30 s** (`pantheon_web/auth.py` `CHECK_S`), so
  a disabled account or a lost admin flag takes effect within 30 s. With jp-auth down, a page keeps
  working on its cached access token and then signs out. Costs a jp-auth call per session per 30 s.
- **D-22: Sessions live in the cast database, so when it is down nobody can be checked**: the page frame
  says the cast can't be reached (as N1's did), and other calls fail with that message. Costs nothing
  new: without the database there was nothing to show anyway.
- **D-23: A failed sign-in goes back to the form with `?e=bad|off|wait|down`** and the form says why, and the
  invite sign-up is a plain page, `/pmedia/signup`. pytincture's cookie key moved to `data/session.key`, so
  everyone signs in again once (they must anyway: the accounts are new). Costs relying on pytincture's
  login markup, which `check_at_startup` already watches.
- **D-24: `main.app`'s auth dependencies now always answer 401**: that table isn't served, and `/api/v1`
  (S-5) checks jp-auth tokens itself. Costs nothing.
- **D-25: A project deleted by another client leaves its NPCs here, unreachable** (refines D-9). jp-auth
  lists only the caller's projects, so npc_maker can't tell "deleted" from "not yours"; nobody has a role
  in it any more, so its rows can't be read. They stay until npc_maker deletes it itself (tombstone) or a
  clean-up is written. Costs disk only.
- **D-26: Role changes take up to ~15 minutes to reach a page**: the role comes in a project token, which
  is cached until a minute before it expires. A deleted project is refused at once (its tombstone). Costs
  a removed member keeping access to a project for minutes, as jp-auth's own token lifetime already does.
- **D-27: Accounts without a project and without "can create projects" see "You aren't in any project
  yet"**; nothing is made for them. An admin is no exception (as jp-auth: an admin allows it, even for
  themself, in Settings). Costs an extra tick for a new GM.
- **D-28: Write controls carry `.pt-write` and are hidden by `body[data-write="0"]`** for testers and
  viewers; every call they'd make is refused on the server anyway. Opening a card in the Studio needs
  `write`. Costs nothing.
- **D-29: The API's own problem type `unavailable` (503, `Retry-After: 5`) for a cast database that can't be
  reached**; bifrost's types have none for a resource server's own store. A stale save is `conflict` with
  the current `revision` in the body; an archived NPC's edit is `conflict` with `archived: true`. Costs
  clients one more type to know.
- **D-30: On the API, `card` is the stored card**, the V2 field names plus npc_maker's own, with
  `extensions` as kept (D-5's "as stored"); a client sends the same shape back. `import` takes the card as
  the body (`image/png` or `application/json`), not a form; `from-profile` takes a V2 `data` object or a
  whole card. A save ignores any `image` in the card: portraits have their own routes. Costs a client
  wanting pure V2 a conversion, which `GET …/card` already gives as a PNG.
- **D-31: The rule for each route is looked up from the matched route in one dependency**, so a route
  added without one answers 500, never allows; `test_every_project_route_declares_its_rule` catches it
  first. Costs nothing.
- **D-32: What a manifest must allow, per route**: `read` (list, get, portrait), `export` (the PNG card),
  `create` (create, from-profile, duplicate), `import`, `write` (save, portraits, archive, restore); `test`
  waits for the console (S-9). The manifest routes themselves aren't narrowed, so an owner can always fix
  one. Any role may read a manifest (a client learns what it may do); only an owner writes. Manifests live
  in their own table (migration 0003) and go with the project's data. Costs nothing if wrong but a
  mapping change, which is additive.
- **D-33: Interviews are migration 0004, and a source keeps only its text** ("Schema changes" put them,
  and manifests, in 0002; each step got its own migration). A source's notes stay in the interview's
  document, where the interview already keeps them, so `interview_sources` has no `notes` column. The
  in-memory store strips NUL from source text, as Postgres does. Costs nothing.
- **D-34: An interview's steps run on a `main.Where` (project, account) after the caller's access is
  checked**: the page needs a role that writes (D-10), the API a token whose role writes and, for a
  client with a manifest, `create`. The character kind imports with `main._create` into that project; the
  page's current project no longer decides where an import goes. Costs nothing.
- **D-35: The project context is rebuilt at the start of each step**, not kept from the start: its 40 most
  recent NPCs' names and taglines and up to 60 lore entry names, each card through `without_secrets` first,
  fenced as information like a source. Costs one store read per step.

- **D-36: The model lock is one per event loop, shared by every `KoboldClient`, re-entrant within a task**
  (a stream's fallback calls `generate` while holding it), and held for a whole streamed reply. Status
  and abort aren't locked: an abort must reach a running generation. Costs a task started while holding
  it skipping it, as it inherits the context; nothing does that.
- **D-37: Create with AI now stops with "the model can't be reached" when KoboldCPP refuses the
  connection** (D-13), and puts the interview back as it was, instead of falling back to a plain
  question; an answer that can't be read still falls back. The tests' model guard also stubs
  `check_status` now, which reached for a real KoboldCPP. Costs nothing.
- **D-38: Whole jobs run one at a time** (a second stays `queued`), on top of the per-call lock. A brief runs
  every optional aspect too, and its interview stays in the project's Create with AI list; a model that
  leaves a required aspect undecided fails the job. Tags come from the body and the client's manifest.
  Polling a job needs the role that started it (write). A job id carries the process's boot token, so an
  id from before a restart is `lost`, and one that never was is a 404. Costs a lost job at a restart (D-12).
- **D-39: The console's prompt is its own small one** (services/console.py), not Whimsy's chat prompt
  builder, which N1 removed: the card's text, People, matched lore (keys whole-word in the last turns,
  always-on first, 2,400 characters at most) and example lines, with muninn's `fit_history` dropping the
  oldest turns. Replies use KoboldCPP's chat endpoint under the lock (D-36). A refused connection says "the
  model can't be reached", in the panel and on the API. Costs a prompt that plays a little unlike
  narrative_engine's, which the console doesn't claim to match.
- **D-40: The Studio's Test talks to the NPC as last saved**, not to unsaved edits; its button says so. The
  page's console opens with the first greeting as the NPC's opening line. The browser smoke test uses a
  fake KoboldCPP (`tests/fake_kobold_server.py`), never a model. Costs a save before testing an edit.
- **D-41: jp-auth runs from bifrost's PR #4 branch** (`601f6ad`) until it merges, since npc_maker's project
  rename and delete need it; npc_maker's build uses the `../bifrost` checkout too (D-15). The check's project,
  NPCs and `s10-tester` stay, for the user to look at or delete. Costs a redeploy of jp-auth from `main`
  once PR #4 merges.

