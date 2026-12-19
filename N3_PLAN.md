# npc_maker N3: portraits and casts from documents

Status: approved 2026-12-02

A GM gets portraits that match across a project's cast, made on this machine's ComfyUI from each NPC's
looks and the project's style; a whole cast drafted from one document; and a cast exported as one file
that any project, here or in Mythwarden, imports. Everything is on `/api/v1` too, so Mythwarden's own
screens can do it (R-20). This is delivery stage N3 of `REQUIREMENTS.md` (section 8): R-9, R-13, R-14,
R-15, R-22, the portrait, export and import parts of R-19 and R-20, and R-25 and R-28 for all of it.

## Today
- npc_maker `a0f0d2d` (N2, `N2_PLAN.md`). Postgres schema `npc_maker` (migrations `0001`–`0004`); NPCs
  with an optional uploaded portrait in `npcs.portrait` (bytes + type, ≤ 8 MiB, cleaned by
  `services/portraits.py`); roles from jp-auth (`services/access.py`); `/api/v1` in `pantheon_web/api_v1.py`
  (rules per route, problem+json, manifests narrowing a client); jobs in memory (`services/jobs.py`: boot
  token ids, one unfinished job per caller, run one at a time); the model lock `services/kobold.gpu()`
  (N2 D-36), which only KoboldCPP calls take.
- **No image generation.** Whimsy's ComfyUI code was removed before npc_maker started (Whimsy 2026-11-16).
  Iguana Studio (`../iguana_studio/comfyui-auto`, public, MIT, JotunheimPress) has tested ComfyUI graph
  builders: `workflows/text2img.py` (SD 1.5, SDXL), `workflows/zimage.py`, `workflows/flux2.py`,
  `workflows/defaults.py` (`is_sdxl`, `is_zimage`, `is_flux2`), and `client.py` (`/prompt`, `/history`,
  `/view`, websocket progress).
- **ComfyUI on this machine** (container `comfyui-local`, reached as `comfyui:8188` on ai-net, through the
  router on the host's 8189), version 0.31.1. Installed: SDXL checkpoints (`juggernautXL_ragnarokBy`,
  `realvisxlV50_v50LightningBakedvae`, `dreamshaperXL_lightningDPMSDE`, others), FLUX.2 Klein 4B
  (distilled and base), Z-Image Turbo. **No FLUX.1 Dev**, which the brief's FLUX settings assume. Iguana
  Studio uses the same ComfyUI; KoboldCPP shares the GPU.
