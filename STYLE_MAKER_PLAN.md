# AI-assisted portrait styles

Status: approved 2026-12-04

A GM describes the look they want, for example "Amber characters in the style of the Trumps in the story", and
can add documents that describe it. npc_maker writes a portrait style from that. The style opens unsaved in
the Portrait style editor, where a **Try it** button draws one sample portrait of an NPC the GM picks. The GM
then adjusts and saves it, or drops it. Today a GM has to write every style field by hand.

The user's choices, 2026-12-04: description **plus documents**; **draft plus a sample draw**; **project
styles only**.

## Today

- **A style is a project template** (`services/portrait_templates.py`, `check()`).
  - `style` holds `medium`, `default_setting` and `default_clothing` (text up to 300 characters each),
    `aesthetic`, `lighting`, `detail` and `palette` (lists), and `camera` (`lens`, `aperture`, `composition`,
    `pose`).
  - `model` holds the family, checkpoint, size, steps, sampler, scheduler, cfg and `negative`.
  - A project keeps up to 20 templates. App-wide presets are separate and admin-only.
- **Page:** `appcode/ui/portraits.py` `PortraitStyleView`, which has a list, an editor, and Copy, Make
  default, Save and Delete.
- **BFF:** `appcode/bff/portraits.py` `Portraits`, which has `templates`, `save` and `draw`. A drawing is a
  job (`services/jobs.py`) that calls `main.draw_portraits`.
  - That job compiles the prompt with `portrait_prompt.compile(card, template)` from a **saved**
    template (`main.template_for`).
  - Its pictures are kept as the NPC's candidates, which go after 30 days unless approved.
- **Reading documents** (Create with AI, `services/creator.py`):
  - `read_source(name, data)` reads txt, md, docx and pdf. `chunks()` splits the text.
  - `grounded()` and `keep_grounded()` check that a value's words are in the text.
  - The rule (agreed with the user 2026-12-03): the reading takes in only what the text says. The AI
    fills the rest only when asked, and marks it as the AI's.
- **Models:** text through `main.kobold`, pictures through ComfyUI (`comfyui:8188`). Tests have
  `fake_kobold_server.py` and `fake_comfy_server.py`.

This must not change how saved templates, presets or NPC portraits work, nor the template file format.

## Decisions

- **D-1: Two steps, as Create with AI does.** First, passages about the look are read out of the documents,
  word-checked against the text (`creator.keep_grounded`). Then one call writes the style from the GM's
  description plus those passages. Why: reading and inventing stay apart, so a field can say where it came
  from. Cost if wrong: one extra model call per document part read. (Claude)
- **D-2: Only the document parts that name what to look for are read.**
  - A "What the story calls it" field (e.g. "Trumps") decides which parts. If it's left empty, the
    capitalised words in the description are used.
  - At most 12 parts of ~6,000 characters each, taken in story order.
  - Why: a novel is ~80K tokens, and reading all of it would take ten minutes or more at this machine's speed.
  - Cost if wrong: a passage that describes the Trumps without naming them is missed. The GM can paste it in instead. (Claude)
- **D-3: Each field says where it came from:** "from the story", with the passage it rests on, or "by the AI".
  The marks show only in the draft. A saved style is an ordinary template, so the file format doesn't change.
  Cost if wrong: after saving, nobody can tell which parts the story gave. (Claude)
- **D-4: The AI writes only the look.**
  - It writes `style` and, for SDXL or Z-Image, `model.negative`.
  - The model, size, steps and fallback are copied from the project's default style.
  - The name is the GM's, or the AI's short name if left empty.
  - Why: the model settings are this machine's, and a style generator shouldn't choose them.
  - Cost if wrong: a card-shaped look, say, keeps the default size. The GM can change it in the editor. (Claude)
- **D-5: No living artist's name in a style.** The AI describes the look instead: "painted in oils, rich glazes,
  gilt card border". A name the GM writes themselves is kept. Cost if wrong: a less exact style when the GM
  wanted one artist's look; they can add the name by hand. (Claude)
- **D-6: Try it keeps its picture as an ordinary candidate of the chosen NPC.**
  - It's drawn from the unsaved draft and marked as drawn with an unsaved style
    (`template_id` = `draft`, revision 0).
  - It shows in that NPC's portraits, and goes after 30 days unless approved.
  - Why: it uses the storage, serving and approval that exist, rather than a second picture store.
  - Cost if wrong: an NPC's portrait list gets a sample the GM may not want. They can delete it there. (Claude)
