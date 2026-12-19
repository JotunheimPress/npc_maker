# Fast or detailed create

Status: approved 2026-12-03

Making an NPC from a document or a brief can now run either way. **Detailed** reads the text, then asks the GM
the rest (what npc_maker#12 built). **Fast** reads the text the same way, then the AI fills every field still
open, marked as the AI's, for a complete NPC at once. The user (2026-12-03): "we may want a detailed create, or
we may want a fast create." The reading never invents in either mode: what the text says is `source`; in fast
mode everything else is `ai`, which the GM asked for by choosing fast, like pressing Generate.

## Today
- `main.py`:
  - `cast_person(w, source_id, person, progress, doc)` (line ~1072) reads (digest, fill), then
    `creator.after_source` leaves the interview `asking`.
  - `npc_from_brief(w, brief, progress, tags)` (line ~810) does the same, with the brief as `brief.txt` and
    `tags` in `iv.context["tags"]`.
  - `start_cast_jobs(w, source_id, names)` (line ~1108) queues one `cast-person` job per name.
- Before #12 (`8db8fd4`) both flows set `iv.deeper = True`, ran `creator.generate` (every open field, required
  and optional, in groups of `DECIDE_GROUP`), failed the job if a required field was still open, and the brief
  then imported (`creator.do_import`). That is the fast mode, brought back as an option.
- `pantheon_web/api_v1.py`: `Brief` (line ~571, `brief`, `tags`), `POST …/npcs/from-brief` (line ~593),
  `CastPick` (line ~808, `source_id`, `names`), `POST …/cast-from-document` (line ~843). `JobOut` has
  `interview_id` and `npc`.
- `appcode/bff/creator.py` `cast_make(project_id, source_id, names)` (line ~174);
  `appcode/ui/creator.py` the cast panel, "Make them" (line ~164).
- npc_maker has no page for a brief: it is API only.
- `REQUIREMENTS.md` acceptance 3: "A client creates an NPC from a one-line brief through the API and gets a
  complete, editable template." Mythwarden's `REQUIREMENTS.md` X-8 lists "an NPC from a brief as a job".

## Decisions
- **D-1: a `mode` of `"detailed"` or `"fast"`.** Detailed is #12's read-then-ask. Fast reads the same way,
  then runs `creator.generate` with `deeper` on (optional fields too) and fails the job if a required field is
  still open, as before #12. (user)
- **D-2: the API defaults to fast** (`from-brief` and `cast-from-document`); **npc_maker's cast panel makes the
  GM pick** each time. (user)