- **The style brief**, `../companion/character_visual_style_claude_code.md` (the user's file, untracked):
  section 3 is the first preset, section 4 the portrait template, section 6 the model settings. Its Halden
  names are test fixtures and stay out of this repo's tests too.
- **A card's looks** are free text in `appearance`; age, hair, eyes and build have no fields of their own.
- **Cards out:** V2/V3 PNG and JSON per NPC (`services/card_io.py`, `GET …/npcs/{id}/card`). No cast file.
  Whimsy's `services/library_io.py` and `adventure_io.py` (`../companion`) have the zip checks and the
  upload in parts that pytincture's 16 MiB body cap needs (Whimsy CLAUDE.md, "Moving a library").
- **Create with AI** makes one NPC per interview; sources are digested by aspect (`creator.digest`).

Not touched: narrative_engine and Mythwarden code (their adapters are their own; narrative_engine#30);
Iguana Studio's code (copied from, not changed); ComfyUI's install (no models downloaded, no custom nodes).

## Decisions
- **D-1: npc_maker owns its ComfyUI graphs, ported from Iguana Studio.** (Claude) `services/comfy/` gets
  copies of the SDXL, Z-Image and FLUX.2 builders and a small async client (httpx, `/prompt`, `/history`,
  `/view`, `/interrupt`, `/queue`, `/models`), with a note of the Iguana commit they came from. D-15 of the
  requirements says npc_maker calls ComfyUI itself; depending on Iguana Studio's package would tie two
  release cycles together. Costs a fix made in one not reaching the other without a port.
- **D-2: Three model profiles ship: SDXL (Juggernaut XL), Z-Image Turbo and FLUX.2 Klein 4B.** (Claude)
  They are what is installed and what Iguana Studio has tested here. The brief's FLUX.1 Dev profile isn't
  shipped (not installed). A profile names its checkpoint; if ComfyUI doesn't list it, a job fails at
  once with "`<name>` isn't installed in ComfyUI" (never a download). Which one the first preset uses is
  Q-1.
- **D-3: A portrait template is a style preset plus a model profile, per project, versioned.** (Claude)
  JSON `{"schema": "npc_maker.portrait_template", "version": 1, …}` with the brief's preset fields (medium,
  aesthetic, lighting, detail, palette, camera language, default environment, default clothing, size) and
  the profile (family, checkpoint, steps, sampler, scheduler, cfg or guidance, negative prompt, width,
  height). Stored per project with a revision; one is the project's default. A project with none uses the
  built-in `cinematic_aristocratic_fantasy` (brief section 3), which can be copied and edited but not
  changed in place. Every candidate records the template id and revision it used.
- **D-4: Looks get optional fields of their own:** age, hair, eyes, build, face, clothing, setting, in
  `extensions.pantheon.look` (so an export keeps them, as with People). (Claude) `appearance` stays the
  free text. The compiler uses them as the brief's identity fields; they win over the style (R-14), and a
  template's default clothing and setting apply only when the NPC has none. Costs one more Studio section.
- **D-5: The prompt compiler is code, not the model.** (Claude) `compile(card, template) -> {positive,
  negative, width, height}` fills the brief's section 4 layout from name, pronouns, age, tagline (as the
  role), the look fields, `appearance`, and the first sentence of `personality` as the expression. Never
  the description, lore, secrets, People or scenario (R-5, R-25). An empty field drops its whole phrase;
  no `{{…}}` or "None" can reach the text. Deterministic: the same card and template give the same
  prompt. The GM sees it and may edit it before generating; an edited prompt is kept on the candidate, not
  on the card.
- **D-6: Image jobs share the job queue and a GPU turn with the model.** (Claude) A portrait job is a
  `jobs` job (one at a time with brief jobs); while ComfyUI draws, it holds the same lock as KoboldCPP
  calls (`kobold.gpu()` becomes `services/gpu.py`'s `turn()`, re-exported for N2's callers). So
  npc_maker never asks KoboldCPP and ComfyUI at once (R-28). Other apps using ComfyUI aren't npc_maker's
  to queue. Costs Create with AI waiting while a picture draws (tens of seconds).
- **D-7: A portrait job makes 1–4 candidates; nothing becomes the portrait until the GM approves one.**
  (Claude) Candidates are stored in Postgres (`portrait_candidates`: image bytes, prompt, negative, seed,
  checkpoint, template id and revision, workflow family, created by, created at), like the portrait
  itself (N1). Approve copies one into `npcs.portrait` through the same cleaning; it replaces an existing
  portrait only by that explicit act. Unapproved candidates older than 30 days, and all of an NPC's when it
  is deleted, are removed. A job carries the caller's `request_id`; the same id within an hour returns the
  same job instead of a second one (R-15 "retried without a duplicate"). Cancel interrupts ComfyUI if it is
  drawing ours, or takes the job off the queue.
- **D-8: A whole cast from one document: list, pick, then one job per person, each ending as a generated
  interview.** (Claude) "Cast from a document" (Create with AI, and the API) reads the document as a
  source and asks the model for the people it describes (name, one line, how sure), at most 30. The GM
  ticks who to make. Each becomes a job that starts a character interview on that person, with the
  document as its source and "only this person" in its context, and runs fill and generate, as N2's brief
  does, but stops before import: the result is a **generated interview** the GM reviews in Create with AI
  and imports, which is today's draft. Costs one model run per person; ten people are ten jobs, one at a
  time.
