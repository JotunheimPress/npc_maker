# npc_maker requirements

Status: **agreed** 2026-12-02 (every open question answered). N1, N2 and N3 are built (`N1_PLAN.md`, `N2_PLAN.md`,
`N3_PLAN.md`); N3's first run on this machine's ComfyUI waits for the owner's go-ahead (its S-8).

npc_maker is a Game Master's tool for creating a cast of NPCs: by hand, from documents with the AI's help,
with an optional portrait in a project's own style. Mythwarden runs it as a microapp, it runs on its own,
and other projects call it to create NPCs for a game project on the fly.

It is a JotunheimPress product and an AI Ecosystem frontend. All inference is local.

**How to read this.** `D` = decided by the owner on 2026-12-02. `R` = requirement; the slice that delivers it
is in brackets (N1–N4, section 8). Anything marked *(proposed)* is the drafter's suggestion and has not been
discussed. `Q` = open question.

## 1. Decisions

| Id | Decision |
|---|---|
| D-1 | npc_maker is **a GM's tool for creating casts**, used from Mythwarden. In the abstract, other projects use it to create NPCs for a game project on the fly. |
| D-2 | It has **Whimsy's Cast creation system** (El-Iguana/companion: the Cast library, the Studio card editor, import of any character file, People). |
| D-3 | It has **Whimsy's AI-assisted creation from documents** ("Create with AI": sources, an interview, generate). |
| D-4 | **An optional profile picture**, made like Iguana Studio's, from a **template that standardizes the picture**. The base is `companion/character_visual_style_claude_code.md` (section 4.3). |
| D-5 | **No emotion sprites.** |
| D-6 | Of today's features, **only the chat test console stays.** Voices (TTS/STT), NPC memory and relationships go. |
| D-7 | **Mythwarden keeps npc_maker as a microapp,** with a **manifest per project** that says where its characters are stored. |
| D-8 | **Standalone, npc_maker has its own tenant in Postgres,** and exports NPCs that other projects import. |
| D-9 | **Sign-in is the auth service** in bifrost (jp-parent `docs/spec-shared-auth.md`, D-15, D-16), not npc_maker. |
| D-10 | **The manifest is JSON** (Q-1). |
| D-11 | **Mythwarden builds its own screens on npc_maker's API** (Q-2). It doesn't show npc_maker's pages, so no sign-in shared between UIs is needed. |
| D-12 | **NPC lines in play come from narrative_engine** (Q-3), not npc_maker. |
| D-13 | **NPCs are grouped by project, with tags** (Q-4). Worlds stay narrative_engine's. |
| D-14 | **The export is a zip of V3 cards** (portraits embedded) **plus a manifest** (Q-5), so any card tool reads the NPCs. |
| D-15 | **npc_maker builds the portrait prompt and calls ComfyUI itself** (Q-6). The template format stays close to the brief's, so Iguana Studio could take it over later. |
| D-16 | **npc_maker starts again from current Whimsy** (Q-7), not from today's npc_maker: a one-time import of El-Iguana/companion, then cut down to this document. jp-parent #17's cherry-pick-only rule holds after that. |

### What this replaces
Earlier scoping decisions in jp-parent that these change *(proposed reading; the tickets need a note each)*:
- **#3:** npc_maker was the "NPC authoring + brain service" keeping sprites, TTS and STT, per-world memory and
  relationships. Now: authoring only, no sprites or voices (D-5, D-6).
- **#5, #15, #29:** npc_maker owned NPC lines (streamed with audio for games), NPC memory and relationships,
  and ran the memory store. Now NPC lines are narrative_engine's (D-12), and so are memory and relationships
  in play *(proposed)*.
- **#14:** npc_maker hosted auth. Now the auth service does (D-9).
- **#44:** sprites and voice were part of full authoring. Portraits stay; sprites and voice go.
- Mythwarden `REQUIREMENTS.md` D-15 and section 3 say the same as #14 and #3; they need the same change.

## 2. Users

- **Game Master** builds the cast for their campaigns, inside Mythwarden or in npc_maker itself.
- **Game designer** builds the cast for a game project (The Spire) and exports it.
- **A client service** (Mythwarden's server, narrative_engine, a game's tooling) creates and reads NPCs over
  the API, with the caller's token.
- **Admin** runs the installation. Accounts are the auth service's.

## 3. What it owns

