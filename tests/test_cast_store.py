"""The cast store's contract (N1_PLAN.md S-4; N2_PLAN.md S-4: projects are records of jp-auth's), run on the in-memory store and, with NPC_PG_LIVE=1,
on PostgreSQL in a scratch podman container (tests/pgtest.py).

    .venv/bin/python -m pytest -q tests/test_cast_store.py
    NPC_PG_LIVE=1 .venv/bin/python -m pytest -q tests/test_cast_store.py
"""
from __future__ import annotations

import pytest

from services import cast_store, db_settings
from services.cast_store import Archived, MemoryStore, NotFound, Stale, Unavailable
from tests import pgtest

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def _card(name="Mara Vell", **extra):
    return {"name": name, "description": "Keeps the lamps.", "tags": ["harbour", "mystery"],
            "extensions": {"whimsy": {"goals": ["Keep the lights burning"]}, "pantheon": {"people": []}},
            **extra}


@pytest.fixture(params=["memory", pytest.param("pg", marks=pgtest.live)])
def store(request):
    if request.param == "memory":
        yield MemoryStore()
        return
    s = pgtest.Scratch()
    yield s.store
    s.close()


@pytest.fixture
def project(store):
    return store.ensure_project("jp-project-1")


# --- projects ---------------------------------------------------------------------
def test_a_project_record_is_made_on_first_write_and_kept(store):
    assert store.project("jp-a") is None
    a = store.ensure_project("jp-a")
    assert a.id == "jp-a" and a.created_at and not a.deleted_at
    assert store.ensure_project("jp-a").created_at == a.created_at       # once
    assert store.project("jp-a").id == "jp-a"
    with pytest.raises(NotFound):
        store.create("jp-never-written", _card())                       # NPCs only in a recorded project


def test_deleting_a_project_deletes_its_npcs_and_leaves_a_tombstone(store, project):
    other = store.ensure_project("jp-other")
    store.create(project.id, _card("A"))
    store.create(project.id, _card("B"))
    store.archive(project.id, store.create(project.id, _card("C")).id)
    keep = store.create(other.id, _card("D"))
    assert store.npc_count(project.id) == 2 and store.npc_counts([project.id, other.id, "jp-x"]) == \
        {project.id: 2, other.id: 1, "jp-x": 0}
    assert store.delete_project_data(project.id) == 3
    assert store.npcs(project.id) == [] and store.npc(other.id, keep.id).name == "D"
    assert store.project(project.id).deleted_at
    for call in (lambda: store.ensure_project(project.id), lambda: store.create(project.id, _card())):
        with pytest.raises(NotFound):
            call()
    assert store.delete_project_data("jp-never-seen") == 0 and store.project("jp-never-seen").deleted_at


def test_portrait_templates_keep_a_revision_and_one_default(store, project):
    from services import portrait_templates as pt
    doc = pt.built_in()
    a = store.put_template(project.id, "t-a", {**doc, "name": "Harbour"}, None)
    assert a.revision == 1 and not a.is_default and a.doc["name"] == "Harbour"
    with pytest.raises(Stale):
        store.put_template(project.id, "t-a", doc, None)                        # made twice
    with pytest.raises(Stale) as e:
        store.put_template(project.id, "t-a", doc, 7)
    assert e.value.current == 1
    assert store.put_template(project.id, "t-a", {**doc, "name": "Harbour noir"}, 1).revision == 2
    store.put_template(project.id, "t-b", {**doc, "name": "Abbey"}, None)
    assert [t.doc["name"] for t in store.templates(project.id)] == ["Abbey", "Harbour noir"]
    store.set_default_template(project.id, "t-a")
    store.set_default_template(project.id, "t-b")
    assert [t.id for t in store.templates(project.id) if t.is_default] == ["t-b"]
    assert store.put_template(project.id, "t-b", doc, 1).is_default                # an edit keeps it
    store.set_default_template(project.id, None)
    assert not any(t.is_default for t in store.templates(project.id))
    with pytest.raises(NotFound):
        store.set_default_template(project.id, "nope")
    store.delete_template(project.id, "t-a")
    with pytest.raises(NotFound):
        store.template(project.id, "t-a")
    with pytest.raises(NotFound):
        store.put_template("jp-never-written", "t", doc, None)
    store.delete_project_data(project.id)
    assert store.templates(project.id) == []