- **D-9: The cast file is `npc_maker_cast` v1, a zip:** `manifest.json` (format, version, exported at,
  secrets included or not, the NPCs with file names, ids and revisions, no account or project id) and one
  V3 PNG card per NPC with its portrait (`cards/<n>-<slug>.png`; an NPC without a portrait gets a
  plain generated PNG, as card export does today). (requirements D-14) Without secrets is the default and
  uses `card_io.without_secrets`. Import adds new NPCs with new ids into the chosen project and never
  overwrites (R-22); a name already there gets " (2)". The archive is untrusted: Whimsy's checks (names,
  no `..` or links, caps on entries, sizes and ratio). Uploads come in parts of ≤ 8 MiB, as Whimsy's
  library import does, on the page and on the API.
- **D-10: Roles:** owner and editor make templates, generate, approve, export with secrets and import;
  tester and viewer see approved portraits only, and may export without secrets (both read). Manifest
  acts: generating and approving are `write`; export is `export`; import is `import`. No new act, so the
  manifest schema stays version 1. (Claude)

## Open questions
- **Q-1:** Which model does the first preset use by default: SDXL (Juggernaut XL), Z-Image Turbo or FLUX.2
  Klein? The user's, at S-8 from three sample portraits of the same test NPC. S-1 to S-7 use SDXL until
  then. **Answered 2026-12-03: FLUX.2 Klein** (D-22).