- **D-7: Writing a style is a job, one at a time per GM,** like a cast from a document. It shows progress and can
  be cancelled. Its time limit is 600 s. Cost if wrong: a GM with a portrait job running waits for it to finish. (Claude)
- **D-8: The page only, not `/api/v1`, for now.** Mythwarden builds its screens on the API (REQUIREMENTS.md
  D-11), and this can be added to the API when it asks. (Claude)

## Open questions

None.

## Steps

### [x] S-1: A style is written from a description and passages
- Files: `services/style_maker.py` (new), `tests/test_style_maker.py`.
- Interfaces:
  - `passages(model, text, look_for: list[str], progress=None) -> list[Passage]`. A `Passage` has `text`
    (word-checked) and `where` (part number).
  - `write_style(model, description, passages, base: dict) -> Draft`. A `Draft` has `template` (passes
    `portrait_templates.check`) and `marks`, which map each field (`style.medium`, `style.palette`, …) to
    `{"by": "source"|"ai", "quote": str}`.
  - `look_for_words(description, given) -> list[str]`.
- Values:
  - `PARTS_MAX = 12`, `PART_CHARS = 6000`, `PASSAGES_MAX = 20`.
  - The passages prompt asks for the document's own sentences about how the thing looks, or NONE.
  - The style prompt asks for JSON with the template's style keys. It says to use the passages where they speak, and that each field has to name the passage it took.
- Check: `.venv/bin/python -m pytest -q tests/test_style_maker.py`. With a stubbed model, the tests show:
  - only the parts naming "Trumps" are read;
  - a passage with words not in the text is dropped;
  - each field gets the right mark;
  - an unusable answer gives an error, not a half style;
  - the model settings come from `base`;
  - a living artist's name the AI wrote is dropped.
- Needs: nothing.
- Ticket: JotunheimPress/jp-parent#85
- Done 2026-12-04: pytest tests/test_style_maker.py → 10 passed.

