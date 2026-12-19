# npc_maker

A Game Master's tool for creating a cast of NPCs: by hand, from documents with the AI's help, with an
optional portrait in a project's own style. Mythwarden runs it as a microapp, it runs on its own, and other
projects call it to create NPCs for a game project. All inference is local.

What it is to become: `REQUIREMENTS.md`. What is being built now: `N1_PLAN.md`.

The code came from Whimsy (El-Iguana/companion, at `f19361b`, 2026-12-02) and is being cut down to the
cast. Fixes that apply to both come over by cherry-pick (jp-parent #17).

## Running

The cast is kept in PostgreSQL, in the `npc_maker` schema of AI Ecosystem's `jotunheim` database. Once:

```bash
stack install postgres                     # if AI Ecosystem's database isn't installed yet
stack db add npc_maker --in jotunheim      # writes postgres/clients/npc_maker.env
```

Then:

```bash
./run-podman.sh              # build (first run) + start: http://127.0.0.1:7865/
./run-podman.sh --rebuild    # after any code change (the code is baked into the image)
```

`run-podman.sh` mounts that file read-only, and npc_maker migrates its schema at start. Without the file
it won't start, and says which command writes it. If the database is down, the page says the cast can't
be reached until it is back; nothing is lost.

Sign-in is jp-auth's, the JotunheimPress sign-in service (JotunheimPress/bifrost), which must run on the
same network as `jp-auth` (`JP_AUTH_URL` to point elsewhere). Its first admin is made in its container:
`podman exec -it jp-auth python -m bifrost.auth.server create-admin NAME`. An admin then invites people
from npc_maker's Settings, and they make their own account with the code on the sign-in page.

## The API

Other tools reach a project's cast at `/api/v1/projects/{project_id}/npcs…` with a jp-auth access token
for that project (`Authorization: Bearer …`). The caller's role in the project decides what it may do:
owners and editors read everything and write; testers and viewers read, without the NPCs' secrets. There
is no hard delete on the API: an NPC is archived, and restored. Errors are problem+json. The whole contract
is `openapi/v1.json`; `GET /api/v1/health` needs no token.

A project's owner can narrow what one client may do there with a manifest
(`PUT /api/v1/projects/{project_id}/manifests/{client}`, `openapi/manifest.v1.schema.json`): a request that
names its client in the header `Jotunheim-Client` gets at most what that manifest allows, and the tags it
lists go on every NPC the client makes. A manifest never gives more than the caller's role.

Reading a document never makes details up. An NPC from a brief (`POST …/npcs/from-brief`) and a person from a
cast document (`…/cast-from-document`) are read into an interview: what the text says is filled in, marked as
from the document. Then, by `mode`:
- **fast** (the API's default) lets the AI fill the rest, optional fields too, marked as the AI's; the look
  fields (hair, eyes, build, face, clothing, setting) stay empty unless the text gives them, since they are
  never invented. A brief's NPC joins the project at once (the job's `npc`); a cast person's interview ends
  generated, to review and import. If the AI can't finish, the job fails and the interview waits, asking, with
  what was read.
- **detailed** leaves the interview waiting in Create with AI for the GM to answer the rest
  (`…/interviews/{id}`; a brief job's `interview_id` names it). Only the required fields are asked, unless the
  GM chooses Go deeper. The model writes a field only when the GM asks ("You decide", or
  `POST …/interviews/{id}/generate`), and nothing joins the project until it is imported
  (`POST …/interviews/{id}/import`).

A brief's tags, and the calling client's manifest tags, are kept with the interview, named in its first
message, and put on the NPC. npc_maker's own cast panel asks which mode each time.

Portraits and casts (N3) are on the API too: a project's portrait templates
(`…/portrait-templates`, `openapi/portrait_template.v1.schema.json`), the compiled prompt
(`…/npcs/{npc_id}/portrait-prompt`), generation as a job on ComfyUI (`…/npcs/{npc_id}/portrait-jobs`, then
`…/jobs/{job_id}`, which can be cancelled), the candidates to approve or discard
(`…/portrait-candidates/{candidate_id}`), a cast from one document (`…/cast-from-document/people`, then
`…/cast-from-document`), and a cast file: `GET …/export` (an `npc_maker_cast` zip, without secrets unless
asked) and `POST …/imports`, `PUT …/imports/{import_id}?offset=` in parts of up to 8 MiB, `POST …/finish`.
Owners and editors generate, approve, import and export with secrets; testers and viewers read templates
and export without secrets.

What the Portrait style page and the Studio's portrait panel do is on the API as well, so another app can offer
the same (`PORTRAIT_API_PLAN.md`): the style editor's pickers (`GET /api/v1/portrait-profiles`), the prompt of an
unsaved edit (`card` and `look` in `…/portrait-prompt`), Make a style with AI (`POST …/style-jobs`, its draft in
the job's `result`), Try it (`POST …/npcs/{npc_id}/portrait-sample`) and import of an exported style file
(`POST …/portrait-templates/import`). Portrait and style jobs queue as the page's do; a job says how many are
`ahead` of it.

Portrait presets are app-wide (`/api/v1/portrait-presets`, any signed-in token reads them; only a jp-auth
admin creates, edits or deletes, also from Settings → Portrait presets). Two ship: Cinematic Aristocratic
Fantasy on FLUX.2 Klein, and the same style on SDXL for a machine with room only for an SDXL checkpoint.
A project's default is its own template if it chose one, else the preset it chose, else the FLUX.2 preset.
A template may name a `fallback` preset: the FLUX.2 preset falls back to SDXL, so when FLUX.2 isn't
installed in ComfyUI the job draws with SDXL and says so in its `note`.

## License

MIT, see [LICENSE](LICENSE). The fonts in `services/fonts/` keep their own licences, in the files beside them.
