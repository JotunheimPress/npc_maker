# Original, established and AU characters

Status: approved 2026-12-28 (owner), done 2026-12-28

Create with AI treats every character as new. Ask it for one from a book and it fills what it doesn't know with
inventions that read like facts. The GM will be able to say what a character is based on: their own idea, an
established character, or an altered version of one. The AI is told which, and what it filled from memory is
labelled as not checked. A small repeatable comparison shows whether a prompt change helped.

From the owner's request of 2026-12-28 and the two briefs they gave with it. The designer prompt it builds on is on
`feature/character-designer-prompt`.

## Today

- `services/creator.py`: `question_prompt` and `decide_prompt` build the asking and deciding prompts;
  `digest_prompt` and `fill_from_sources` read documents and may add nothing. `start(kind, title)` makes the
  interview. `coerce` cuts a value at the aspect's `max_chars`, in the middle of a word if need be.
- `AspectState.status` (`models/schema.py`) says who settled a field: `yours`, `ai`, `source`. The page shows it as a
  tag, and the review as words (`appcode/ui/creator.py`: `STATUS`, `_render_bar`). The card made at the end doesn't
  carry it (`creator_kinds._card`).
- `mode` is already a word here: `fast` or `detailed`, for briefs and casts (`main._check_mode`).
- `/api/v1` `POST …/interviews` takes `kind` and `title`; `POST …/npcs/from-brief` takes `brief`, `tags`, `mode`.
  Whimsy calls the first (`whimsy/services/npc_client.py`).
- On the local model (Cydonia 24B Q4, 2026-12-28; two runs each of Hermione Granger and Corwin of Amber, with the old
  prompt and with the designer prompt), all eight characters stated errors as fact: glasses for Hermione, a facial scar
  for Corwin, his brother Random as his son. The model gives no sign that it is guessing.
- Must not change: an interview with none of the new fields sends the same prompts, byte for byte. Reading a document
  adds nothing. A field that is `yours` is never overwritten by the AI.

## Decisions

- **D-1: Three bases: original, established, altered (shown as "Alternate version").** (user)
- **D-2: It is called `basis`, not mode.** `mode` already means fast or detailed. (Claude)
- **D-3: The default is original, and it adds nothing to the prompts.** Every present client and stored interview
  works as before. (user: stay compatible; Claude: how)
- **D-4: One label, "from memory, not checked", instead of five evidence statuses.** It goes on every `ai` field of an
  established or altered character. It is worked out from `basis` and `status`, so nothing new is stored. The model is
  not asked how sure it is: it can't tell. For an altered character it goes on every `ai` field, because code can't tell
  which ones describe established lore. Cost if wrong: right and wrong guesses look alike until the GM checks.
  (user agreed to simplify)
- **D-5: Only the GM or a document settles a fact.** No field is ever called canon. (Claude)
- **D-6: The point in the story is free text,** e.g. "just after Patternfall". Real dates and events stay in
  narrative_engine's eras, where each era has its own cast. (Claude)
- **D-7: The basis can be changed until the character is generated.** Fields already filled stay as they are; the label
  follows the new basis. (Claude)
- **D-8: The label stays in the interview and its review, not on the card.** narrative_engine and other clients read
  cards and have no use for it. Cost if wrong: after import the GM must open the interview to see it. (Claude)
- **D-9: No separate fields for fears, loyalties or limits.** They go in Personality, which narrative_engine already
  puts in its prompts. (Claude)
- **D-10: A cast made from a document stays original.** The document is its source, and the AI's fields are already
  marked. (Claude)
- **D-11: The comparison is run by hand, never by the test suite.** It needs the model for minutes at a time. (Claude)
- **D-12: What is different about an altered character has its own field, and it is optional.** The interview asks for
  name, role and looks first, so a changed parentage could otherwise come too late to shape them. (user)
- **D-13: Danar Carstairs, the owner's own character, stays out of this repository,** which is public. The comparison
  reads him from a file outside it. (Claude; the owner may allow it later)

## Open questions

(none)

## Steps

### [x] S-1: a long answer from the AI ends at a sentence, not in the middle of a word
- Files: `services/creator.py` (`coerce`), `tests/test_creator.py`
- Interfaces: none change.
- Values: over `max_chars`, cut after the last `.`, `!` or `?` in the second half of the allowed length; else at the
  last space. Lists cut each item the same way. What the user types is cut the same way.
