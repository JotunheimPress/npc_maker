# Portrait borders and a task queue

Status: approved 2026-12-04

Two things:

- **Borders.** A portrait style can describe a border: a playing card, a portrait frame, a Trump card. The
  image model draws that frame around every portrait in the style. If the style asks for it, npc_maker letters
  the character's name on a plate at the bottom, in a typeface the style picks. The border is part of the
  style, so Make a style with AI writes it too: from the story when the documents describe it, otherwise as
  the AI's.
- **A task queue.** Today a GM who starts a second job is told "you already have a job running". After this,
  jobs started from the page wait their turn: portraits for several NPCs, a cast, a style. A **Tasks** panel
  shows what's queued, running and finished, with progress, Cancel and a link to each result.

The user's choices, 2026-12-04:
- The model draws the frame, and code letters the name.
- The bordered picture is the portrait, everywhere it's used, including export to Whimsy.
- The queue and panel are kept in memory: a restart loses the queue, and the panel says which jobs were lost.

## Today

- **A style** is a portrait template (`services/portrait_templates.py`, `check()` at line 161). Its fields
  are `schema`, `version` (1), `name`, `style`, `model` and `fallback`. `check()` refuses any other field.
  The format is published as `openapi/portrait_template.v1.schema.json`.
- **The prompt** (`services/portrait_prompt.py`, `compile()`) always ends with "Single subject, no text,
  no watermark, no borders." The SDXL preset's negative ends with "…, signature, border"
  (`portrait_templates.py:54`).
- **Drawing** (`main.draw_portraits`): ComfyUI returns pictures, each is cleaned by `portraits.portrait(raw)`,
  and they're kept as the NPC's candidates. There's no step between the two where a picture could be
  changed.
- **Make a style with AI** (`services/style_maker.py`) writes `style` and, for SDXL and Z-Image,
  `model.negative`. Each field is marked from the story or by the AI (STYLE_MAKER_PLAN.md).
- **Jobs** (`services/jobs.py`) are held in memory and run one at a time across everyone, behind a single
  lock. `start(..., queue=False)` raises `Busy` while the caller has an unfinished job, except for a cast
  from a document, which queues one job per person.
  - The page shows Busy as "You already have … running" (`appcode/bff/portraits.py:169`, `:229`).
  - `/api/v1` answers 409 conflict (`pantheon_web/api_v1.py:627`, `:1170`).
  - Jobs have no title and nothing lists them. Each screen follows only the jobs it started:
    `ui/studio.py` its drawings, `ui/creator.py` its cast jobs, `ui/portraits.py` its style and sample.
- **Fonts:** the image has no fonts of its own for this. Pillow 13 is installed.

Must not change: templates without a border (prompt and pictures as today), presets, the `/api/v1` job
contract (Busy stays 409 there), or how candidates are kept and approved.

## Decisions

- **D-1: The border is an optional `border` object in the template, and the version stays 1.**
  - `{"description": text ≤ 300, "name": bool, "lettering": one of LETTERINGS}`.
  - No `border`, or an empty description, means no border.
  - `check()` accepts it, and the JSON schema gains it.
  - Cost if wrong: an older npc_maker refuses a template that has a border. Templates aren't shared between
    installs today. (Claude)
- **D-2: With a border, the prompt asks for the frame in place of "no borders".**
  - The line becomes "Framed by {description}." With a name, it adds "with a plain, empty band across the
    bottom of the frame".
  - "no text" stays, so the model doesn't write its own name.
  - For SDXL, the word "border" is taken out of the *compiled* negative only; the template keeps it.
  - Cost if wrong: the model may still fill the band. The plate covers it (D-4), and S-6 checks it. (Claude)