def _cand(i=0, **kw):
    return {"image": PNG + bytes([i]), "image_type": "image/png", "prompt": f"portrait {i}", "negative": "",
            "seed": 4_000_000_000 + i, "batch_index": i, "checkpoint": "juggernautXL_ragnarokBy.safetensors",
            "family": "sdxl", "template_id": "builtin.x", "template_revision": 1, "created_by": "gm", **kw}


def test_portrait_candidates_wait_for_approval_and_go_with_their_npc(store, project):
    from datetime import datetime, timedelta, timezone
    n = store.create(project.id, _card())
    made = store.add_candidates(project.id, n.id, [_cand(0), _cand(1)])
    assert [c.batch_index for c in made] == [0, 1] and made[0].seed == 4_000_000_000 and not made[0].approved_at
    assert {c.id for c in store.candidates(project.id, n.id)} == {c.id for c in made}
    assert store.candidate_image(project.id, made[1].id) == (PNG + b"\x01", "image/png")
    assert store.portrait(project.id, n.id) is None                              # nothing until approved
    after = store.approve_candidate(project.id, made[1].id)
    assert after.has_portrait and after.revision == n.revision
    assert store.portrait(project.id, n.id) == (PNG + b"\x01", "image/png")
    assert store.candidate(project.id, made[1].id).approved_at
    store.add_candidates(project.id, n.id, [_cand(2)])                           # a second job
    assert store.portrait(project.id, n.id) == (PNG + b"\x01", "image/png")      # doesn't replace it
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    assert store.prune_candidates(future) == 2                                   # the approved one stays
    assert [c.id for c in store.candidates(project.id, n.id)] == [made[1].id]
    store.delete_candidate(project.id, made[1].id)
    with pytest.raises(NotFound):
        store.delete_candidate(project.id, made[1].id)
    with pytest.raises(NotFound):
        store.add_candidates(project.id, "no-npc", [_cand()])
    with pytest.raises(ValueError):
        store.add_candidates(project.id, n.id, [_cand(image_type="image/gif")])
    store.add_candidates(project.id, n.id, [_cand(3)])
    store.archive(project.id, n.id)
    with pytest.raises(Archived):
        store.approve_candidate(project.id, store.candidates(project.id, n.id)[0].id)
    store.restore(project.id, n.id)
    store.delete(project.id, n.id)                                               # they go with the NPC
    with pytest.raises(NotFound):
        store.candidates(project.id, n.id)
    m = store.create(project.id, _card("Other"))
    store.add_candidates(project.id, m.id, [_cand()])
    store.delete_project_data(project.id)
    assert store.prune_candidates(future) == 0


def test_a_manifest_per_project_and_client_goes_with_the_project(store, project):
    doc = {"schema": "npc_maker.manifest", "version": 1, "world_id": None, "tags": ["a"], "allow": ["read"]}
    assert store.manifest(project.id, "mythwarden") is None
    store.set_manifest(project.id, "mythwarden", doc)
    store.set_manifest(project.id, "mythwarden", {**doc, "tags": ["b"]})        # replaced, not added
    assert store.manifest(project.id, "mythwarden")["tags"] == ["b"] and store.manifest(project.id, "x") is None
    with pytest.raises(NotFound):
        store.set_manifest("jp-never-written", "mythwarden", doc)
    store.delete_project_data(project.id)
    assert store.manifest(project.id, "mythwarden") is None
    with pytest.raises(NotFound):
        store.set_manifest(project.id, "mythwarden", doc)                     # a tombstone takes none


