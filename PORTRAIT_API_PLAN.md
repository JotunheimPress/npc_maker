# Portrait API parity

Status: approved 2026-12-14 (S-8 added, the owner's choice of card key, the same day)

Whimsy V2 (JotunheimPress/whimsy) is to have npc_maker's portrait controls and Portrait style screen, working exactly
as they do here (owner, 2026-12-14: "it should work exactly the same as npc_maker. there should be a portrait style
screen as well"). Whimsy reaches npc_maker only through `/api/v1`, and several things this app's own page does go
through its BFF (`appcode/bff/portraits.py`, `appcode/bff/studio.py`) with no API route. This plan adds those
routes, so another app can offer the same features. Whimsy's side is its `PORTRAIT_PARITY_PLAN.md`.

## Today

- The API (`pantheon_web/api_v1.py`, spec `openapi/v1.json`) has portrait templates (list, get, create, update,
  delete, default), the preset library (`/portrait-presets`), portrait jobs, the job route, cancel, candidates,
  approve, discard, the portrait itself, and `portrait-prompt` for a **saved** NPC.
- The page has, through the BFF only:
  - the model profiles, samplers and schedulers, for the style editor's pickers (`Portraits.templates`:
    `services/portrait_templates.PROFILES`, `SAMPLERS`, `SCHEDULERS`, `BUILT_IN_ID`);
  - **Make a style with AI** (`Portraits.make_style`, `main.make_style`; STYLE_MAKER_PLAN.md S-2) and its
    result (`style_job`: `{draft, marks, passages}`);
  - **Try it** (`Portraits.draw_sample`, `main.draw_portraits(draft=…)`; STYLE_MAKER_PLAN.md S-3);
  - **Import** of an exported style file (`Portraits.import_styles`, `main.import_portrait_templates`);
  - the portrait prompt of an **unsaved** edit (`Studio.portrait_prompt(fields, look)`).
- Jobs from the page **queue** behind whatever runs (`jobs.start(queue=True)`, BORDERS_AND_TASKS_PLAN.md D-7)
  and report `ahead`; the API's `portrait-jobs` refuses a caller's second unfinished job with a 409, and `JobOut`
  has no `ahead`, `title` or `result`.
- Must not change: the page's behaviour, existing routes' answers other than as said below, the token rules
  (owner and editor write; jp-parent#14's per-project tokens).

## Decisions

- **D-1: Each new route wraps the same code the page's BFF calls**, with the same checks and limits, so the
  two can't drift. (Claude)
- **D-2: API portrait jobs queue as the page's do**, instead of a 409 for a second unfinished job. "Exactly the
  same" includes being able to start a drawing while another runs. `request_id` still answers the same job.
  `JobOut` gains `ahead` (jobs before it), `title` and `result` (a style job's result once done, else null).
  Cost if wrong: a client that relied on the 409 (Whimsy's `draw_portraits` resumes on it; it keeps working, as
  it never gets one). (Claude)
- **D-3: Documents for the style maker travel as the page sends them**, `{name, data_b64}` or `{name, text}`,
  at most `style_maker.SOURCES_MAX` (3), and the request at most 12 MiB, under pytincture's 16 MiB body cap
  that Whimsy's page is also behind. (Claude)
- **D-7: npc_maker keeps its card settings in `extensions.whimsy`, as Whimsy and narrative_engine do** (owner,
  2026-12-14: "npc_maker uses `whimsy`"). npc_maker keeps People, Looks and the import source under
  `extensions.pantheon`, which Whimsy and narrative_engine read as Whimsy's settings key from before 2026-12-10:
  they fold it into `whimsy` and drop it on every write. So a character saved from Whimsy lost its npc_maker
  Looks and People, and People set in Whimsy never showed in npc_maker. npc_maker follows the rename: it reads
  `whimsy` over `pantheon` (a card stored before still reads), and writes `whimsy`, taking the same keys out of
  `pantheon`. Cost if wrong: another client reading `pantheon` directly; none does (Mythwarden is paused).
- **D-4: The preset library stays as it is in the API** (`/portrait-presets`, admins write); nothing new there.
  (Claude)

## Open questions

None.

## Steps

### [x] S-1: The style editor's pickers through the API
- Files: `pantheon_web/api_v1.py`, `openapi/v1.json`, `tests/test_api_v1.py`
- Interfaces: `GET /api/v1/portrait-profiles` → `{profiles, samplers, schedulers, built_in_id}`, exactly
  `Portraits.templates`' values; any signed-in caller.
- Check: a test compares the answer with `portrait_templates.PROFILES` etc.; unsigned → 401.
- Needs: nothing
- Ticket: JotunheimPress/jp-parent#97
- Done 2026-12-14: `test_portrait_api.py::test_the_pickers_are_the_pages` (equal to `portrait_templates`' values; no token → 401). Whole suite: 516 passed, 27 skipped; 6 mutations caught.

### [x] S-2: Portrait jobs queue, and a job says where it stands
- Files: `pantheon_web/api_v1.py`, `openapi/v1.json`, `tests/test_api_v1.py`, `tests/test_portrait_jobs.py`
- Interfaces: `POST …/npcs/{npc_id}/portrait-jobs` starts with `queue=True` and the page's title
  ("Portraits of NAME (N)"); `JobOut` adds `ahead: int`, `title: str`, `result: object | null`.
- Check: two jobs from one caller → both 202, the second `ahead` ≥ 1; a repeated `request_id` → the same job;
  the old 409 test changed to this.
- Needs: nothing
- Ticket: JotunheimPress/jp-parent#98
- Done 2026-12-14: `test_portrait_jobs.py`: a second job → 202 queued, `ahead` ≥ 1, the page's title; a repeated `request_id` → the same job; over `QUEUE_MAX` → 409. Whole suite: 516 passed, 27 skipped; 6 mutations caught.

### [x] S-3: The prompt of an unsaved edit
- Files: `pantheon_web/api_v1.py`, `openapi/v1.json`, `tests/test_api_v1.py`, `tests/test_portrait_jobs.py`
- Interfaces: `PromptAsk` adds optional `card` (the fields `Studio.portrait_prompt` reads) and `look`
  (`card_text.clean_look`'s keys); when given, the prompt is of them on top of the saved NPC, as the page's.
- Check: a test gets the same prompt and negative as `Studio.portrait_prompt` for the same fields.
- Needs: nothing
- Ticket: JotunheimPress/jp-parent#99
- Done 2026-12-14: `test_portrait_api.py`: the unsaved edit's prompt and negative equal `Studio.portrait_prompt`'s; nothing saved. Whole suite: 516 passed, 27 skipped; 6 mutations caught.

### [x] S-4: Make a style with AI through the API
- Files: `pantheon_web/api_v1.py`, `openapi/v1.json`, `tests/test_api_v1.py`, `tests/test_portrait_jobs.py`
- Interfaces: `POST /api/v1/projects/{p}/style-jobs` `StyleAsk {description (1–1000), look_for (≤200),
  name (≤60), sources [{name, data_b64 | text}] ≤3, passages [{…}] | null, request_id}` → 202 `JobOut`
  (kind `style`); `GET …/jobs/{id}` gives `result` `{draft, marks, passages}` or `{error, passages}` when done.
  Owner or editor. Empty description → 422 with the page's wording.
- Check: tests with the fake model the style maker's tests use: a style job's result has a draft that
  `portrait_templates.check` accepts; 4 sources → 422; over 12 MiB → 413; a tester → 403.
- Needs: S-2
- Ticket: JotunheimPress/jp-parent#100
- Done 2026-12-14: `test_portrait_api.py`: the draft passes `check`, passages kept, nothing saved; a retry reads nothing; empty, 4 sources, over 12 MiB → 400 (D-5); a tester → 403. Whole suite: 516 passed, 27 skipped; 6 mutations caught.

### [x] S-5: Try it through the API
- Files: `pantheon_web/api_v1.py`, `openapi/v1.json`, `tests/test_api_v1.py`, `tests/test_portrait_jobs.py`
- Interfaces: `POST /api/v1/projects/{p}/npcs/{npc_id}/portrait-sample` `{template (a draft), request_id}` →
  202 `JobOut`, one picture, kept as a candidate marked as drawn with a draft, as the page's (D-6 of
  STYLE_MAKER_PLAN.md). A draft `check` refuses → 422 naming the field.
- Check: tests: a sample job's candidate has the draft's family; a bad draft → 422.
- Needs: S-2
- Ticket: JotunheimPress/jp-parent#101
- Done 2026-12-14: `test_portrait_api.py`: one candidate, `template_id` "draft" and the draft's family; a bad draft → 400 naming `style.palette`. Whole suite: 516 passed, 27 skipped; 6 mutations caught.

### [x] S-6: Import a style file through the API
- Files: `pantheon_web/api_v1.py`, `openapi/v1.json`, `tests/test_api_v1.py`, `tests/test_portrait_jobs.py`
- Interfaces: `POST /api/v1/projects/{p}/portrait-templates/import`, body the exported file (JSON, ≤1 MiB) →
  `{imported: [{id, name}], notes: [...]}`; all or none, as `main.import_portrait_templates`.
- Check: tests: a file exported by the page imports; a bad style imports nothing (422); over the room → 422.
- Needs: nothing
- Ticket: JotunheimPress/jp-parent#102
- Done 2026-12-14: `test_portrait_api.py`: an exported file imports, a second import gets " (2)"; a bad style, not JSON, over 1 MiB → 400 and nothing imported; a tester → 403. Whole suite: 516 passed, 27 skipped; 6 mutations caught.

### [x] S-8: Card settings in `extensions.whimsy` (D-7)
- Files: `services/card_text.py` (one reader, one writer), `appcode/bff/studio.py`, `pantheon_web/api_v1.py`,
  `services/creator_kinds.py`, `services/card_convert.py`, their tests
- Interfaces: `card_text.settings(card)` = `pantheon` then `whimsy` over it, less the RPG fields;
  `card_text.with_settings(extensions, **values)` writes into `whimsy` and drops those keys (and an empty block)
  from `pantheon`. People, Looks, the import source and `writing` go through them.
- Check: a card with only `pantheon` People and Looks reads as before; any save writes them to `whimsy` and
  leaves none in `pantheon`; the portrait prompt reads `whimsy.look`; a narrative_engine round trip
  (`npc_card.card_from_template(template_from_card(card))`, sibling checkout) keeps People and Looks; whole suite.
- Needs: nothing
- Ticket: JotunheimPress/jp-parent#104
- Done 2026-12-14: `tests/test_card_settings.py` → 5 passed (an older card reads, whimsy wins, a write moves the keys, a Studio save leaves none under pantheon, narrative_engine's own `npc_card` round trip keeps People and Looks); whole suite 516 passed, 27 skipped; 3 mutations caught.

### [x] S-7: Live (running service: ask)
- Changes: the running `npc_maker` container, rebuilt (undo: tag the running image `:pre-portrait-api` first,
  run it again).
- Check: the new routes answer on the live container with a scratch project; the page's Portrait style and
  Studio still work (draw, Make a style, Try it) — uses the GPU and KoboldCPP: ask.
- Needs: S-1..S-6 and S-8, merged
- Ticket: JotunheimPress/jp-parent#103
- Done 2026-12-14: live `npc_maker` rebuilt from master `3103f37` (rollback image `npc_maker:pre-portrait-api`). Through Whimsy's own code on a scratch project (whimsy PORTRAIT_PARITY_PLAN.md S-6): Looks kept in `extensions.whimsy.look` and none under `pantheon`; the prompt of an unsaved edit, no description; a drawing of 2 (21 s), the same request id the same job, candidates listed with family and seed, approve and discard; a second drawing queued behind the first, cancelled and ending `cancelled`; the pickers, copy, edit at its revision and a clash refused, default, a bundle imported and a bad one refused; a style written with AI (27 s) and Try it with its draft (12 s), the sample kept as a draft's candidate. Scratch project deleted.

## Likely failures

1. A client sends a document over the limit → 413 before anything is read (S-4 check).
2. A restart while a style job runs → the job is `lost`, as the page's (S-2: `JobOut.state`).
3. The style maker's model answer can't be used → `result.error` with `passages`, so a retry doesn't read again
   (S-4 check).
4. Queued jobs from another app crowd the GPU → the same queue as the page's; `ahead` shows it (S-2 check).

## Not doing

- The preset library's own screen for another app (admins use npc_maker's).
- Any change to how styles or portraits are made.

## Decided while building
- **D-5: Refusals are 400 `invalid-request`, not 413 or 422.** bifrost's problem types (which this API answers
  in) have no 413, and the API already answers 400 for a bad body (a count of 5, a bad seed). So a style job over
  12 MiB, an empty description, a fourth document, a bad draft and an import over 1 MiB are 400s, each with its
  own detail (the draft's also names its `field`). Cost if wrong: a client reads the status alone.
- **D-6: An API job is on the page's queue under the page's title and link**, so it shows in that person's Tasks
  panel in npc_maker too ("Portraits of NAME (N)", "Try it: STYLE on NAME", "Style: …"). Too many unfinished
  (`jobs.QUEUE_MAX`, 20) is a 409 `conflict` without a `job`.
- **D-8: Only a job started without `queue` makes another such job Busy** (Claude, 2026-12-14, from the review).
  With D-6 an API caller's portrait, sample and style jobs queue; `jobs.start` counted them too, so an NPC from a
  brief got a 409 until every queued portrait finished. Now one from-brief job at a time, as before D-6, whatever
  is queued; everything still runs one at a time. Cost if wrong: a caller starts two kinds of work at once.
