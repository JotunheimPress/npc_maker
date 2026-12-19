# Read the document, then ask

Status: approved 2026-12-03

When npc_maker reads a document to make an NPC, it takes in only what the document says and asks the GM about
the rest. Today two flows go further: after reading, the model decides every field still open and the NPC is
ready to import (a cast from a document) or is imported at once (an NPC from a brief). That is how Captain
Idris Moor got an appearance his document never gives. The user's rule (2026-12-03): document processing
ingests the details and puts them in place, leaving other details to be asked. The AI writes a field only when
the GM asks it to ("You decide", or Generate), marked as the AI's.

## Today
- `main.py`:
  - `cast_person` (line ~1065), one job per picked person: sets `iv.deeper = True`, digests the document,
    fills from it, then `creator.generate` decides every open field (required and optional), and fails the job
    if a required field is still open ("the model left … undecided"). The interview ends `generated`.
  - `npc_from_brief` (line ~801): the brief is the source; it sets `iv.deeper = True`, digests, fills,
    generates, then imports. The job's result is the NPC.
  - `iv_add_source` (line ~722), a document added inside an interview: digest, fill, then
    `creator.after_source`, which says what it settled and, with required fields open, offers "Ask me about
    the rest" / "Generate now" without a model call. This already follows the rule.
- `pantheon_web/api_v1.py`: `POST …/npcs/from-brief` (line ~593) starts the brief job and puts `tags` and the
  client's manifest tags on the NPC it made. `POST …/interviews/{id}/import` (line ~556) puts manifest tags on
  an imported NPC. `JobOut` has `interview_id` and `npc`.
- `appcode/ui/creator.py` (line ~110–165): the cast panel says each person is "generated on its own … then
  waits here for you to review and import".
- No other repo calls `from-brief` or `cast-from-document` (searched `~/development`, 2026-12-03).
- Reading itself: `digest` notes only what the text says, and `fill_from_sources` writes values from the notes
  only. On the real model this kept to the text (DIGEST_FILL_PLAN.md Q-1, branch `feature/digest-fill-merge`).
  #11 drops values that only say nothing is known.

## Decisions
- **D-1: a cast person stops after reading.** No Generate. The interview is left `asking`, with what the
  document settled marked `source`, and `after_source`'s message naming the required fields still open, with
  "Ask me about the rest" and "Generate now". Optional fields are asked only after Go deeper (`deeper` stays
  False). (user)
- **D-2: an NPC from a brief follows the same rule.** The brief fills what it says; the interview waits in
  Create with AI; nothing joins the cast until the GM imports it. (user)
- **D-3: "You decide" and Generate still let the AI write open fields, marked `ai`.** That's the GM asking,
  not document reading. (user)
- **D-4: no model call after reading.** `after_source`'s message is code, so a cast person costs only the
  digest and fill calls (about 30–45 s, against 98–158 s today). When the document settles every required
  field, it makes the offer as today (`advance`), which needs no question call either. (Claude)
- **D-5: the brief job's result becomes the interview.** `JobOut.interview_id` is set and `npc` stays null for
  it; the API description and README say so. Nothing outside npc_maker calls it, so no client breaks. Cost if
  wrong: a future client written against the old description. (Claude)
- **D-6: a brief's `tags` go into the interview's Tags field, as the GM's (`yours`).** Manifest tags are put on
  at import, as for any interview (`import_interview`). (Claude)
- **D-7: the cast job no longer fails when required fields are open.** Open fields are now expected; they are
  the questions. It still fails when the model can't be reached, and the listing job is unchanged. (Claude)

## Open questions
(none)

