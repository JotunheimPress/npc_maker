# npc_maker: portrait presets

Status: approved 2026-12-03

Admins keep a library of portrait presets for the whole npc_maker, where they can create, edit and delete
them. It ships with two presets for the same look: **Cinematic Aristocratic Fantasy** on FLUX.2 Klein (the
default since N3 Q-1), and an **SDXL version tuned to match it**, for a machine with room only for an SDXL
model. When ComfyUI doesn't have FLUX.2, a portrait from the FLUX.2 preset is drawn with the SDXL one
automatically, and the job says so. Projects keep their own styles as today. They can make a preset their
default, or copy one and change the copy.

## Today
- npc_maker `eff1a45` (N3, `N3_PLAN.md`). Portrait templates are per project. `services/portrait_templates.py`
  defines the document (`check`, `json_schema`, `PROFILES` for sdxl, zimage and flux2) and the one built-in
  `_BUILT_IN` (`BUILT_IN_ID = "builtin.cinematic_aristocratic_fantasy"`, FLUX.2 Klein since D-22).
  The built-in lives in code, can't be changed, and every project lists it first.
- Store: table `portrait_templates (project_id, id, doc, revision, is_default)` (migration `0005`). There is
  at most one default per project, and with none the built-in is the default (`main.default_template`,
  `template_for`). Main's template functions are at `main.py:1139–1315`; the API routes are
  `/api/v1/projects/{id}/portrait-templates…`.
- Candidates keep `template_id` (often `BUILT_IN_ID`), plus the family and checkpoint used.
- `draw_portraits` (`main.py`) checks the files with `client.check(graphs.needs(...))`. A missing file is
  `comfy.NotInstalled`, and the job fails.
- The compiler (`services/portrait_prompt.py`) writes long prose blocks. SDXL reads the prompt through CLIP
  in 77-token chunks and weighs the first one most. At N3 S-8 SDXL drew Wren's grey braid blonde: the hair
  came after about 60 tokens of style.
- Admins: jp-auth accounts with `is_admin` (`main.Person.role == "admin"`, `main.require_admin`; the
  Settings page shows admin sections). Project tokens don't carry it; `AuthClient.me(access)` does.

## Decisions
- **D-1: Presets are app-wide rows, and admins manage them** (the user, 2026-12-03). New table
  `portrait_presets (id, doc, revision, updated_at)`, with no project. Every project sees every preset in its
  style list, marked as a preset. Owners and editors can make one their default or copy one; only an admin
  can change one. Projects' own templates are as today.
- **D-2: The FLUX.2 preset keeps the id `builtin.cinematic_aristocratic_fantasy`.** Candidates, API
  clients and projects that already point at the built-in keep working, with nothing to move. The SDXL
  preset is `builtin.cinematic_aristocratic_fantasy_sdxl`. Both are seeded by migration `0007` from the
  code as it is then. Seeding happens once: a preset an admin deletes doesn't come back on restart. (Claude)
- **D-3: A project's default is its own template, else its chosen preset, else the FLUX.2 preset.** A new
  nullable `projects.default_preset` holds the chosen preset. If every preset is deleted, the code's
  built-in is still used, so a portrait never fails for want of a style. (Claude)
- **D-4: "Use SDXL when FLUX.2 isn't there" is a template field** (the user, 2026-12-03).
  The template document gains an optional `fallback`: a preset id to draw with when this template's model
  files aren't installed. This is additive to schema v1. The FLUX.2 preset ships with
  `fallback: <the SDXL preset>`. Only one step is taken, never a chain. The job's result and its candidates
  say what was used ("drawn with SDXL: FLUX.2 Klein isn't installed"). (Claude for the shape)
- **D-5: SDXL gets its own prompt layout.** For `family == "sdxl"`, the compiler writes the identity first,
  as short comma phrases: name, age, hair, eyes, build, face, clothing, and the first sentence of the
  personality. All of it goes in the first CLIP chunk (≤ 70 tokens by a word-piece estimate), with the style
  after it. FLUX.2 and Z-Image keep the prose. The layout is the compiler's choice by family, not a
  template field: the GM shouldn't have to know CLIP. (Claude)
- **D-6: The SDXL preset's starting values** follow Juggernaut XL's published guidance, tuned at S-5:
  832 × 1216, 35 steps, `dpmpp_2m_sde` / `karras`, CFG 4.5, the brief's SDXL negative. The style is the
  same as the FLUX.2 preset's. (Claude; the user judges the result at S-5)
- **D-7: Preset CRUD on the API too:** `/api/v1/portrait-presets`, not under a project. Any valid jp-auth
  access token can read it; writes need an admin account, checked with jp-auth (`me`). At most 20 presets,
  the same limit as a project's templates. (Claude)

## Open questions
- **Q-1:** Is the tuned SDXL preset close enough to the FLUX.2 one? The user decides at S-5 from samples of
  the same NPCs on both. S-1 to S-4 use D-6's values until then.
  **Answered 2026-12-03 (user): close enough, ship it.** D-6's values stay as seeded.