def test_interviews_and_their_sources_are_kept_by_project(store, project):
    other = store.ensure_project("jp-other")
    store.interview_put(project.id, "iv1", "acct-a", {"id": "iv1", "title": "one"})
    store.interview_put(project.id, "iv2", "acct-b", {"id": "iv2", "title": "two"})
    store.interview_put(project.id, "iv1", "acct-b", {"id": "iv1", "title": "one again"})   # updated, most recent
    assert [d["title"] for d in store.interviews(project.id)] == ["one again", "two"]
    assert store.interviews(other.id) == [] and store.interview(other.id, "iv1") is None
    store.interview_source_put(project.id, "iv1", "s1", "notes.txt", "The text\x00 itself")
    assert store.interview_source_text(project.id, "iv1", "s1") == "The text itself"
    assert store.interview_source_text(project.id, "iv1", "nope") == ""
    with pytest.raises(NotFound):
        store.interview_source_put(project.id, "no-such", "s1", "x", "y")
    with pytest.raises(NotFound):
        store.interview_put("jp-never-written", "iv", "a", {})
    assert store.interview_delete(project.id, "iv1") and not store.interview_delete(project.id, "iv1")
    assert store.interview_source_text(project.id, "iv1", "s1") == ""                     # its sources went too
    store.delete_project_data(project.id)
    assert store.interviews(project.id) == []


def test_an_archived_npc_is_left_out_read_only_and_restorable(store, project):
    n = store.create(project.id, _card("Old Tom"))
    store.create(project.id, _card("Mara"))
    a = store.archive(project.id, n.id)
    assert a.archived_at and store.archive(project.id, n.id).archived_at == a.archived_at
    assert [x.name for x in store.npcs(project.id)] == ["Mara"]
    assert [x.name for x in store.npcs(project.id, archived=True)] == ["Old Tom"]
    assert store.npc(project.id, n.id).archived_at and store.npc_count(project.id) == 1
    for call in (lambda: store.update(project.id, n.id, _card("Changed"), a.revision),
                 lambda: store.set_portrait(project.id, n.id, PNG, "image/png")):
        with pytest.raises(Archived):
            call()
    copy = store.duplicate(project.id, n.id)
    assert not copy.archived_at                                         # a copy starts active
    r = store.restore(project.id, n.id)
    assert not r.archived_at and store.update(project.id, n.id, _card("Changed"), r.revision).name == "Changed"
    for call in (lambda: store.archive(project.id, "nope"), lambda: store.restore(project.id, "nope")):
        with pytest.raises(NotFound):
            call()


# --- NPCs -------------------------------------------------------------------------
def test_create_read_list(store, project):
    n = store.create(project.id, _card(image="aGVsbG8=", id="ignored"))
    assert n.id != "ignored" and n.revision == 1 and not n.has_portrait
    assert n.doc["id"] == n.id and "image" not in n.doc
    got = store.npc(project.id, n.id)
    assert got.doc == n.doc and got.tags == ["harbour", "mystery"] and got.name == "Mara Vell"
    assert [x.id for x in store.npcs(project.id)] == [n.id]
    with pytest.raises(NotFound):
        store.create("no-such-project", _card())
    with pytest.raises(ValueError):
        store.create(project.id, _card(name=" "))


def test_a_projects_npcs_are_invisible_from_another_project(store, project):
    other = store.ensure_project("jp-other")
    n = store.create(project.id, _card())
    assert store.npcs(other.id) == []
    for call in (lambda: store.npc(other.id, n.id), lambda: store.update(other.id, n.id, _card(), 1),
                 lambda: store.duplicate(other.id, n.id), lambda: store.delete(other.id, n.id),
                 lambda: store.portrait(other.id, n.id), lambda: store.set_portrait(other.id, n.id, None)):
        with pytest.raises(NotFound):
            call()
    assert store.npc(project.id, n.id).revision == 1


def test_a_card_comes_back_unchanged_unknown_keys_order_and_nul(store, project):
    card = {"name": "Odd\u0000One", "zeta": 1, "alpha": {"b": [1, "\u0000", None], "a": True},
            "description": "line\u0000break", "tags": ["x"], "extensions": {"other_app": {"k": "ü✓"}},
            "data": {"nested": {"deep": [{"z": 0, "a": 1}]}}}
    n = store.create(project.id, card)
    got = store.npc(project.id, n.id).doc
    assert list(got) == ["name", "zeta", "alpha", "description", "tags", "extensions", "data", "id"]
    assert list(got["alpha"]) == ["b", "a"] and list(got["data"]["nested"]["deep"][0]) == ["z", "a"]
    expect = dict(card, name="OddOne", id=n.id)
    assert got == expect