## Steps
### [x] S-1: A cast person is read, then waits for the GM's answers
- Files: `main.py` (`cast_person`), `appcode/ui/creator.py` (the cast panel's wording),
  `tests/test_cast_from_document.py`
- Interfaces: `cast_person(...)` returns `{"interview_id", "name"}` as today. The interview's status is
  `asking`, and its last turn is `after_source`'s.
- Values:
  - Cast panel, before making: "Tick who to make. Each is read from the document on its own, one at a time,
    then waits in Your interviews for you to answer what the document doesn't say."
  - After: "Done: N read. Open each below to answer the rest."
  - The pick card's line: "It lists the people the document describes; you pick who to make, then answer what
    it doesn't say."
- Check: `.venv/bin/python -m pytest -q tests/` passes, with tests that:
  - a cast person makes digest and fill calls and **no** decide call;
  - its interview is `asking` with `deeper` False, its document fields are `source`, and no field is `ai`;
  - its last turn names the required fields still open, with "Ask me about the rest" and "Generate now";
  - a document that settles every required field ends with the offer;
  - the job doesn't fail with required fields open;
  - the #9 look test still passes, through Ask me about the rest → answers → Generate.
- Needs: nothing
- Ticket: JotunheimPress/jp-parent#76
- Done 2026-12-03: `.venv/bin/python -m pytest -q tests/` → 383 passed, 27 skipped. New tests:
  - a cast person makes no decide call, is `asking` with `deeper` False, has its document fields `source`
    and no `ai` field, and ends with "I read salt-road.md. It settles role in the story, age. … Still needed:
    appearance, personality, …" and the two buttons;
  - a document that settles every required field ends `offered`;
  - the job is `done` with required fields open.
  The #9 look test and the out-of-room test now press Generate now (`POST …/generate`) before import, and pass.
  The cast panel's three lines are as in Values.

### [x] S-2: An NPC from a brief is read, then waits for the GM's answers
- Files: `main.py` (`npc_from_brief`), `pantheon_web/api_v1.py` (the brief route and its description),
  `openapi/v1.json`, `README.md`, `tests/test_brief.py`
- Interfaces:
  - `POST …/npcs/from-brief` takes the same body.
  - Its job, when done, has `interview_id` and `npc: null`.
  - New description: "Start an NPC from a brief: the brief fills what it says, and the interview waits in Create
    with AI for the rest. Nothing joins the project until it is imported (`POST …/interviews/{id}/import`)."
- Values: `tags` from the body set the interview's Tags field as `yours`.
- Check: `.venv/bin/python -m pytest -q tests/` passes, with tests that:
  - a brief makes no decide call and imports nothing (the project's NPC count is unchanged);
  - the job's `interview_id` names an `asking` interview with no `ai` fields;
  - the body's tags are in its Tags field;
  - importing it through the API puts a client's manifest tags on the NPC.
- Needs: nothing
- Ticket: JotunheimPress/jp-parent#77
- Done 2026-12-03: `.venv/bin/python -m pytest -q tests/` → 384 passed, 27 skipped. New tests:
  - a brief makes no decide call, adds no NPC, and its job is `done` with `npc` null and `interview_id`
    naming an `asking` interview (`deeper` False) with `role` from the brief and no `ai` field;
  - a brief that settles nothing still waits ("doesn't settle anything");
  - after the GM answers, generates and imports, the NPC has the brief's tags (a 43-character one too, D-8)
    and the client's manifest tag.
  The route's description, `openapi/v1.json` and the README say how it works now.

### [x] S-3: On this machine, the Lantern Street cast reads and asks (changes the running service and uses the GPU: ask first)
- Does: rebuild npc_maker from the branch, then, **only with the user's OK at that moment**, make Tomas Pell
  and Captain Idris Moor from the same Lantern Street document.
- Undo: rebuild from `master`; delete the two interviews in Create with AI.
- Check:
  - The `model call` log shows digest and fill per person and no decide.
  - Each interview's `source` fields hold only what the document says: Tomas's age, big ears, cracked voice,
    nervousness, the navy and the lamp shop; Moor's watch, drinking and smugglers. Every other field is open.
  - The times are written here.
  - The user opens one in Create with AI and sees what's still needed, with the two buttons.
- Needs: S-1, S-2, the user's OK
- Ticket: JotunheimPress/jp-parent#78
- Run 2026-12-03, rebuilt from `feature/read-then-ask`, with the user's OK:
  - Log: per person one digest and one fill, no decide. Tomas 31.4 s, Moor 24.4 s (baseline 118 s and
    158 s).
  - Tomas, `source`: role (apprentice at the lamp shop), personality "nervous", speech "has a cracked voice",
    goals "dreams of joining the navy", age "fifteen years old", people (Wren), setting (the lamp shop). Open,
    and named as still needed: appearance, first line.
  - Moor, `source`: role (watch, drinks excessively, knows every smuggler by name), people (Wren), setting
    (across from the lamp shop). Still needed: appearance, personality, way of speaking, what they want, first
    line.
  - No value says more than the document. One detail the document gives was **missed**: Tomas's big ears
    (earlier runs noted it). The digest notes vary between runs; a miss leaves the field open to be asked.
  - Done 2026-12-03: the user opened Tomas in Create with AI and said it looks right.

## Likely failures
1. A cast person's interview is opened with no question showing → `after_source`'s turn carries the two
   buttons → S-1 checks the last turn.
2. A document settles every required field → `advance` makes the offer and no question is asked → S-1's
   test.
3. A client still reads `npc` from a brief job → it's null and `interview_id` is set; no client in
   `~/development` reads it → S-2's test and README.
4. A brief's tags or a client's manifest tags are lost now that nothing is imported at once → Tags field, and
   manifest tags at import → S-2's tests.
5. The model notes a guess while digesting ("probably…") → fill writes it as `source` → S-3 reads each
   `source` value against the document; a failure there gets its own plan.

## Not doing
- No change to the interactive interview's documents (already read, then ask), or to "You decide" and
  Generate (D-3).
- No change to the people listing or to digest's and fill's prompts.
- Interviews made before this keep their status; nothing is re-run.

## Decided while building
- **D-8: a brief's tags are kept with the interview (`context.tags`) and put on the card it makes, not in its
  Tags field.** The Tags field holds 6 tags of 30 characters; the brief API takes 32 of 64, so D-6 would have
  cut some. The GM still sees and edits them on the NPC once imported. Cost if wrong: they don't show in the
  interview's Tags field before import.