## Steps
### [x] S-1: A preset library in the store, seeded with FLUX.2 and SDXL
- Files: `migrations/versions/0007_portrait_presets.py`, `services/cast_store.py`, `services/cast_pg.py`,
  `services/portrait_templates.py` (`PRESETS`: the two seed documents), `main.py`, `tests/test_presets.py`
- Interfaces: store `presets() -> [Template]`, `preset(id)`, `put_preset(id, doc, revision)`,
  `delete_preset(id)`, `project_default_preset(project_id) -> Optional[str]`,
  `set_project_default_preset(project_id, id|None)`. Main: `portrait_templates(project_id)` lists the
  presets (`"preset": true`, and `"built_in": true` kept for N3 clients) and then the project's own;
  `template_for` and `default_template` follow D-3.
- Values: ids `builtin.cinematic_aristocratic_fantasy` (FLUX.2) and `builtin.cinematic_aristocratic_fantasy_sdxl`;
  at most 20 presets; preset ids for new ones `preset.<uuid hex>`
- Check: `pytest tests/test_presets.py`:
  - a new store has the two presets;
  - deleting one survives a restart (it isn't re-seeded);
  - a project with no default draws with FLUX.2;
  - a chosen preset becomes the default, and a project's own default template wins over it;
  - with every preset deleted, the code's built-in is used;
  - N3's tests still pass unchanged apart from the list's new `preset` field.
  - `NPC_PG_LIVE=1` store tests pass, migration 0007 included.
- Needs: nothing
- Ticket: JotunheimPress/jp-parent#69
- Done 2026-12-03: `tests/test_presets.py` 5 passed and the preset tests in `tests/test_cast_store.py`;
  whole suite 338 passed (N3's template tests changed only for the second preset in the list);
  `NPC_PG_LIVE=1 … tests/test_cast_store.py` 45 passed: migration 0007 seeds the two, and a deleted preset
  stays deleted after migrating again.

### [x] S-2: The SDXL fallback when FLUX.2 isn't installed
- Files: `services/portrait_templates.py` (`fallback` in `check` and `json_schema`),
  `openapi/portrait_template.v1.schema.json`, `main.py` (`draw_portraits`), `pantheon_web/api_v1.py`
  (`JobOut.note`), `appcode/ui/studio.py` (the note shown), `tests/test_presets.py`
- Interfaces: template `fallback: Optional[str]` (a preset id); job result `note`; a candidate's
  `template_id`, family and checkpoint are those actually used
- Check: on the fake ComfyUI with no FLUX.2 files:
  - a FLUX.2 preset job ends `done` with SDXL candidates and the note;
  - with FLUX.2 there, no fallback is used;
  - a fallback that is also missing fails, naming both;
  - a fallback naming a deleted preset fails plainly;
  - a template whose fallback points at itself, or at a non-preset, is refused when saved.
- Needs: S-1
- Ticket: JotunheimPress/jp-parent#70
- Done 2026-12-03: `tests/test_presets.py` → 10 passed. On the fake ComfyUI with no FLUX.2 files, the
  default job ends `done` with SDXL candidates (`template_id` the SDXL preset) and the note "drawn with
  Cinematic Aristocratic Fantasy (SDXL): flux-2-klein-4b.safetensors isn't installed". With FLUX.2 there, no
  note. Both missing fails naming both files; a deleted fallback says "its fallback preset is gone"; an unknown
  or non-preset fallback and a self fallback are refused with `field: fallback`. Whole suite 343 passed.

### [x] S-3: An SDXL prompt layout that puts the person first
- Files: `services/portrait_prompt.py`, `tests/test_portrait_prompt.py`
- Interfaces: `compile` unchanged; the layout is chosen by `template["model"]["family"]`
- Values: identity phrases in the first ≤ 70 estimated tokens (words + punctuation); empty fields left out
- Check: `pytest tests/test_portrait_prompt.py`:
  - for SDXL, the name, age, hair and eyes all fall within the first 70 estimated tokens;
  - the style comes after them;
  - nothing is a placeholder;
  - FLUX.2 and Z-Image prompts are byte-for-byte what they were;
  - a GM's edited prompt is used as given.
- Needs: nothing
- Ticket: JotunheimPress/jp-parent#71
- Done 2026-12-03: `tests/test_portrait_prompt.py` → 19 passed:
  - For SDXL, the name, age, hair, eyes and clothing are in the first line, within 70 estimated tokens
    (its closing "." included); the style comes after.
  - Long looks are cut to fit, the build and face before the clothing.
  - A name-only card reads cleanly.
  - FLUX.2 and Z-Image prompts are byte-for-byte what `master` gave.
  - A GM's edited prompt reaches the SDXL graph as given.
  - Whole suite 349 passed.

### [x] S-4: Admins manage presets, on the page and the API
- Files: `pantheon_web/api_v1.py` (`/api/v1/portrait-presets`, `/{id}`), `appcode/bff/portraits.py`,
  `appcode/ui/settings.py` (a "Portrait presets" section for admins, using the Portrait style editor),
  `appcode/ui/portraits.py` (presets marked; Copy and Make default for them; Edit only for admins, which
  goes to Settings), `openapi/v1.json`, `README.md`, `tests/test_presets.py`, `tests/test_api_walk.py`,
  `tests/smoke_web.py`
- Interfaces: `GET /api/v1/portrait-presets`, `POST` (201), `GET|PUT|DELETE /api/v1/portrait-presets/{id}`
  (PUT with `revision`; a stale one is a 409); `PUT /api/v1/projects/{id}/portrait-templates-default`
  accepts a preset id
- Check:
  - Admin create, edit, delete pass; a non-admin gets 403 on every write; no token gets 401.
  - A preset deleted while it is a project's default leaves that project on FLUX.2 (D-3).
  - The walk test covers the new routes.
  - Smoke: an admin makes a preset in Settings; a project picks it as its default; a non-admin sees no
    edit; 0 console errors.
- Needs: S-1, S-2
- Ticket: JotunheimPress/jp-parent#72
- Done 2026-12-03:
  - `tests/test_presets.py` → 13 passed: an admin makes, edits (409 on a stale revision), and deletes a
    preset that every project then sees. Owners, editors and viewers get 403 on writes and can still read;
    no token or an expired one gets 401. The page's calls refuse a GM and let an admin.
  - `tests/test_api_walk.py` walks the five preset routes.
  - Whole suite 358 passed.
  - Browser smoke on scratch services (fake jp-auth, KoboldCPP and ComfyUI): both presets are listed and
    marked on Portrait style; Settings → Portrait presets → copy, save, delete works; 0 console errors.

### [x] S-5: On this machine (changes the running service and data, and uses the GPU: ask first)
- Does:
  - Rebuild npc_maker (migration 0007).
  - Then, **only with the user's OK at that moment**: the same two NPCs (Wren from N3, and one man in
    armour), each on the FLUX.2 preset and the SDXL preset, side by side.
  - Tune the SDXL preset's values with the user until they call it close enough (Q-1), and seed the final
    values in the code.
  - Check the fallback on the real ComfyUI with a copy of the FLUX.2 preset whose checkpoint name isn't
    installed.
- Undo: npc_maker back to `eff1a45` with `./run-podman.sh --rebuild` (0007's downgrade drops the table and
  the column)
- Check:
  - Times and VRAM are written down.
  - The user answers Q-1.
  - The fallback job's candidates are SDXL, with the note.
- Needs: S-1 to S-4, the user's OK
- Ticket: JotunheimPress/jp-parent#73
- Done 2026-12-03, with the user's OK for the rebuild and the GPU:
  - Rebuilt from `5ed5a80`; `GET /api/v1/portrait-presets` lists the FLUX.2 and SDXL presets.
  - Same seed (424242), one picture each:
    - Wren: FLUX.2 12.2 s, SDXL 41.6 s.
    - Captain Idris Moor: FLUX.2 17.2 s, SDXL 40.6 s.
  - SDXL keeps the look: tailoring, palette, rim light, and Wren's face, braid, spectacles and coat. It drops
    her apron and ink smudge and gives her a library-like room.
  - Fallback: a FLUX.2 copy naming `flux-2-missing.safetensors` drew with SDXL in 36.6 s, with the note
    "drawn with Cinematic Aristocratic Fantasy (SDXL): flux-2-missing.safetensors isn't installed". The copy
    was deleted afterwards.
  - Q-1 answered: close enough. No tuning.
  - The candidates were discarded: nothing was approved on the NPCs.

## Likely failures
1. An admin deletes the FLUX.2 preset that most projects use → those projects draw with the code's
   built-in (D-3), not an error → S-1's check.
2. A project's default template names a fallback preset that is later deleted → the job fails, saying
   "its fallback preset is gone", and the template still saves and lists → S-2's check.
3. The SDXL identity block runs past CLIP's first chunk with long look fields → each phrase is cut to fit,
   identity before clothing → S-3's check.
4. Two admins edit one preset → the second save is a 409 with the current revision → S-4's check.
5. The SDXL preset still doesn't look like FLUX.2 on some faces → its values are tuned at S-5 and
   recorded; no promise of identical pictures → S-5.

## Not doing
- No per-account presets, and no sharing of a project's template into the library (copy by hand).
- No automatic fallback for other families (Z-Image), or any chain of fallbacks.
- No new families or models; only what is installed today.

## Decided while building
- **D-8: S-5's man was Captain Idris Moor from N3's cast, not a new man in armour.** He was already in the
  "N3 check" project; making a new NPC would only have added test data. Cost if wrong: armour on SDXL is
  untested; the user judged the style from these.
- **D-9: VRAM wasn't measured again at S-5.** N3's S-8 measured the same checkpoints on this GPU (SDXL lowest
  free 89294 of 96035 MiB; FLUX.2 Klein in N3_PLAN.md). The presets change only settings, not models. Cost
  if wrong: none expected; one `system_stats` poll would show it.
- **D-10: the admin check takes a project token.** jp-auth's `me` answers for any of the account's access
  tokens, so the script and the API need no separate account token. Cost if wrong: an admin would get 503
  or 403 with a project token, which S-5 showed doesn't happen.