- **D-3: Five letterings, all free fonts kept in the repo under `services/fonts/` with their licences.**

  | Lettering | Font | Licence |
  |---|---|---|
  | `roman` "Roman capitals" (the default) | Cinzel | OFL |
  | `oldbook` "Old book" | IM Fell English | OFL |
  | `blackletter` "Blackletter" | UnifrakturMaguntia | OFL |
  | `script` "Script" | Great Vibes | OFL |
  | `plain` "Plain serif" | DejaVu Serif | Bitstream Vera |

  - A name with letters outside Latin (Cyrillic, Greek, CJK…) is lettered in DejaVu Serif, whatever the
    choice, so no letter comes out as a box.
  - Cost if wrong: one face for those names. Most of them are covered. (Claude)
- **D-4: The nameplate is drawn by code** (`services/nameplate.py`), on the picture ComfyUI returns, before
  it's cleaned and kept.
  - A plate centred in the bottom 11% of the picture, up to 70% of its width.
  - Its colour is the average of that area, darkened to 85% cover, with a thin lighter rule around it.
  - The lettering is ivory on a dark plate and near-black on a light one.
  - A long name shrinks to a 16 px minimum, then breaks onto two lines.
  - Cost if wrong: the plate looks laid on top rather than part of the frame. That is the trade the user
    chose for an exact name. (Claude)
- **D-5: The name is the one the NPC has when it's drawn.** A renamed NPC keeps the old name on its portrait
  until it's drawn again. Cost if wrong: an outdated plate, which a new drawing fixes. (Claude)
- **D-6: Make a style with AI writes the border too.**
  - It writes `border.description`, marked from the story or by the AI as other fields are.
  - It chooses a lettering, and sets `name` on.
  - The passages prompt also asks for how cards, frames or borders are described.
  - Cost if wrong: a border the GM didn't want, which they can clear in the editor. (Claude)
- **D-7: Jobs started from the page queue; `/api/v1` keeps answering Busy (409).** Each caller can have up
  to 20 unfinished jobs. Why: the API is Mythwarden's contract (REQUIREMENTS.md D-11), and changing it is
  that project's call. Cost if wrong: an API client still waits for one job at a time. (Claude)
- **D-8: There's still one queue for everything, one job at a time,** in the order they were started. Text
  and pictures share the one GPU (`services/gpu.py`). Cost if wrong: a style waits behind every portrait
  queued before it. The panel shows how many jobs are ahead. (Claude)
- **D-9: Every job has a `title` and a `link`.**
  - The title is up to 120 characters, e.g. "Portraits of Corwin (2)", "Style: Trump card portraits",
    "Cast: Smoke Beta from amber.docx".
  - The link is the page route for its result, e.g. `#/create/<npc>` or `#/portrait-style`.
  - Cost if wrong: none. (Claude)
- **D-10: The panel shows everyone's jobs in the project, and you can cancel only your own.** Seeing others'
  jobs explains why yours waits. Cost if wrong: an owner can't cancel an editor's runaway job, so they wait
  for its 10-minute limit. (Claude)
- **D-11: Lost jobs come from the browser's memory.**
  - The page keeps the ids of its unfinished jobs in `localStorage`.
  - After a restart, the server answers `lost` for those ids (`jobs.get` already does). The panel shows them
    as "Lost when npc_maker restarted: start it again" until cleared.
  - Cost if wrong: another browser doesn't see your lost jobs. (Claude)
- **D-12: The panel opens from a Tasks button in the top bar, next to the model status.**
  - The button shows a count of queued and running jobs.
  - When one of your jobs ends, a toast says so, with Open.
  - The panel is polled every 2 s while it's open or any of your jobs is unfinished, and not at all
    otherwise.
  - Cost if wrong: none. (Claude)

## Open questions

None.

## Steps

### [x] S-1: A style can carry a border, and the prompt draws it
- Files: `services/portrait_templates.py` (`border`, `LETTERINGS`), `services/portrait_prompt.py`,
  `openapi/portrait_template.v1.schema.json`, `tests/test_portrait_templates.py`, `tests/test_portrait_prompt.py`.