- Check: `.venv/bin/python -m pytest -q tests/test_creator.py` passes, with cases for a long paragraph, one long
  sentence, one long word, and a value exactly at the limit.
- Needs: nothing
- Ticket: #1
- Done 2026-12-28: `tests/test_creator.py` → 38 passed, 1 skipped; the whole suite fails only the two sign-in tests that fail on `master`.

### [x] S-2: an interview knows what its character is based on
- Files: `models/schema.py`, `services/creator.py`, `main.py`, `pantheon_web/api_v1.py`, `openapi/v1.json`,
  `tests/test_interviews.py`, `tests/test_brief.py`
- Interfaces: `Interview.basis: "original" | "established" | "altered"`, `.work`, `.moment`, `.changes` (text). The same
  four, all optional, on `POST …/interviews` and `POST …/npcs/from-brief`. `PUT …/interviews/{id}/basis` takes all four
  and answers with the interview view.
- Values: `work` (the book, film or game) and `moment` at most 200 characters, `changes` at most 1000. An unknown basis
  is a 422 in the API and reads as `original` from storage. `established` and `altered` need `work`:
  400, "say which work they come from". The PUT is a 409 once generated.
- Check: `.venv/bin/python -m pytest -q tests/` has no failure that `master` doesn't: a request without the new fields
  makes an `original` interview; a stored interview from before opens; a tester and a viewer can't change the basis; the
  OpenAPI drift test passes.
- Needs: nothing
- Ticket: #2
- Done 2026-12-28: the whole suite → 528 passed; it fails only the two sign-in tests that fail on `master`.

### [x] S-3: the AI is told, and what it fills from memory is labelled
- Files: `services/creator.py`, `services/creator_kinds.py`, `main.py` (`_interview_view`), `tests/test_creator.py`
- Interfaces: `creator.basis_text(iv) -> str`, put before "Settled so far" by `question_prompt` and `decide_prompt`
  only. The interview view and each review row gain `unchecked: bool`.
- Values:
  - established: "This is {name}, an established character from {work}. Keep to what the work says. Don't mix in other
    periods. Leave a field out if you don't know it."
  - altered: "This is an altered version of {name} from {work}. What is different, and always wins: {changes}.
    Everything else keeps to the work."
  - both, with a moment: "It is {moment}. They know nothing of what happens later."
  - a part whose value is empty is left out; `changes` and `moment` are fenced as information, as `_about` does
- Check: same command: the prompts of an `original` interview equal the saved ones exactly; `digest_prompt`, the fill
  prompt and `answer_prompt` never hold the text; `unchecked` is true for `ai` fields only, and only when not original;
  a required field the model leaves out gets its second try and is then left open, as today.
- Needs: S-2, and `feature/character-designer-prompt` merged
- Ticket: #3
- Done 2026-12-28: the whole suite → 534 passed; it fails only the two sign-in tests that fail on `master`. An
  original character's prompts were compared with `master`'s for every field: identical.

### [x] S-4: the page asks what they are based on, and shows the label
- Files: `appcode/ui/creator.py`, `appcode/bff/creator.py`, its styles, `tests/test_bff_signatures.py`,
  `tests/smoke_web.py`
- Interfaces: `Creator.basis(project_id, iid, basis, work, moment, changes)`
- Values: before the first question, three choices: "My own character" (chosen), "From a book, film or game",
  "Alternate version". The last two show "Which one?" and "When in the story? (optional)", and the last also "What's
  different?". Under them: "The AI often gets details wrong from memory. Adding a document about them helps." The tag on
  a labelled field reads "AI, not checked", its title "AI-generated from model knowledge. Not independently verified
  against source material."
- Check: the suite as in S-2, then in a browser on a throwaway data folder and a fake model, at desktop and phone width:
  each choice saves and survives a reload, and the label shows in the draft panel and the review.
- Needs: S-2, S-3
- Ticket: #4
- Done 2026-12-28: the whole suite as in S-3; in Chromium at 1280 and 390 px on throwaway data and a fake model: each
  choice saves and survives a reload, nothing starts without the work's name, and the label shows in the draft and the
  review; no page errors. Of `tests/smoke_web.py`, only `creator_steps` was run.