def test_a_stale_revision_is_refused_and_changes_nothing(store, project):
    n = store.create(project.id, _card())
    first = store.update(project.id, n.id, _card(description="Rewritten."), 1)
    assert first.revision == 2
    with pytest.raises(Stale) as e:
        store.update(project.id, n.id, _card(description="Lost update."), 1)
    assert e.value.current == 2
    assert store.npc(project.id, n.id).doc["description"] == "Rewritten."
    with pytest.raises(NotFound):
        store.update(project.id, "nope", _card(), 1)


def test_search_and_tags(store, project):
    store.create(project.id, _card("Mara Vell", tags=["harbour", "mystery"]))
    store.create(project.id, _card("Old Tom", tags=["harbour", "ferry"]))
    store.create(project.id, _card("Captain Rusk", tags=["navy"]))
    names = lambda **kw: [n.name for n in store.npcs(project.id, **kw)]   # noqa: E731
    assert names() == ["Captain Rusk", "Mara Vell", "Old Tom"]
    assert names(search="tom") == ["Old Tom"]
    assert names(search="harbour") == ["Mara Vell", "Old Tom"]               # a tag matches too
    assert names(search="VELL mara") == ["Mara Vell"]
    assert names(tags=["harbour"]) == ["Mara Vell", "Old Tom"]
    assert names(tags=["harbour", "ferry"]) == ["Old Tom"]
    assert names(search="rusk", tags=["harbour"]) == []


def test_duplicate_copies_the_card_and_portrait(store, project):
    n = store.create(project.id, _card())
    store.set_portrait(project.id, n.id, PNG, "image/png")
    d = store.duplicate(project.id, n.id)
    assert d.id != n.id and d.name == "Mara Vell (copy)" and d.revision == 1 and d.has_portrait
    assert {k: v for k, v in d.doc.items() if k not in ("id", "name")} == \
        {k: v for k, v in n.doc.items() if k not in ("id", "name")}
    assert store.portrait(project.id, d.id) == (PNG, "image/png")
    assert store.duplicate(project.id, n.id, name="Mara Two").name == "Mara Two"


def test_delete(store, project):
    n = store.create(project.id, _card())
    store.delete(project.id, n.id)
    with pytest.raises(NotFound):
        store.npc(project.id, n.id)
    with pytest.raises(NotFound):
        store.delete(project.id, n.id)


def test_portraits_are_kept_beside_the_card(store, project):
    n = store.create(project.id, _card())
    assert store.portrait(project.id, n.id) is None
    after = store.set_portrait(project.id, n.id, PNG, "image/png")
    assert after.has_portrait and after.revision == 1                     # a portrait isn't an edit
    assert store.portrait(project.id, n.id) == (PNG, "image/png")
    assert store.npcs(project.id)[0].has_portrait
    with pytest.raises(ValueError):
        store.set_portrait(project.id, n.id, PNG, "image/gif")
    store.set_portrait(project.id, n.id, None)
    assert store.portrait(project.id, n.id) is None and not store.npc(project.id, n.id).has_portrait


def test_a_card_and_its_portrait_are_one_write(store, project):
    n = store.create(project.id, _card(), (PNG, "image/png"))
    assert n.has_portrait and n.revision == 1 and store.portrait(project.id, n.id) == (PNG, "image/png")
    with pytest.raises(ValueError):                                     # a bad picture: no NPC either
        store.create(project.id, _card("Nobody"), (PNG, "image/gif"))
    assert [x.name for x in store.npcs(project.id)] == ["Mara Vell"]
    kept = store.update(project.id, n.id, _card(description="Kept"), 1)                 # KEEP by default
    assert kept.has_portrait and kept.revision == 2
    with pytest.raises(ValueError):                                     # nor a card change
        store.update(project.id, n.id, _card(description="Lost"), 2, (PNG, "image/gif"))
    assert store.npc(project.id, n.id).doc["description"] == "Kept"
    gone = store.update(project.id, n.id, _card(description="Bare"), 2, None)
    assert not gone.has_portrait and gone.revision == 3 and store.portrait(project.id, n.id) is None
    back = store.update(project.id, n.id, _card(), 3, (PNG, "image/webp"))
    assert store.portrait(project.id, n.id) == (PNG, "image/webp") and back.revision == 4
    with pytest.raises(Stale):                                          # a stale save keeps the picture
        store.update(project.id, n.id, _card(), 1, None)
    assert store.npc(project.id, n.id).has_portrait