### [x] S-2: The style is written as a job from the page
- Files: `appcode/bff/portraits.py` (`make_style`, plus `job` as today), `main.py` (`make_style` runs S-1
  with the project's default style as `base`), `tests/test_style_maker.py`.
- Interfaces:
  - `Portraits.make_style(project_id, name, description, look_for, sources: [{"name", "data_b64"} |
    {"name", "text"}], request_id) -> job`.
  - The finished job's result is `{"draft": template, "marks": …, "passages": [...]}`.
  - It needs write access to the project.
- Values:
  - A description of up to 1,000 characters.
  - Up to 3 documents, each up to the size Create with AI accepts.
  - The job kind is `style`. Busy says "You already have a style being written".
- Check: pytest. The tests cover:
  - a full run on the fake KoboldCPP server;
  - a reader can't start one;
  - a second start while one runs answers Busy;
  - cancel works;
  - documents are read with `creator.read_source`.
- Needs: S-1.
- Ticket: JotunheimPress/jp-parent#86
- Done 2026-12-04: pytest tests/test_style_maker.py → 14 passed; tests/ → 446 passed, 27 skipped.

### [x] S-3: Try it draws from an unsaved draft
- Files: `main.py` (`draw_portraits` takes `draft: dict | None`, checked with `portrait_templates.check`),
  `appcode/bff/portraits.py` (`draw_sample(project_id, npc_id, draft, request_id)`), `tests/test_portrait_jobs.py`.
- Values: 1 picture. The candidate's `template_id` is `draft` and its revision is 0. The draft's fallback is honoured.
- Check: pytest on the fake ComfyUI server. The tests show:
  - the sample is drawn with the draft's style, not the saved default;
  - it is kept as a candidate of that NPC;
  - an invalid draft names its bad field;
  - saved templates are untouched.
- Needs: nothing (it can be built alongside S-1).
- Ticket: JotunheimPress/jp-parent#87
- Done 2026-12-04: pytest tests/test_portrait_jobs.py → 16 passed (2 new).

### [x] S-4: Make a style with AI on the Portrait style page
- Files: `appcode/ui/portraits.py`, `appcode/static/pantheon.css`.
- Values:
  - A **Make a style with AI** button. Its form has fields for the name, "Describe the look", "What the
    story calls it" (optional), and documents (upload, or paste text).
  - While the job runs, the form shows its progress and a Cancel button.
  - The draft then opens in the editor, unsaved, with "from the story" / "by the AI" marks on each field.
    Hovering over a "from the story" mark shows its passage.
  - **Try it** has an NPC picker (this project's NPCs) and shows the picture when it's drawn.
  - Save and Cancel work as today. Leaving the page with an unsaved draft asks first.
- Check: a browser run with Playwright on a scratch app (`scripts/web-dev.sh`) with the fake KoboldCPP and
  ComfyUI servers. It goes from the form, through the job and the draft with its marks, to Try it and Save.
  Screenshots go in `docs/shots/style-maker-*.png`.
- Needs: S-2, S-3.
- Ticket: JotunheimPress/jp-parent#88
- Done 2026-12-04: a Playwright run on a scratch app (in-memory cast store; fake jp-auth, KoboldCPP and
  ComfyUI) went from the form with a document, through the job, to the draft with its marks and passage,
  the leave prompt, Try it (typing kept) and Save (no marks after), with no console errors. Screenshots:
  `docs/shots/style-maker-{form,draft,try,saved}.png`. pytest tests/ → 446 passed, 27 skipped.

### [x] S-5: The Amber use case on the real models (GPU: ask first)
- What: with your document and description, run it in npc_maker on :7865 after merging and rebuilding.
- Check:
  - every "from the story" field quotes a real sentence from the document;
  - nothing is invented as the story's;
  - Try it gives a portrait you judge to be in that style.
  - Record the times: reading, writing and drawing.
- Needs: S-4 merged and deployed. Your OK, with the GPU idle (you may be playing).
- Ticket: JotunheimPress/jp-parent#89
- Done 2026-12-04: the user ran it on the real models on :7865 and confirmed it works ("borders work, amberr style works"). Times weren't recorded.

## Likely failures

1. **A model that answers in the wrong shape** (Rocinante 12B did, in casting). → The style is refused with a
   clear error rather than a half style, and the passages are kept so a retry doesn't read again. → S-1, S-2.
2. **A long document where the name never appears**, or a misspelling of it. → The job ends with "No passages
   mention Trumps", and the style is written from the description alone, every field marked "by the AI". →
   S-1 test, S-4 shows the message.
3. **The AI writes text past the field limits** (300 characters, list items). → It's trimmed to the limits
   before `check`, and a field that's still invalid is left empty and marked. → S-1.
4. **Try it while a portrait or cast job runs.** → Busy, with what's running, as today. → S-3.
5. **ComfyUI lacks the default style's model.** → The fallback preset is used, as in `draw_portraits`, and the
   picture says so. → S-3.

## Not doing

- App-wide presets made with AI (you chose project styles).
- `/api/v1` endpoints (D-8).
- Reading whole documents without the name gate (D-2).
- The AI choosing models, sizes or steps (D-4).

## Decided while building

- **D-9: Any artist's name the AI writes goes, not only a living one's,** unless the GM's description names
  them. Code can't tell who's living, and "in the style of <name>" is what D-5 is about. Cost if wrong: an old
  master the AI chose is dropped too; the GM can write the name in. (Claude)
- **D-10: A field the AI says rests on a passage is marked "from the story" only if 40% of its words are in that
  passage** (stems count: "painted" for "painting"). Otherwise it's marked the AI's. Cost if wrong: an apt
  paraphrase in other words is marked as the AI's. That errs toward not claiming the story said it. (Claude)
- **D-11: A style job reads up to 2,000,000 characters of each document**, not Create with AI's 200,000
  (`creator.read_source` gained a `limit`). Only the parts that name what to look for reach the model (D-2),
  so a whole novel costs at most 12 calls. Cost if wrong: a large upload takes memory while it's read. (Claude)
- **D-12: A style the model can't write still finishes the job, with `error` and the passages read.** The page
  offers a retry that sends those passages back and skips reading. Cost if wrong: none. (Claude)
- **D-13: The job kind is `style`, with `style_job` returning the result.** The portrait `job` call stays as
  it was. Cost if wrong: none. (Claude)
- **D-14: Leaving the Portrait style page with any unsaved edit asks first,** not only an AI draft. The router
  (`appcode/pantheon.py`) asks any screen with an `unsaved()` method; closing the tab asks too. Cost if wrong:
  one more question for a GM who meant to drop a hand edit. (Claude)
- **D-15: Try it shows in every edit of a project style, not only an AI draft.** It's the same unsaved-draft
  drawing. Cost if wrong: none. (Claude)
- **D-16: The browser check runs the scratch app on the in-memory cast store**, since `scripts/web-dev.sh`
  needs a Postgres. The script stays outside the repo. Cost if wrong: a fault only Postgres shows is missed;
  the store's own tests cover it. (Claude)