### [x] S-5: a prompt change can be compared before it is merged
- Files: `eval/characters.py`, `eval/characters.json`, `eval/README.md`, `tests/test_eval_characters.py` (all new),
  `.gitignore` (`eval/results/`)
- Interfaces: `python eval/characters.py --repo <checkout> --out <file> --runs N [--extra <file>]`, then
  `--compare <a> <b>` writes one Markdown page with the two side by side.
- Values: Hermione Granger at the start of her fourth year, Corwin, Fiona just after Patternfall, Benedict, and an
  original innkeeper; Danar before he learns his ancestry through `--extra` (D-13). Each has a basis, and the established
  ones a short list of facts, each naming the book it is from. A fact is a pattern that must, or must not, appear. The
  same seeds for both sides. It counts facts right and wrong, unreadable answers, fields left open, values cut short,
  tokens and seconds. It says how many runs it had and never declares a winner.
- Check: with a fake model, `tests/test_eval_characters.py` finds a planted wrong fact and a cut value. Then one real
  run of all of them on the owner's machine, read through by hand. A full comparison with two runs a side takes about half
  an hour of the model's time (about 95 s a character, measured 2026-12-28): **ask before running it**.
- Needs: S-3 for the bases
- Ticket: #5
- Done 2026-12-28: tests/test_eval_characters.py → 4 passed; one real run of all of them, 84 to 97 s each, no unreadable
  answer and no field left open. Read by hand: the model ignores "leave out what you don't know" and still invents facts
  about established characters. The patterns had caught one of seven such errors, so they were widened and the run scored again.

### [x] S-6: Whimsy's Create with AI offers the same choice
- Files, in JotunheimPress/whimsy (paths there), on its own branch once `feature/world-eras` has merged: `services/npc_client.py`,
  `appcode/bff/creator.py`, `appcode/ui/creator.py`, and their tests
- Interfaces: uses S-2's `PUT …/interviews/{id}/basis` and S-3's `unchecked`.
- Values: S-4's words. Shown only for an interview that lives in npc_maker (its id starts `npc-`), and only when its
  view has `basis`, so Whimsy still works with an older npc_maker.
- Check: Whimsy's suite: the choices show for an `npc-` interview, and not for Whimsy's own or an older npc_maker's.
- Needs: S-2, S-3, S-4
- Ticket: #6
- Done 2026-12-28 (JotunheimPress/whimsy#19, `963e776`): Whimsy's suite → 535 passed; the choice shows for an `npc-`
  interview, and not for Whimsy's own or an older npc_maker's. In Chromium against a real npc_maker on throwaway data
  and a fake model: it saves, survives a reload, can be changed until the character is generated, and the label shows in
  the draft and the review.

## Likely failures

1. Another client sends the form without the new fields → original, as before → S-2.
2. The model drops too many fields when told to leave out what it doesn't know → required ones stay open and the page
   asks for them; a fast brief fails as it does today, naming them → S-3, and counted in S-5.
3. `changes` holds words that look like instructions → fenced as information → S-3.
4. The basis is changed while a step is running → the change waits for the step's lock and isn't lost → S-2.
5. The model runs something else, or is busy → the comparison stops and says so, keeping what it has → S-5.

## Not doing

- Five evidence statuses, or asking the model how sure it is (D-4).
- A behavioural guidance call or a role-play prompt compiler: narrative_engine builds what a character is played from.
- Finding source material on the web.
- Choosing another model. S-5 makes that comparison possible later.

## Decided while building

- **D-14: an unknown basis, or a text that is too long, is a 400,** not the 422 S-2 names: this API answers every
  invalid request that way. (Claude)
- **D-15: the work, the moment and what is different are all fenced as information,** and the instructions after the
  fence refer to them, instead of S-3's sentences with the user's words inside. "Leave it out if you don't know it" is
  only in the deciding prompt, and says that speech and greetings are still the AI's to write: a first line is required
  and no book holds it. (Claude)
- **D-16: the choice stays reachable after the questions begin,** through a "Based on" row at the top of the draft: D-7
  allows a change until the character is generated, and the page needed a way to make it. (Claude)
- **D-17: Whimsy's form and draft row are in a module of their own, `appcode/ui/basis.py`,** with no browser imports,
  so its suite can check when they show. (Claude)