# --- only on PostgreSQL ------------------------------------------------------------
@pgtest.live
def test_migrating_twice_is_harmless_and_the_schema_is_the_plans():
    import sqlalchemy as sa

    from services import cast_pg

    s = pgtest.Scratch()
    try:
        cast_pg.migrate(s.engine)
        with s.engine.begin() as c:
            def cols(t):
                return dict(c.execute(sa.text(
                    "select column_name, data_type from information_schema.columns "
                    "where table_schema = :s and table_name = :t"), {"s": s.schema, "t": t}).all())
            npcs, projects, sessions = cols("npcs"), cols("projects"), cols("web_sessions")
            manifests = cols("manifests")
            interviews, sources = cols("interviews"), cols("interview_sources")
        assert npcs["doc"] == "json" and npcs["portrait"] == "bytea" and npcs["tags"] == "ARRAY"
        assert npcs["archived_at"].startswith("timestamp")
        assert set(projects) == {"id", "created_at", "updated_at", "deleted_at", "default_preset"}   # name, owner: jp-auth's
        assert {"id_hash", "refresh_token", "account_id"} <= set(sessions)
        assert manifests == {"project_id": "text", "client": "text", "doc": "json",
                             "updated_at": "timestamp with time zone"}
        assert set(interviews) == {"project_id", "id", "started_by", "doc", "updated_at"} and interviews["doc"] == "json"
        assert set(sources) == {"project_id", "interview_id", "id", "name", "text"}
    finally:
        s.close()


@pgtest.live
def test_the_database_stopped_then_back():
    s = pgtest.Scratch()
    try:
        p = s.store.ensure_project("jp-harbour")
        n = s.store.create(p.id, _card())
        pgtest.stop()
        try:
            with pytest.raises(Unavailable):
                s.store.npcs(p.id)
            with pytest.raises(Unavailable):
                s.store.update(p.id, n.id, _card(description="while down"), 1)
        finally:
            pgtest.start()
        assert s.store.npc(p.id, n.id).doc["description"] == "Keeps the lamps."   # nothing half-written
        assert s.store.update(p.id, n.id, _card(description="back"), 1).revision == 2
    finally:
        s.close()


@pgtest.live
def test_a_schema_that_isnt_there_is_refused_not_put_in_public():
    import sqlalchemy as sa

    from services import cast_pg

    s = pgtest.Scratch(migrated=False)
    try:
        engine = cast_pg.open_engine(pgtest.url(), "no_such_schema")
        with pytest.raises(cast_pg.SchemaMissing, match="no schema 'no_such_schema'"):
            cast_pg.migrate(engine, "no_such_schema")
        with engine.begin() as c:
            assert c.execute(sa.text("select count(*) from information_schema.tables "
                                     "where table_schema = 'public' and table_name = 'npcs'")).scalar() == 0
        engine.dispose()
    finally:
        s.close()


@pgtest.live
def test_connect_reads_the_settings_file_and_migrates(tmp_path):
    from services import cast_pg

    s = pgtest.Scratch(migrated=False)
    try:
        f = tmp_path / "npc_maker.env"
        f.write_text(f"# written by stack db\nDATABASE_URL='{pgtest.url()}'\nPGSCHEMA={s.schema}\n")
        store = cast_pg.connect(f)
        assert store.project("jp-a") is None
        store.engine.dispose()
    finally:
        s.close()