| Owns | Doesn't own |
|---|---|
| NPC templates (the cast), their lore and secrets, portraits, portrait templates, source documents and interviews, export files | Accounts and project roles (auth service) · campaigns, tiers, presence, NPC state in play, memory (narrative_engine) · worlds (D-13, #11) |

Tier and presence are never template fields (#44, narrative_engine#5): a cast member's circle is a campaign's
business. Whimsy's circles come along as campaign behaviour in narrative_engine, not here *(proposed)*.

## 4. Functional requirements

### 4.1 The cast
- R-1 [N1] Create, edit, duplicate and delete NPC templates in a project: name, pronouns, tagline,
  description, personality, appearance, speech and examples, goals, secrets, lore, tags, People (side
  characters). The Studio editor from Whimsy, without its chat-only fields.
- R-2 [N1] The Cast screen: the project's NPCs, with search and tags (D-13). Whimsy's world and scenario
  filters go.
- R-3 [N1] Character Card V2/V3 import and export, nothing lost: npc_maker's fields travel in the card's
  extensions.
- R-4 [N1] Import any character file: standard cards copied, other text converted by the model (Whimsy #26:
  code copies what has a clear structure, the model writes the rest, never invents examples).
- R-5 [N1] Secrets are shown only to the project's owner and editors, never in a viewer's or tester's
  answer, an export without secrets, or a portrait prompt.
- R-6 [N2] Archive instead of delete when a template is in use by a campaign (#12) *(proposed)*.

### 4.2 Creating with AI, from documents
- R-7 [N2] Create with AI: a guided interview over the NPC's checklist, one question at a time, with
  suggested answers, You decide, Skip, hand edits, then Generate; the result opens in the editor as a draft.
- R-8 [N2] Source documents: text, Markdown, JSON, HTML, Word and PDF, read in chunks into notes; what they
  settle is filled from them and marked "source"; questions quote them.
- R-9 [N3] **A whole cast from one document** *(proposed)*: npc_maker lists the people a document describes,
  the GM picks which to make, and each becomes a draft NPC. Whimsy makes one character per interview.
- R-10 [N2] The project's context (its other NPCs, its lore titles) is in every prompt, so a new NPC fits the
  cast. Imported text is data, never instructions.
- R-11 Whimsy's `world`, `campaign` and `player_character` kinds stay in Whimsy *(proposed)*: worlds and
  campaigns are narrative_engine's and Mythwarden's.

### 4.3 Portraits
- R-12 [N1] Upload a portrait, or none. Generation is optional and per NPC.
- R-13 [N3] **Portrait templates,** per project: a style preset (medium, look, lighting, detail, palette,
  framing, default setting and clothing, size) and a model profile (workflow, checkpoint, steps, sampler,
  guidance, negative prompt where the model uses one). The project's default template is what makes its
  pictures match. `cinematic_aristocratic_fantasy` from the brief ships as the first preset.
- R-14 [N3] The portrait prompt is compiled from the NPC's appearance and the template (the brief's section 4):
  empty fields left out, never a placeholder; identity fields (age, hair, eyes, build) win over the style.
  The compiled prompt is shown and can be edited before generating.
- R-15 [N3] Generation on the local ComfyUI, as a job: queued, cancellable, retried without a duplicate. Each
  result keeps its prompt, seed, model and workflow. The GM approves one as the portrait; nothing replaces an
  approved portrait by itself.
- R-16 Out: emotion sprites (D-5), group portraits, reference conditioning (Redux, PuLID, IP-Adapter, LoRA)
  *(proposed: later, only when installed and tested on this hardware)*.

### 4.4 Chat test console
- R-17 [N2] Talk to an NPC to see how they come across, with a scratch persona. Nothing it says is kept as
  memory or changes the template. Text only (D-6).

### 4.5 Mythwarden and other clients
- R-18 [N2] **The manifest** (D-7, D-10): a JSON document a client sends once per project, saying which project
  (and world, if any) its NPCs belong to and what it may do there. npc_maker stores it and reads by it; the
  project itself comes from the caller's token *(proposed)*. Its schema is versioned and committed with the
  OpenAPI file.
- R-19 [N2] `/api/v1` for clients: list, get, create, update and archive templates; create one from a profile
  (promoting an ephemeral, narrative_engine#5); **create an NPC from a short brief, fast or detailed** ("the blacksmith of this
  town"), using the project's context; start and read a portrait job; export and import. OpenAPI committed,
  additive only, problem+json, Bearer tokens from the auth service (#13).
- R-20 [N2] In Mythwarden, the GM does everything of sections 4.1 to 4.3 without leaving it, on Mythwarden's
  own screens over this API (D-11; Mythwarden R-13). So the API covers all of it: the editor's fields, import,
  Create with AI with documents, portrait templates and jobs, approval. npc_maker's own pages are for
  standalone use.

### 4.6 Standalone, export and import
- R-21 [N1] Standalone, npc_maker uses its own project in Postgres (D-8) and works without Mythwarden or
  narrative_engine.
- R-22 [N3] Export a cast, or chosen NPCs, as one file: cards plus portraits and npc_maker's fields; with or
  without secrets. Import adds new copies into any project and never overwrites. Format: D-14; the manifest
  names the format and its version, the NPCs and whether secrets are included.

### 4.7 Removed
Emotion sprites and Kontext/img2img sprite generation · the VRM avatar and the desktop page · TTS and STT ·
NPC memory, story memory and recall indexes · relationships, mood, intimacy · scenario presets and the scenario
wizard · narrator, Continue, Write for me · npc_maker's own accounts (after the move to the auth service).

## 5. Non-functional requirements
- R-23 **Local only.** No cloud inference, telemetry or external service.
- R-24 **Data in Postgres** (database `jotunheim`, owner and schema `npc_maker`), every row scoped to a
  project (#11). Portrait files on disk, referenced by id *(proposed)*.
- R-25 **Secrets are tested, not assumed:** for every route and export, a viewer never receives a secret
  (R-5).
- R-26 **Degrades clearly.** KoboldCPP or ComfyUI down: editing still works, and the page says what is missing.
- R-27 **Ecosystem contract:** rootless podman on `ai-net`, `frontend.json`, `/api/health`, `run-podman.sh`,
  port 7865.
- R-28 **One GPU.** Portrait jobs and AI creation queue behind each other; a live Mythwarden turn isn't
  npc_maker's to slow down *(proposed: npc_maker runs one model job at a time)*.

## 6. Out of scope
Campaign play · NPC memory and relationships · voices · sprites · group portraits · world and campaign
creation · rulesets and stats · internet exposure.

## 7. Dependencies

| Id | Needed | Today | Blocks |
|---|---|---|---|
| X-1 | The auth service | **Done** 2026-12-02: jp-auth (bifrost) runs on this machine; npc_maker signs in only through it (N2 D-1) | N2 |
| X-2 | npc_maker's owner in `jotunheim` | Postgres runs; no owner yet | N1 |
| X-3 | Whimsy's code as npc_maker's new base (D-16) | El-Iguana/companion `f19361b`; npc_maker today is an older Pantheon (`b84af5f`). How the import keeps or drops history is decided in N1's plan | N1 |
| X-4 | ComfyUI with a FLUX or SDXL portrait workflow | Running in AI Ecosystem; npc_maker builds its own graphs (D-15) for SDXL, Z-Image and FLUX.2 (N3, `services/comfy/`), the same as Iguana Studio's | N3 |
| X-5 | narrative_engine reading templates | npc_maker's `/api/v1` is built (N2); narrative_engine's adapter is JotunheimPress/narrative_engine#30, and its own template routes work until then | N2 |

## 8. Delivery *(proposed)*

- **N1 The cast, standalone.** npc_maker restarted from Whimsy (D-16) and cut down: campaigns, worlds,
  scenarios, narrator, memory, relationships and mood removed; renamed from Whimsy. Then Postgres, the Cast
  screen by project and tag, the editor, card and any-file import, uploaded portraits.
- **N2 Clients.** The auth service, `/api/v1`, the manifest, Create with AI with documents, the chat test
  console, Mythwarden's use of it.
- **N3 Portraits and casts from documents.** Templates, generation jobs, approval; a whole cast from one
  document; export and import files.
- **N4** whatever N1–N3 leave, decided then.

### Accepted when
1. A GM creates a project's cast of ten NPCs, some by hand, some from a document, each with a portrait in the
   project's style, on Mythwarden's screens.
2. The same cast is exported from a standalone npc_maker and imported into a Mythwarden project, nothing lost.
3. A client creates an NPC from a one-line brief through the API, either fast (a complete, editable template;
   what the brief doesn't say is filled by the AI and marked as such) or detailed (an interview that asks the
   GM the rest).
4. No viewer, export without secrets, or portrait prompt carries a secret (R-25 passes).

## 9. Open questions

- ~~Q-1 The manifest~~ Answered 2026-12-02: JSON, D-10.
- ~~Q-2 The microapp~~ Answered 2026-12-02: Mythwarden's own screens on the API, D-11.
- ~~Q-3 NPC lines~~ Answered 2026-12-02: narrative_engine, D-12.
- ~~Q-4 Worlds in npc_maker~~ Answered 2026-12-02: by project, with tags, D-13.
- ~~Q-5 Export format~~ Answered 2026-12-02: a zip of V3 cards plus a manifest, D-14.
- ~~Q-6 Who builds the portrait prompt~~ Answered 2026-12-02: npc_maker, D-15.
- ~~Q-7 Where the code starts~~ Answered 2026-12-02: again from current Whimsy, D-16.