- Interfaces:
  - Template `border: {"description", "name", "lettering"}`, which is optional.
  - `LETTERINGS = ("roman", "oldbook", "blackletter", "script", "plain")`.
  - `Compiled` gains `border: dict | None` (the checked border, for drawing).
- Values: as in D-1 and D-2. A border description is 300 characters at most.
- Check: `.venv/bin/python -m pytest -q tests/`. New tests show:
  - a template without a border compiles exactly as before, for every preset;
  - with a border, "no borders" is gone, the frame line is there, and the band line appears only with `name`;
  - SDXL's compiled negative loses "border" while the template keeps it;
  - a bad lettering names `border.lettering`.
- Needs: nothing.
- Ticket: JotunheimPress/jp-parent#91
- Done 2026-12-04: pytest tests/test_portrait_prompt.py → 27 passed (8 new); tests/ → 454 passed, 27 skipped.

### [x] S-2: The name is lettered on a plate
- Files: `services/nameplate.py` (new), `services/fonts/` (5 fonts and their licence files),
  `main.py` (`draw_portraits` letters each picture when `border.name`), `Containerfile` (only if
  `services/` isn't copied whole; it is today), `tests/test_nameplate.py`, `tests/test_portrait_jobs.py`.
- Interfaces: `letter(png: bytes, name: str, lettering: str) -> bytes` returns a PNG of the same size.
- Values: as in D-3 and D-4.
- Check: pytest. The tests show:
  - the picture keeps its size, and only the bottom 11% changes;
  - a 60-character name fits on two lines;
  - "Корвин" uses DejaVu Serif;
  - a dark and a light picture get contrasting plates;
  - a drawing on the fake ComfyUI with `name` on gives a candidate that differs from the raw picture in
    the band, and is unchanged with `name` off.
- Needs: S-1.
- Ticket: JotunheimPress/jp-parent#92
- Done 2026-12-04: pytest tests/test_nameplate.py tests/test_portrait_jobs.py → 27 passed (10 new); tests/ → 465 passed, 27 skipped. A sheet of all five letterings on 896×1152 pictures was looked at: legible, long names on two lines, Cyrillic in DejaVu Serif.

### [x] S-3: The border on the Portrait style page and in Make a style with AI
- Files: `appcode/ui/portraits.py` (a Border section: description, "Name on the border", Lettering;
  marks), `services/style_maker.py` (D-6), `tests/test_style_maker.py`, `tests/fake_kobold_server.py`,
  `appcode/static/pantheon.css`.
- Values: the labels "Border" (with the hint "e.g. a gilt-edged playing card; empty: none"), "Name on the
  border" and "Lettering", with D-3's names.
- Check:
  - pytest. The style maker's border is marked from the story when a passage describes the cards, and as
    the AI's otherwise.
  - Playwright on the scratch app with the fakes:
    - make a style with a border;
    - Try it gives a lettered sample;
    - Save, then reopen, and the border is kept.
  - Screenshots in `docs/shots/border-*.png`.
- Needs: S-1, S-2.
- Ticket: JotunheimPress/jp-parent#93
- Done 2026-12-04: pytest tests/test_style_maker.py → 16 passed (2 new); tests/ → 467 passed, 27 skipped.
  Playwright on the scratch app with the fakes (ComfyUI drawing 448×576): the AI-written border marked from
  the story, the lettering changed to Blackletter, Try it lettered "Corwin of Amber", Save and reopen kept
  it, and clearing the description removed it. No console errors. Screenshots:
  `docs/shots/border-{editor,try}.png`.

### [x] S-4: Page jobs queue, with titles
- Files: `services/jobs.py` (`QUEUE_MAX = 20`, `title`, `link`, `listing(project_id)`, a job's place in
  the queue), `appcode/bff/portraits.py` and `appcode/bff/creator.py` (queue, titles and links; no more
  Busy text), `main.py` (titles for cast jobs), `tests/test_jobs.py`, `tests/test_portrait_jobs.py`.
- Interfaces:
  - `start(..., title="", link="", queue=...)`.
  - `listing(project_id) -> list[Job]`: unfinished first in queue order, then finished newest first.
  - `ahead(job) -> int`.
  - The page job view gains `title`, `link` and `ahead`.
- Values: as in D-7 to D-9. The 21st unfinished job gets "You have 20 jobs waiting; wait for some to
  finish."
- Check: pytest. The tests show:
  - three portrait jobs from one GM all run, in order;
  - the 21st is refused;
  - `/api/v1` still answers 409 for a second job (the existing test is unchanged);
  - cancelling a queued job doesn't touch the others.
- Needs: nothing.
- Ticket: JotunheimPress/jp-parent#94
- Done 2026-12-04: pytest tests/test_jobs.py → 4 passed (new); tests/ → 471 passed, 27 skipped. Two tests
  of the old refusal were rewritten to expect queueing: `test_portrait_templates.py`
  (`test_generate_queues_behind_a_running_job`) and `test_style_maker.py`. The API's 409 test is unchanged
  and passes.

### [x] S-5: The Tasks panel
- Files: `appcode/bff/tasks.py` (new: `Tasks.list(project_id, known_ids)` and `Tasks.cancel`),
  `appcode/pantheon.py` (the top-bar button, the panel, polling, toasts), `appcode/ui/studio.py`,
  `appcode/ui/creator.py` and `appcode/ui/portraits.py` (show "queued, N ahead" in place of refusals; tell
  the app when they start a job), `appcode/static/pantheon.css`, `tests/test_tasks.py`.
- Values: as in D-10 to D-12. Row states read "Waiting (N ahead)", "Running: {progress}", "Done", "Failed:
  {error}", "Cancelled", and "Lost when npc_maker restarted: start it again".
- Check:
  - pytest, which shows:
    - the list holds the project's jobs only;
    - another member's job is listed without a cancel;
    - a lost id comes back as lost.
  - Playwright with the fakes:
    - queue portraits for 3 NPCs and a style;
    - the panel shows 1 running and 3 waiting;
    - cancel one;
    - a finished toast opens the result.
  - Screenshots in `docs/shots/tasks-*.png`.
- Needs: S-4.
- Ticket: JotunheimPress/jp-parent#95
- Done 2026-12-04: pytest tests/test_tasks.py → 3 passed (new); tests/ → 474 passed, 27 skipped.
  Playwright on the scratch app with the fakes (ComfyUI about 5 s a drawing):
  - Portraits for Corwin, Fiona and Benedict, plus a style, were queued. The Studio showed "Waiting
    (1 ahead)", and the panel showed 1 running and 2 waiting, with a badge.
  - Fiona's was cancelled while running, and the rest drained. The badge went away, and "Done: … Open it
    from Tasks" toasts appeared.
  - Open went to Benedict's Studio, asking first because a style draft was unsaved.
  - A remembered id from an older boot showed as lost, and Clear lost removed it.
  - Open on the finished style brought its draft back from another page.
  - There were no console errors. The style-maker and border browser checks were rerun and pass.
  - Screenshots: `docs/shots/tasks-{queue,done,lost,open-style}.png`.

### [x] S-6: The Trump card border on the real models (GPU: ask first)
- What: after merging and rebuilding, use the Amber style with a Trump card border. Draw two NPCs on FLUX.2
  and one on SDXL.
- Check:
  - the frame is drawn, and the bottom band is plain enough that the plate sits well;
  - the model hasn't written its own text;
  - the name is legible;
  - you judge it a Trump card;
  - record each drawing's time.
- Needs: S-1 to S-5 merged and deployed. Your OK, with the GPU idle (you may be playing).
- Ticket: JotunheimPress/jp-parent#96
- Done 2026-12-04: the user ran it on the real models on :7865 and confirmed it works ("borders work, amberr style works"). Times weren't recorded.

## Likely failures

1. **The model fills the bottom band with ornament or letters**, despite "plain, empty band" and "no text".
   → The plate's 85% cover hides most of it, and the negative keeps "text" for SDXL. → S-6 looks for it.
   If it's common, the band line gets stronger.
2. **A name in a script the chosen font lacks** comes out as boxes. → DejaVu Serif is used for any name
   with letters outside Latin. → S-2 test.
3. **A long queue holds a quick job back:** 20 portraits at up to 10 minutes each, with a style behind them.
   → The panel shows how many are ahead, and any of your own can be cancelled. → S-5.
4. **npc_maker restarts with jobs queued.** → They're lost. The page remembers their ids, and the panel
   says so. → S-5 test.
5. **A frame drawn on a portrait-shaped canvas looks cramped** next to a card's proportions. → The GM sets
   the width and height in the style (D-4 of STYLE_MAKER_PLAN.md: the AI doesn't choose sizes). → S-6
   notes it.

## Not doing

- A queue that survives restarts (the user chose memory).
- Changing `/api/v1`'s one-job-at-a-time contract (D-7).
- Borders on uploaded portraits, or re-lettering a portrait after a rename (D-5).
- Separate queues for text and pictures (D-8).
- Showing the Create with AI interview turns in the panel: they aren't jobs.

## Decided while building

- **D-13: The frame goes in the prompt's last line, which is never dropped for length.** It reads "Single
  subject, framed by {description}[, with a plain, empty band across the bottom of the frame]. No text, no
  watermark." Why: the length trim drops style lines from the end but keeps the last, so the frame survives a
  long card. Cost if wrong: none. (Claude)
- **D-14: A drawing that falls back to a preset keeps the style's border.** Without this, the fallback would
  drop the frame and the name. Cost if wrong: none. (Claude)
- **D-15: A name goes on two lines whenever that letters it larger,** not only when one line can't fit. Why:
  60 characters fit on one line at about 16 px, which is too small to read. Cost if wrong: none. (Claude)
- **D-16: On a picture too small for a 24 px plate** (the fakes' 64×80), the plate and the lettering shrink
  to stay inside the band. Cost if wrong: none; real pictures are 512 px or more. (Claude)
- **D-17: Make a style with AI writes a border only when the GM or a passage speaks of a frame, a card, a
  border or an edge.** Otherwise it leaves it empty, and a border on the project default isn't carried into
  the draft. Why: a frame on a style that didn't ask for one is a surprise. Cost if wrong: a GM who wanted one
  types it in. (Claude)
- **D-18: The fake ComfyUI draws at `FAKE_COMFY_SIZE` when that's set** (tests keep 64×80), so a browser run
  can show the plate. Cost if wrong: none. (Claude)
- **D-19: A cast from a document is outside the 20-job cap.** Its people are queued together, however many,
  as before. Why: a cap could stop a 25-person cast halfway. Cost if wrong: a big cast fills the queue ahead
  of other jobs. They can be cancelled one by one. (Claude)
- **D-20: A finished style's Open link (`#/portrait-style/job:<id>`) reopens its draft.** Without it, a style
  finished while the GM was on another page was out of reach. Cost if wrong: none. (Claude)
- **D-21: The "it's done" toast says "Open it from Tasks"** rather than holding an Open button: wapyt's
  toasts are text only. Cost if wrong: one more click. (Claude)
- **D-22: The panel asks for the list as soon as it's opened,** not at the poller's next 2 s turn, so it never
  opens on an old list. Cost if wrong: none. (Claude)
- Test note: Playwright's `wait_for_function` stalled the page's timers in this headless run, and every
  `asyncio.sleep` in the page stopped resuming. The browser checks wait with plain timeouts instead. Probes
  with plain waits showed the app polling normally.