- **D-3: a fast brief joins the project** (imported, the job's `npc` set, as before #12). **A fast cast person
  ends `generated`** in Create with AI, for the GM to review and import. A detailed one of either waits
  `asking`. (user)
- **D-4: the fast and detailed reading are the same code** (digest, fill, the #11 filter). Only what follows
  differs, so a fast NPC's `source` fields are exactly what a detailed one's would be. (Claude)
- **D-5: in a fast NPC every field the AI wrote is `ai`,** visible in its interview, as for Generate. No new
  marking on the card. (Claude)
- **D-6: no brief page.** The brief stays API only; the cast panel is the only page that gets the choice.
  Cost if wrong: a GM in npc_maker's own pages can't run a brief; a later step can add one. (Claude)
- **D-7: an unknown `mode` is a 400** (`invalid-request`, `field: mode`). (Claude)

## Open questions
(none)

## Steps
### [x] S-1: The brief and the cast run fast or detailed
- Files: `main.py`, `pantheon_web/api_v1.py`, `openapi/v1.json`, `README.md`, `tests/test_brief.py`,
  `tests/test_cast_from_document.py`
- Interfaces:
  - `main.npc_from_brief(w, brief, progress=None, tags=(), mode="fast")` returns `{"interview_id"}` when
    detailed, and `{"interview_id", "npc_id"}` when fast.
  - `main.cast_person(..., mode="fast")` and `main.start_cast_jobs(w, source_id, names, mode="fast")`.
  - `Brief.mode` and `CastPick.mode`: `Literal["fast", "detailed"]`, default `"fast"`, each with a description.
  - `JobOut.npc` is set for a fast brief.
- Values:
  - fast job progress: "Reading …", then "Deciding the rest", then (brief) "Adding them to the cast".
  - Fast failure, kept from before #12: "the model left … undecided; nothing was made" (brief), "the model left
    … undecided" (cast).
- Check: `.venv/bin/python -m pytest -q tests/` passes, with tests that:
  - a brief with no `mode` is fast: the job's `npc` is set, the NPC is in the project with the brief's and the
    client's tags, its interview is `imported` with `source` and `ai` fields and `deeper` on;
  - a brief with `mode: "detailed"` waits `asking` with no `ai` field, as #12's tests;
  - a cast with no `mode` ends `generated`, and with `"detailed"` ends `asking`;
  - a fast and a detailed read of the same document set the same `source` fields;
  - `mode: "quick"` is a 400 with `field: mode`;
  - a fast brief whose model decides nothing fails, and nothing joins the project.
- Needs: nothing
- Ticket: JotunheimPress/jp-parent#79
- Done 2026-12-03: `.venv/bin/python -m pytest -q tests/` → 394 passed, 27 skipped. New tests:
  - a brief with no `mode` is fast: the job's `npc` has the brief's and the client's tags and a first line; its
    interview is `imported`, `deeper` on, `role` `source`, appearance and secrets `ai`;
  - a fast brief the model leaves open fails, and no NPC is added;
  - `mode` "quick", "" or "FAST" is a 400 whose detail starts with `mode` (brief and cast);
  - a cast person with no `mode` ends `generated` (`npc` null), with `source` and `ai` fields;
  - a fast and a detailed read of the same document give the same `source` fields.
  #12's tests now send `mode: "detailed"`, and pass.

### [x] S-2: The cast panel asks which
- Files: `appcode/bff/creator.py` (`cast_make(..., mode)`), `appcode/ui/creator.py`, `tests/smoke_web.py` if
  the cast panel is in it, else a test of the BFF call
- Values:
  - Two buttons in place of "Make them":
    - "Make them, detailed", titled "Read the document, then ask me the rest".
    - "Make them, fast", titled "Read the document, then let the AI fill the rest".
  - No default is pre-chosen.
  - The panel's line: "Tick who to make. Each is read from the document on its own, one at a time. Detailed asks
    you what the document doesn't say; fast lets the AI fill it, marked as the AI's. Either way, you review and
    import each one."
  - When done: "Done: N ready in Your interviews."
- Check: the whole suite passes; a BFF test shows `cast_make(…, "detailed")` and `(…, "fast")` start jobs of
  that mode and an unknown mode is refused; the browser smoke test passes, with a screenshot of the panel's two
  buttons if the smoke test can reach it with the fake KoboldCPP.
- Needs: S-1
- Ticket: JotunheimPress/jp-parent#80
- Done 2026-12-03: `.venv/bin/python -m pytest -q tests/` → 395 passed, 27 skipped. New test: the page's
  `cast_make` starts the jobs with the mode picked ("detailed", "fast"), and "quick" is refused by the real
  `start_cast_jobs` ("mode: fast or detailed"). The panel has the two buttons, titles and lines in Values, no
  primary one. The browser look moves to S-4 (D-10).

### [x] S-3: The requirements say both
- Files: `REQUIREMENTS.md` (npc_maker), `../mythwarden/REQUIREMENTS.md`
- Values:
  - npc_maker acceptance 3: "A client creates an NPC from a one-line brief through the API, either fast (a
    complete, editable template; what the brief doesn't say is filled by the AI and marked as such) or detailed
    (an interview that asks the GM the rest)."
  - npc_maker R-19's brief: "create an NPC from a short brief, fast or detailed".
  - Mythwarden X-8: "an NPC from a brief as a job, fast or detailed".
- Check: both files read as above; npc_maker's PR carries its own; Mythwarden's is its own small PR, linked.
- Needs: S-1
- Ticket: JotunheimPress/jp-parent#81
- Done 2026-12-03: `REQUIREMENTS.md` acceptance 3 and R-19 read as in Values; Mythwarden's X-8 on its branch
  `docs/brief-fast-or-detailed` (`8a53e94`), its own PR, linked from this one.

### [x] S-4: On this machine (changes the running service and uses the GPU: ask first)
- Does: rebuild npc_maker, then, **only with the user's OK at that moment**, make Tomas Pell fast and
  Captain Idris Moor detailed from the Lantern Street document, and one fast brief.
- Undo: rebuild from `master`; delete the interviews and the brief's NPC.
- Check:
  - Tomas (fast) ends `generated`, with the same `source` fields a detailed read gives (#12's run: role,
    personality, speech, goals, age, people, setting) and the rest `ai`.
  - Moor (detailed) waits `asking`.
  - The brief's NPC is in the project with its tags.
  - The times are written here.
  - A screenshot of the cast panel's two buttons (D-10).
- Needs: S-1, S-2, the user's OK
- Ticket: JotunheimPress/jp-parent#82
- Runs 2026-12-03, with the user's OK; KoboldCPP had **Rocinante-X-12B** loaded (not Cydonia 24B):
  - Run 1 (before S-5): the modes took the right paths, and the fast brief joined the project with its tags in
    37 s. But both cast reads wrote invented notes as `source` (Moor's beard, hat, past). That gave S-5; both
    interviews were deleted.
  - Run 2 (S-5, 60% share): 20 and 29 invented notes dropped; "hardworking" and "occasionally the harbor"
    still rode on true notes. That gave D-12; both interviews were deleted.
  - Run 3 (D-12), the one this tick stands on:
    - Tomas, fast: `generated` in 128 s. `source`: role "Apprentice at Wren Halloway's lamp shop on Lantern
      Street", appearance "A nervous boy of fifteen with a cracked voice and big ears, who dreams of the navy.",
      personality "Nervous, dreamy", setting "The lamp shop on Lantern Street", tags. The rest `ai`; look
      fields open (they are never invented). 21 notes dropped.
    - Moor, detailed: `asking` in 37 s, every field open. The 12B model answered his digest in a shape the
      reader doesn't take (no notes kept, none dropped), so nothing was read: safe, but nothing settled.
    - Brief, fast: joined the project with `fd-check` in 220 s (the GPU was slow then: one 161-token answer took
      69 s). `source`: "Ferrywoman at the north landing", setting "North Landing"; 22 notes dropped; the rest
      `ai`.
  - The cast panel in the browser: `docs/shots/cast-panel-fast-or-detailed.png`, the two buttons with their
    titles and the line in S-2's Values.
  - Done 2026-12-03: every `source` value of run 3 is said by its text.

### [x] S-5: Reading keeps only what the document says, whatever model runs
Added 2026-12-03, after S-4's first run: KoboldCPP had Rocinante-X-12B loaded (not Cydonia 24B), and its
digest wrote a whole person for Captain Moor (a thick beard, a tricorn hat, raised near the docks), which fill
marked `source`. The digest prompt's "only what the text says" held on Cydonia and not on this model. The user
chose a check in code, built here and run again in S-4 (user, 2026-12-03).
- Files: `services/creator.py` (`grounded`, `digest`, `fill_from_sources`), `tests/test_grounded_reading.py`,
  test documents in `tests/test_cast_from_document.py` and `tests/test_creator.py` that now say what their
  stubbed notes say
- Interfaces: `creator.grounded(value, text, share=0.6) -> bool`, `creator.keep_grounded(value, text) -> str | None`
  (D-12)
- Values:
  - A digest note is kept only if at least 60% of its content words (small words like "the", "of", "years",
    "old" left out; a plural `s` taken off; words of five letters or more matching on their first five) are in
    the part of the document it was read from.
  - A filled value, or each item of a list, is kept only if the same holds against all of the interview's
    notes.
  - What is dropped stays open, to be asked (detailed) or decided as `ai` (fast).
  - Each drop is logged on `npc_maker.model_calls`: "digest …: dropped N note(s) the text doesn't say", "fill:
    dropped <key>, not in its notes".
- Check: `.venv/bin/python -m pytest -q tests/` passes, with tests that keep ten real notes from the Lantern
  Street document, drop eleven the 12B model invented, and run a digest and fill whose invented parts are
  dropped.
- Needs: nothing
- Ticket: JotunheimPress/jp-parent#83
- Done 2026-12-03: `.venv/bin/python -m pytest -q tests/` → 417 passed, 27 skipped (`tests/test_grounded_reading.py`
  22 passed). Four older tests had stubbed notes their own test documents never said; their documents now say them.

## Likely failures
1. A client that sent no `mode` before #12 expected an NPC, and one written since #12 expects an interview →
   fast is the default again, so the first works; the second must send `detailed` → S-1's tests, README.
2. Fast mode's Generate can't fill a required field on the real model → the job fails and nothing joins, as
   before #12 → S-1's failure test.
3. Fast reading drifts from detailed reading (e.g. someone adds a step to one path) → S-1 compares their
   `source` fields.
4. The GM picks the wrong button for a long cast → each person is its own job and can be cancelled; the
   detailed ones can still be generated later in Create with AI → nothing new needed.
5. A fast NPC's invented details pass for the document's → they are `ai` in its interview, and the panel's
   line says so → S-2's wording, D-5.

## Not doing
- No brief page in npc_maker (D-6).
- No change to Generate itself. (The reading was changed after all, in S-5.)
- No fast or detailed choice for a document added inside an interview: that interview already asks, and its
  Generate is the fast path.

## Decided while building
- **D-8: a fast job whose model leaves a required field open keeps its interview,** with what was read and
  decided, and says so: "…undecided; nothing was made, and the interview waits in Create with AI for you to
  finish". Before #12 the cast kept it too; the brief's was kept without saying. A failed *read* still leaves
  nothing (#12's review). Cost if wrong: a few half-made interviews to delete.
- **D-9: an unknown `mode` is a 400 whose detail starts with `mode`,** as every body error here; there is no
  separate `field` member (D-7 said `field: mode`). Cost if wrong: none; a client reads the detail.
- **D-11: S-5's check is by words, not by asking a model.** It needs no model and no GPU and holds whatever is
  loaded. It is strict: an inference the text supports in other words ("he/him" for "a boy") is dropped and
  asked. Cost if wrong: a few more questions in detailed mode, or a few more `ai` fields in fast mode.
- **D-12: each part of a note between commas or semicolons is checked on its own, and the made-up parts are
  cut** (`creator.keep_grounded`). In S-4's second run the 60% share still let one invented word ride on true
  ones: "Nervous, dreamy, hardworking", "The lamp shop on Lantern Street, occasionally the harbor". Now those
  are "Nervous, dreamy" and "The lamp shop on Lantern Street". Cost if wrong: a real part written in other
  words is cut, and asked.
- **D-13: review of the branch (code-review skill), fixed:**
  - a fast job that couldn't finish left its interview `generated`, which can't be edited; it now goes back to
    `asking` with what was read and decided, says what's still needed, and offers the two buttons. The same
    when the model goes away while deciding;
  - a choice field (how they act) is no longer word-checked: its fixed label never matches the text, and its
    notes are already checked;
  - the word check reads any script (it was ASCII only, so a Russian note passed unchecked), fails a note with
    a negation the text lacks ("not a smuggler"), and doesn't split "1,000";
  - `npc_from_brief` and `cast_person` refuse an unknown mode themselves; the brief's progress says "Adding it
    to the project"; the README says fast mode leaves the look fields empty unless the text gives them.
  Not changed: the API's fast default, which is the user's (D-2) and brings back the brief as it was before #12.
- **D-10: the panel's screenshot is taken in S-4, on the rebuilt app.** `tests/smoke_web.py` runs against a
  live app and never opens the cast panel (it needs the model to list people). Cost if wrong: a layout fault
  is seen only then.