## Steps
### [x] S-1: Portrait templates per project
- Files: `services/portrait_templates.py` (new), `migrations/versions/0005_portrait_templates.py` (new),
  `services/cast_store.py`, `services/cast_pg.py`, `openapi/portrait_template.v1.schema.json` (new),
  `pantheon_web/api_v1.py`, `appcode/bff/portraits.py` (new), `appcode/ui/portraits.py` (new; the
  project's "Portrait style" screen)
- Interfaces: `check(doc) -> doc` raising `TemplateError(field, msg)`; `BUILT_IN` (the brief's preset with
  the SDXL profile); store `templates(pid)`, `template(pid, tid)`, `put_template(pid, tid, doc, revision)`,
  `delete_template`, `set_default_template`; API `GET/POST …/portrait-templates`, `GET/PUT/DELETE
  …/portrait-templates/{tid}`, `PUT …/portrait-templates/default` (D-3, D-10)
- Values: names 1–60 characters; at most 20 templates a project; width and height 512–1536, multiples of
  64; steps 1–60
- Check: `pytest tests/test_portrait_templates.py`: the built-in validates; a bad field names itself; a
  stale revision is a 409; tester and viewer get 403 on writes; deleting the default falls back to the
  built-in; deleting the project removes them
- Needs: nothing
- Ticket: JotunheimPress/jp-parent#60
- Done 2026-12-02: `tests/test_portrait_templates.py` → 24 passed, 1 skipped (`jsonschema` not installed,
  so the committed schema is compared with `json_schema()` but not run as a validator); the store contract
  on Postgres → 38 passed; whole suite 204 passed; smoke: Portrait style shows the built-in as default, a
  copy is saved with Z-Image's settings and made the default, a bad width keeps the editor open, 0 console
  errors.

### [x] S-2: The prompt compiler, and looks in the Studio
- Files: `services/portrait_prompt.py` (new), `services/card_text.py` (`look_of(card)`),
  `appcode/ui/studio.py` (a Looks section: age, hair, eyes, build, face, clothing, setting; the compiled
  prompt as a preview), `pantheon_web/api_v1.py`
- Interfaces: `compile(card, template) -> Compiled(positive, negative, width, height)`; API `POST
  …/npcs/{id}/portrait-prompt` (`{"template_id"?}`) → the compiled prompt (D-4, D-5)
- Values: positive ≤ 2,000 characters; the SDXL negative is the brief's baseline; Z-Image Turbo and FLUX.2
  Klein get no negative
- Check: `pytest tests/test_portrait_prompt.py`: same input, same text; every field empty gives a
  sentence-clean prompt with no `{{`, `None` or doubled punctuation; an NPC's own clothing replaces the
  template's; the secrets fixtures (`tests/test_export_secrets.py`) appear in no prompt, even when written
  into personality's later sentences and the description; a tester's call is a 403
- Needs: S-1
- Ticket: JotunheimPress/jp-parent#61
- Done 2026-12-02: `tests/test_portrait_prompt.py` → 12 passed (same text twice; empty, `None` and `{{…}}`
  fields give clean sentences; own clothing and setting win; the secrets fixtures, also written into
  personality's later sentences, description, scenario, People and lore, appear in no prompt; tester and
  viewer 403); whole suite 216 passed; smoke: a look field saved and shown in the prompt preview, 0 console
  errors.

### [x] S-3: npc_maker talks to ComfyUI
- Files: `services/comfy/__init__.py`, `client.py`, `graphs.py` (new; builders ported per D-1),
  `services/gpu.py` (new; `turn()`, moved from `kobold.gpu()`), `services/kobold.py`, `run-podman.sh`
  (`COMFYUI_URL`, default `http://comfyui:8188`), `tests/fake_comfy_server.py` (new)
- Interfaces: `ComfyClient(base_url)`: `installed(kind) -> list[str]`, `queue(graph) -> prompt_id`,
  `wait(prompt_id, on_progress) -> list[bytes]`, `interrupt(prompt_id)`, `forget(prompt_id)`;
  `ComfyUnreachable` ("ComfyUI can't be reached right now"); `graphs.build(profile, compiled, seed,
  batch)` (D-2)
- Check: `pytest tests/test_comfy.py` against the fake server: each family's graph has the profile's
  checkpoint, steps, sampler, size and seed in the right nodes (compared with Iguana Studio's builders on
  the same input); a missing checkpoint fails before queueing; refused connection → `ComfyUnreachable`;
  `gpu.turn()` keeps a KoboldCPP call and a ComfyUI wait apart (the N2 lock test, extended)
- Needs: nothing
- Ticket: JotunheimPress/jp-parent#62
- Done 2026-12-02: `tests/test_comfy.py` → 15 passed against the fake ComfyUI: each family's graph carries the
  profile's checkpoint, steps, sampler, size, batch and seed in the right nodes, and equals Iguana Studio's
  builders on the same input (checked out beside npc_maker; skipped where it isn't); a missing checkpoint
  fails before anything is queued; refused connection → `ComfyUnreachable`; ComfyUI's refusal, failure,
  interruption and a timeout each say so; two drawings and two KoboldCPP calls never overlap under
  `gpu.turn()`, and the model call inside a drawing's turn doesn't deadlock. Whole suite 231 passed. Read
  only: the real ComfyUI lists every file the three profiles need.

### [x] S-4: Portrait jobs, candidates and approval
- Files: `migrations/versions/0006_portrait_candidates.py` (new), stores, `services/jobs.py`
  (cancel, `request_id`), `main.py`, `pantheon_web/api_v1.py`, `appcode/bff/portraits.py`,
  `appcode/ui/studio.py` (Generate, candidates, Approve, Cancel), `appcode/ui/profile.py`
- Interfaces: API `POST …/npcs/{id}/portrait-jobs` (`{"template_id"?, "prompt"?, "count": 1–4, "seed"?,
  "request_id"?}`) → 202 job; `GET …/jobs/{id}` (N2's, now with progress and candidate ids); `POST
  …/jobs/{id}/cancel`; `GET …/npcs/{id}/portrait-candidates`, `GET …/portrait-candidates/{cid}` (the image),
  `POST …/portrait-candidates/{cid}/approve`, `DELETE …/portrait-candidates/{cid}` (D-6, D-7, D-10)
- Values: count 1–4, default 2; a job's time limit 10 minutes; candidates kept 30 days unless approved
- Check: `pytest tests/test_portrait_jobs.py` on the fake ComfyUI: a job stores its candidates with prompt,
  seed, checkpoint and template revision; approve sets the portrait and a second job doesn't replace it;
  the same `request_id` returns the same job; cancel while queued and while drawing; ComfyUI down → job
  `failed` with the message, the card unchanged; a brief job and a portrait job never overlap their GPU
  turns; tester and viewer can't generate or list candidates. Smoke: Generate on the fake ComfyUI shows
  two candidates, Approve puts one on the profile
- Needs: S-2, S-3
- Ticket: JotunheimPress/jp-parent#63
- Done 2026-12-02: `tests/test_portrait_jobs.py` → 11 passed on the fake ComfyUI (candidates keep prompt,
  seed, checkpoint, family and template revision; approve sets the portrait and a second job doesn't
  replace it; same `request_id` → same job; cancel while queued and while drawing; ComfyUI down → `failed`
  with the message, card unchanged; a missing checkpoint and a ComfyUI failure say why; a brief job waits
  for a drawing; tester and viewer 403; old unapproved candidates pruned); store contract on Postgres 40
  passed (migration 0006); `tests/test_comfy.py` 17 passed (a drawing ComfyUI lost, one never started);
  whole suite 245 passed; smoke: Generate shows two candidates, Approve puts one on the NPC, 0 console
  errors.

### [x] S-5: A whole cast from one document
- Files: `services/creator_kinds.py` (the people list), `main.py` (`cast_people`, `cast_from_document`),
  `pantheon_web/api_v1.py`, `appcode/bff/creator.py`, `appcode/ui/creator.py` ("Cast from a document")
- Interfaces: API `POST …/cast-from-document/people` (a source as for interviews) → 202 with a
  `cast-people` job (D-21), whose `cast` when done is `{"source_id", "name", "people": [{"name", "line",
  "sure"}]}`; `POST …/cast-from-document` (`{"source_id", "names": [...]}`) →
  202 with one job per name; each job's result is `{"interview_id"}` with the interview `generated` (D-8)
- Values: at most 30 people listed and 30 picked; a name 1–60 characters
- Check: `pytest tests/test_cast_from_document.py` with the model stubbed: a document naming four people
  lists four; picking two makes two jobs and two generated interviews in the project, each about its own
  person (the other's name isn't its subject); nothing is imported until the GM imports; a document with
  no people says so; tester and viewer 403. Smoke: list, pick two, both appear in Create with AI
- Needs: nothing (N2's jobs and interviews)
- Ticket: JotunheimPress/jp-parent#64
- Done 2026-12-02: `tests/test_cast_from_document.py` → 8 passed with the model stubbed (four people listed,
  "Rusk" folded into "Captain Orla Rusk"; two picked → two jobs → two generated interviews, each named for
  its person, its digest prompts about that person only; no NPC made; no one listed says so; bad picks 400;
  tester and viewer 403; the model down 503); whole suite 253 passed; smoke: a document's people listed
  (the unsure one unticked), two picked, both appear in Create with AI as generated, 0 console errors.

### [x] S-6: Cast export and import
- Files: `services/cast_io.py` (new; zip out and in, checks ported from Whimsy `library_io`),
  `pantheon_web/api_v1.py`, `pantheon_web/media.py` (the page's download and upload in parts),
  `appcode/ui/discover.py` (Export cast…, Import cast…; choose NPCs or the whole cast, with or without
  secrets)
- Interfaces: `export(npcs, secrets) -> bytes`; `read(zip) -> [Card]` raising `CastFileError`; API `GET
  …/export?ids=&secrets=` (`application/zip`); `POST …/imports` → `{import_id}`, `PUT
  …/imports/{id}?offset=` (≤ 8 MiB a part, in order), `POST …/imports/{id}/finish` → `{"added": [...],
  "renamed": [...]}` (D-9, D-10)
- Values: at most 500 NPCs and 1 GiB a file; an upload left a day is cleared
- Check: `pytest tests/test_cast_io.py`: export then import into another project gives the same cards,
  looks and portraits, nothing lost (field by field), new ids; an import never changes an existing NPC;
  without secrets, no secret fixture is in the zip; a zip with `../`, a link, a bomb ratio or a non-card
  file is refused before anything is written; a part out of order is a 409; viewer exports without
  secrets only and can't import. Smoke: export two NPCs, import into a new project
- Needs: S-4 (portraits in the file)
- Ticket: JotunheimPress/jp-parent#65
- Done 2026-12-02: `tests/test_cast_io.py` → 18 passed (two NPCs to another project: every card field,
  looks and portrait pixels equal, new ids, revision 1; importing twice gives " (2)" and " (3)" and leaves
  the NPCs there unchanged; without secrets none of the secret fixtures is in the zip, for owner, tester and
  viewer; `../`, a link, a 400:1 entry, a non-card file, a bad manifest, a newer version and a bad card beside
  a good one all refused with nothing written; a part out of order is a 409 with the size received; viewer and
  tester can't export secrets or import). Whole suite 271 passed; smoke: export from the Cast screen, import
  into a new project, the NPC is there, 0 console errors.

### [x] S-7: The API covers it all, and the records
- Files: `openapi/v1.json`, `README.md` (API section), `REQUIREMENTS.md` (status), Mythwarden
  `REQUIREMENTS.md` (R-13's portrait and export routes exist), jp-parent tickets
- Check: the walk test (every served `/api/v1` route has a rule and is tried with no role, a wrong project
  and an expired token) covers the new routes; `openapi/v1.json` is current; the secrets test runs over
  every new route and the export
- Needs: S-1 to S-6
- Ticket: JotunheimPress/jp-parent#66
- Done 2026-12-02: `tests/test_api_walk.py` → 49 passed: all 47 served project routes have a rule, and each
  is tried with an expired token (401), no role and another project's token (404), no token (401) and the
  first role that lacks its right (403); tester and viewer read the templates and export the cast with no
  secret in them (manifest and every card). `openapi/v1.json` regenerated and current (its test passes);
  whole suite 320 passed. README's API section and REQUIREMENTS.md status updated; Mythwarden
  `REQUIREMENTS.md` R-15 and X-8 on its branch `docs/npc-maker-portraits-exist`, for a PR with this one.

### [x] S-8: Running on this machine (changes running services and data, and uses the GPU: ask first)
- Does: rebuild npc_maker (migrations 0005, 0006; `COMFYUI_URL`); then, **only with the user's OK at that moment**,
  three sample portraits of one test NPC, one per profile, for Q-1; set the chosen default; one portrait
  job approved; a cast drafted from a short document; a cast exported and imported into a second project
- Undo: npc_maker back to `a0f0d2d` with `./run-podman.sh --rebuild` (0005 and 0006 only add tables; their
  downgrades drop them)
- Check: the samples' times and memory (ComfyUI's `/system_stats` before and after) written down; the user
  picks the default; approved portrait on the profile; the imported cast matches the exported one
- Needs: S-1 to S-7, the user's OK
- Ticket: JotunheimPress/jp-parent#67
- Done 2026-12-03, with the user's OK for the rebuild and then for the GPU: npc_maker rebuilt from the
  branch (schema 0006; `portrait_templates` and `portrait_candidates` there; `COMFYUI_URL` default reaches
  ComfyUI through ai-stack's backend router). In test projects "N3 check" and "N3 check import" (kept, at
  the user's word): one NPC, seed 424242, one picture per model on the Radeon 8060S (96 GiB): SDXL Juggernaut
  36.0 s (VRAM free 96035 → lowest 89294 MiB), Z-Image Turbo 39.9 s (89300 → 76282), FLUX.2 Klein 4B 19.8 s
  (76288 → 76288, 80722 after; ComfyUI keeps models loaded). The user picked FLUX.2 Klein (Q-1). One
  candidate approved: on the profile. A short document's people listed in 19.5 s (three, right); two picked
  were generated in 107 s and 146 s and imported, after the D-22 fix (the first run left their fields
  undecided). Export with secrets and import into the second project: the same card, portrait kept.

## Likely failures
1. KoboldCPP still holds its model in GPU memory while ComfyUI loads a checkpoint → out of memory or a very
   slow first picture. The job fails with ComfyUI's error, the card is untouched; S-8 measures memory with
   both loaded and writes down whether ComfyUI must unload first (`/free`). → S-4, S-8
2. ComfyUI restarts or is busy with Iguana Studio mid-job → our prompt waits in its queue or vanishes from
   `/history`. A job that hasn't started drawing within its time limit fails as "ComfyUI didn't start it";
   one whose prompt disappears fails as lost; cancel removes ours from ComfyUI's queue. → S-3, S-4
3. A card from Whimsy or Chub with a huge `appearance` → a prompt past the model's token limit. The
   compiler caps each field and the whole prompt (S-2's 2,000 characters) and says what it cut. → S-2
4. An export of a big cast with large portraits → the zip passes 16 MiB, which pytincture refuses in one
   request. Downloads stream; uploads come in parts (D-9). → S-6
5. A model writes a name list with duplicates or the same person twice ("Captain Rusk", "Rusk") → two
   interviews about one person. Names are merged with `card_text.lore_keys` matching before the list is
   shown. → S-5

## Not doing
Group or family portraits (R-16) · reference conditioning: Redux, PuLID, IP-Adapter, LoRA (R-16) ·
downloading models or installing ComfyUI nodes · scene illustrations (narrative_engine's) · a visual
identity shared with Iguana Studio (D-15 of the requirements keeps the format close so it could move there
later) · prompt enhancement by the model (the compiler is code; D-5) · N4.

## Decided while building
- **D-11: The default is set at `PUT …/portrait-templates-default`**, not `…/portrait-templates/default` as
  S-1 said, which would be the same path as editing a template whose id is "default". The built-in's id
  is `builtin.cinematic_aristocratic_fantasy`, never stored; choosing it as the default clears the
  project's. Costs nothing.
- **D-12: Portrait style is a tile of its own**, so the rail's tiles are two by two now. Template store
  errors reach the API as the store's (`main._db_raw`), so a stale revision answers with the current one;
  the API's conflict text no longer says "NPC". Costs nothing.
- **D-13: The compiler turns `she…`/`he…` pronouns into "a woman"/"a man"** and leaves any other pronouns
  out, since an image model reads neither. The template's medium opens the prompt ("… portrait of
  <name>"); a prompt too long loses style blocks from the end before the who and the closing line. The
  Studio's "Appearance" section is now "Looks" and previews the prompt for the form as it stands, unsaved.
  Costs nothing.
- **D-14: The ComfyUI client polls `/history` and `/queue`, without a websocket.** Progress is "queued" or
  "drawing", which is all a portrait needs; no new dependency. `check(needs)` asks ComfyUI for every file a
  graph loads (Z-Image's and FLUX.2's text encoder and VAE too), so a missing one fails before queueing.
  FLUX.2 Klein base (with "base" in the name) gets a real negative, as in Iguana Studio. Tests get
  `COMFYUI_URL=http://comfyui.invalid` from `conftest.py`, so nothing reaches the real one. Costs a
  `/queue` call a second while drawing.
- **D-15: Polling and cancelling a job (`GET …/jobs/{id}`, `POST …/jobs/{id}/cancel`) skip the manifest**,
  as manifest routes do: a job is only its starter's, and the manifest was asked when it started (a brief
  job as `create`, a portrait job as `write`). Before, polling needed `create`, which a write-only client
  couldn't have. A job can end `cancelled`; a job's time limit is 10 minutes from when it starts running.
- **D-16: Portraits are generated in the Studio only**, from the saved NPC (unsaved edits are refused with
  "Save first"); `ui/profile.py` shows the approved portrait as before and needs no change. The shown prompt
  is editable; only an edited one is sent. Candidate pictures are served at
  `/pmedia/p/{project}/candidate/{id}.png` for owner and editor.
- **D-17: `ui/common.toast` works around a wapyt 0.3.1 freeze:** with more than four toasts, wapyt's
  `message.js` loops on dismissing the oldest, and a toast already fading out can't be dismissed, so the
  page hung (the smoke test found it after the portrait step's extra toast). Fading toasts are taken out of
  the page first. Worth reporting upstream (WAwesome-AI/wa_pytincture_widgetset); costs nothing here.
- **D-18: A cast document is kept in memory for an hour**, for the account that sent it, under its
  `source_id` (not in Postgres): listing and picking are minutes apart, and a restart only means sending it
  again. Cast jobs are queued together (`jobs.start(queue=True)`), past N2's one-job-per-caller rule, and
  still run one at a time. The picked name is set as the interview's name ("yours"), and every prompt of
  that interview says which person it is about (`creator._subject`). A short name folds into the one full
  name it fits ("Rusk" → "Captain Orla Rusk"); one that fits two (a bare surname) is kept apart. Listing
  people was one request that waited for the model; D-21 made it a job.
- **D-19: The page's cast upload uses the parted-upload routes Whimsy's library import already had**
  (`POST /pmedia/p/{id}/imports/start`, `…/{upload}/part?offset=`, `…/finish`, through
  `ui.common.upload_parts`); the API keeps the plan's `PUT …/imports/{id}?offset=`. Both call the same
  `main.import_begin/import_part/import_finish`. Uploads and the export's temporary zip live under
  `<data>/imports/`; an export is deleted once sent, an upload once finished, and anything left there a day
  is cleared when the next import starts. The smoke test exports what its cast has at that point (one NPC,
  not two); the two-NPC round trip is in the pytest check.
- **D-20: What the branch review fixed** (2026-12-02). FLUX.2's text encoder and VAE are picked from what
  ComfyUI lists, not only the first choice. A drawing that fails, times out or is cancelled interrupts
  ComfyUI before the GPU turn is given back. Only portrait jobs have the 10-minute limit (brief and cast
  jobs run as long as they need), and a time-out inside a job keeps its own message. Each cast job holds its
  document from when it was queued, so a long batch doesn't outlive the hour it is kept. A cast import checks
  every card first and then adds them card by card from the zip (never the whole file in memory), takes back
  what it added if one fails, and keeps the upload when the database was down, to finish again. Imported
  names are compared as the store keeps them, and " (n)" always fits. The page exports with whichever list
  is shorter, `ids=` or `skip=`. Studio follows a running job only when it is this NPC's own drawing, and
  otherwise says what is running. Each has a test.
- **D-21: Listing a document's people is a job** (the user's decision, 2026-12-02, after the review found
  a long document could keep one request waiting for minutes and lose the work to a time-out).
  `POST …/cast-from-document/people` reads the file at once (one that can't be read is a 400 there) and
  answers 202 with a `cast-people` job, queued with the others; `GET …/jobs/{id}` has the listing under
  `cast` when done. The page follows it the same way. This changes S-5's interface, which is still additive
  to N2's API.
- **D-22: What the real run changed** (2026-12-03). The built-in style draws with **FLUX.2 Klein 4B** (the
  user's pick, Q-1): it matched the description best (age, grey braid, apron, ink smudge) and was fastest;
  SDXL drew blonde hair and Z-Image a young woman. Projects that use the built-in style move with it;
  copies keep what they were. Generate decides open fields in groups of four, required first, with one more
  try for a required one still open: asked for all fifteen at once, the real model's answer ran past its
  length and filled nothing, so both cast people failed. Eyes are named as eyes in the prompt ("pale grey"
  alone was a bare colour).