# --- the settings file ---------------------------------------------------------------
def test_settings_file(tmp_path, monkeypatch):
    f = tmp_path / "s.env"
    f.write_text('export DATABASE_URL="postgresql://npc:pw@db:5432/jotunheim"\nPGSCHEMA=npc_maker\nOTHER=x\n')
    s = db_settings.read(f)
    assert s.schema == "npc_maker" and s.database_url.endswith("/jotunheim") and "pw" not in repr(s)
    monkeypatch.setenv("NPC_MAKER_SETTINGS", str(f))
    assert db_settings.read().schema == "npc_maker"
    monkeypatch.delenv("NPC_MAKER_SETTINGS")
    assert str(db_settings.settings_file()) == "/run/npc_maker/npc_maker.env"
    for text, why in (("", "no DATABASE_URL"), ("DATABASE_URL=mysql://x/y", "not a PostgreSQL"),
                      ("DATABASE_URL=postgresql://x/y\nPGSCHEMA=a;drop", "plain schema")):
        f.write_text(text)
        with pytest.raises(db_settings.SettingsError, match=why):
            db_settings.read(f)
    with pytest.raises(db_settings.SettingsError, match="stack db add npc_maker"):
        db_settings.read(tmp_path / "missing.env")


def test_the_memory_store_is_a_cast_store():
    store: cast_store.CastStore = MemoryStore()
    assert store.project("nobody") is None


# --- web sessions (N2_PLAN.md S-3, D-3) ------------------------------------------------------------
def test_a_web_session_is_kept_by_its_hash_and_its_refresh_token_replaced(store):
    from services.cast_store import WebSession
    h = "ab" * 32
    assert store.session(h) is None
    store.session_create(WebSession(h, "acct-1", "Gale", False, "refresh-1"))
    got = store.session(h)
    assert (got.account_id, got.account_name, got.is_admin, got.refresh_token) == ("acct-1", "Gale", False, "refresh-1")
    assert got.created_at and got.last_used_at
    store.session_set_refresh(h, "refresh-2")
    assert store.session(h).refresh_token == "refresh-2"
    assert "refresh" not in repr(store.session(h))                       # never in a log line
    store.session_delete(h)
    assert store.session(h) is None
    store.session_set_refresh(h, "refresh-3")                             # a deleted one stays deleted
    assert store.session(h) is None


# --- portrait presets (PRESETS_PLAN.md S-1) -----------------------------------------------------------
def test_the_preset_library_ships_two_and_keeps_revisions(store, project):
    from services import portrait_templates as pt
    assert [t.id for t in store.presets()] == [pt.BUILT_IN_ID, pt.SDXL_PRESET_ID]
    flux, sdxl = store.presets()
    assert flux.doc["model"]["family"] == "flux2" and sdxl.doc["model"]["family"] == "sdxl"
    assert flux.doc["style"] == sdxl.doc["style"]                               # the same look
    made = store.put_preset("preset.x", {**pt.built_in(), "name": "Abbey"}, None)
    assert made.revision == 1 and [t.id for t in store.presets()][-1] == "preset.x"
    with pytest.raises(Stale) as e:
        store.put_preset("preset.x", made.doc, 5)
    assert e.value.current == 1
    assert store.put_preset("preset.x", {**made.doc, "name": "Abbey at dusk"}, 1).revision == 2
    store.delete_preset("preset.x")
    with pytest.raises(NotFound):
        store.preset("preset.x")


def test_a_project_remembers_the_preset_it_chose(store, project):
    from services import portrait_templates as pt
    assert store.project_default_preset(project.id) is None
    store.set_project_default_preset(project.id, pt.SDXL_PRESET_ID)
    assert store.project_default_preset(project.id) == pt.SDXL_PRESET_ID
    with pytest.raises(NotFound):
        store.set_project_default_preset(project.id, "preset.nope")
    store.set_project_default_preset(project.id, None)
    assert store.project_default_preset(project.id) is None


@pgtest.live
def test_a_deleted_preset_is_not_seeded_again():
    from services import cast_pg
    from services import portrait_templates as pt
    s = pgtest.Scratch()
    try:
        s.store.delete_preset(pt.SDXL_PRESET_ID)
        cast_pg.migrate(s.engine)                                               # a restart migrates again
        again = cast_pg.PgStore(s.engine)
        assert [t.id for t in again.presets()] == [pt.BUILT_IN_ID]
    finally:
        s.close()
