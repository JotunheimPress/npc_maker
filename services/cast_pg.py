"""The cast store in PostgreSQL (N1_PLAN.md S-4): SQLAlchemy Core over psycopg 3, the schema by
Alembic (`migrations/`), as narrative_engine does it.

Tables are unqualified: the login's search_path names the schema, as `stack db` sets it up (or
`PGSCHEMA` in the settings file). 3 s to connect, 5 s a statement. A database that can't be
reached raises `Unavailable`; the pool checks a connection before using it, so the next call
after the database is back works.

`connect()` is what the service calls at start: settings file → engine → migration → store.
"""
from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Iterator, Optional

import sqlalchemy as sa

from services.cast_store import (CANDIDATE_FIELDS, KEEP, SESSION_IDLE_DAYS, Archived, Candidate, NotFound, Npc,
                                 Project, Stale, StoreError, Template, Unavailable, WebSession, card_doc, card_tags,
                                 check_portrait, matches, name_key, new_id)

log = logging.getLogger(__name__)
MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"


class SchemaTooNew(StoreError):
    pass


class SchemaMissing(StoreError):
    """PGSCHEMA names a schema that isn't there: tables would land in `public` instead."""


def open_engine(url: str, schema: Optional[str] = None) -> sa.Engine:
    u = sa.make_url(url)
    if u.drivername in ("postgres", "postgresql"):
        u = u.set(drivername="postgresql+psycopg")
    options = "-c statement_timeout=5000" + (f" -c search_path={schema},public" if schema else "")
    return sa.create_engine(u, pool_pre_ping=True, pool_size=5, max_overflow=5, pool_timeout=3,
                            connect_args={"connect_timeout": 3, "options": options})


_DOWN = (sa.exc.OperationalError, sa.exc.InterfaceError)


def _unavailable(exc: Exception) -> Unavailable:
    why = str(getattr(exc, "orig", None) or exc).strip().splitlines()
    log.warning("cast database: %s", why[-1] if why else type(exc).__name__)
    return Unavailable("the cast database can't be reached")


@contextmanager
def _tx(engine: sa.Engine) -> Iterator[sa.Connection]:
    try:
        with engine.begin() as conn:
            yield conn
    except sa.exc.DBAPIError as exc:
        if isinstance(exc, _DOWN) or exc.connection_invalidated:
            raise _unavailable(exc) from exc
        raise
    except sa.exc.TimeoutError as exc:
        raise _unavailable(exc) from exc


def migrate(engine: sa.Engine, schema: Optional[str] = None) -> None:
    """Bring the schema up to date, one server at a time, in one transaction. With `schema`
    (PGSCHEMA), it must be the one the tables go in, not `public` by default."""
    from alembic import command
    from alembic.config import Config
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    with _tx(engine) as conn:
        conn.execute(sa.text("set local statement_timeout = 120000"))
        if schema and conn.execute(sa.text("select current_schema()")).scalar() != schema:
            raise SchemaMissing(f"the cast database has no schema {schema!r}: "
                                "run stack db add npc_maker --in jotunheim")
        conn.execute(sa.text("select pg_advisory_xact_lock(hashtext('npc_maker:' || current_schema()))"))
        cfg = Config()
        cfg.set_main_option("script_location", str(MIGRATIONS).replace("%", "%%"))
        cfg.attributes["connection"] = conn
        known = {r.revision for r in ScriptDirectory.from_config(cfg).walk_revisions()}
        for rev in MigrationContext.configure(conn).get_current_heads():
            if rev not in known:
                raise SchemaTooNew(f"the cast database is at {rev}, which this version doesn't know: "
                                   "update npc_maker")
        command.upgrade(cfg, "head")


def connect(settings_path=None) -> "PgStore":
    """The service's store, from the settings file; the schema migrated."""
    from services import db_settings

    s = db_settings.read(settings_path)
    engine = open_engine(s.database_url, s.schema)
    try:
        migrate(engine, s.schema)
    except BaseException:
        engine.dispose()
        raise
    return PgStore(engine)


def _iso(value) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _plain(text: str) -> str:
    return text.replace("\x00", "")                  # text columns can't hold NUL; the card keeps it


_NPC_COLS = ("project_id, id, doc, revision, portrait is not null as has_portrait, "
             "created_at, updated_at, archived_at")
_ARCHIVED = "this NPC is archived: restore it to change it"


class PgStore:
    def __init__(self, engine: sa.Engine) -> None:
        self.engine = engine

    # --- web sessions (N2_PLAN.md D-3) ---------------------------------------------
    def session_create(self, s: WebSession) -> None:
        with _tx(self.engine) as c:
            c.execute(sa.text("delete from web_sessions where last_used_at < now() - make_interval(days => :d)"),
                      {"d": SESSION_IDLE_DAYS})
            c.execute(sa.text("insert into web_sessions (id_hash, account_id, account_name, is_admin, refresh_token) "
                              "values (:h, :a, :n, :adm, :r)"),
                      {"h": s.id_hash, "a": s.account_id, "n": s.account_name, "adm": s.is_admin,
                       "r": s.refresh_token})

    def session(self, id_hash: str) -> Optional[WebSession]:
        with _tx(self.engine) as c:
            r = c.execute(sa.text("select * from web_sessions where id_hash = :h"), {"h": id_hash}).first()
        return None if r is None else WebSession(r.id_hash, r.account_id, r.account_name, r.is_admin,
                                                 r.refresh_token, _iso(r.created_at), _iso(r.last_used_at))

    def session_set_refresh(self, id_hash: str, refresh_token: str) -> None:
        with _tx(self.engine) as c:
            c.execute(sa.text("update web_sessions set refresh_token = :r, last_used_at = now() where id_hash = :h"),
                      {"r": refresh_token, "h": id_hash})

    def session_delete(self, id_hash: str) -> None:
        with _tx(self.engine) as c:
            c.execute(sa.text("delete from web_sessions where id_hash = :h"), {"h": id_hash})

    # --- manifests (N2_PLAN.md D-7) -------------------------------------------------------
    def manifest(self, project_id: str, client: str) -> Optional[dict]:
        with _tx(self.engine) as c:
            r = c.execute(sa.text("select doc from manifests where project_id = :p and client = :c"),
                          {"p": project_id, "c": client}).first()
        if r is None:
            return None
        return r.doc if isinstance(r.doc, dict) else json.loads(r.doc)

    # --- Create with AI's interviews (N2_PLAN.md D-10) -------------------------------------
    def interview_put(self, project_id: str, interview_id: str, started_by: str, doc: dict) -> None:
        with _tx(self.engine) as c:
            live = c.execute(sa.text("select 1 from projects where id = :p and deleted_at is null"),
                             {"p": project_id}).first()
            if live is None:
                raise NotFound("no such project")
            c.execute(sa.text(
                "insert into interviews (project_id, id, started_by, doc) values (:p, :i, :b, cast(:d as json)) "
                "on conflict (project_id, id) do update set doc = excluded.doc, updated_at = now()"),
                {"p": project_id, "i": interview_id, "b": started_by, "d": json.dumps(doc)})

    def interview(self, project_id: str, interview_id: str) -> Optional[dict]:
        with _tx(self.engine) as c:
            r = c.execute(sa.text("select doc from interviews where project_id = :p and id = :i"),
                          {"p": project_id, "i": interview_id}).first()
        return None if r is None else (r.doc if isinstance(r.doc, dict) else json.loads(r.doc))

    def interviews(self, project_id: str) -> list[dict]:
        with _tx(self.engine) as c:
            rows = c.execute(sa.text("select doc from interviews where project_id = :p "
                                     "order by updated_at desc, id desc"), {"p": project_id}).all()
        return [r.doc if isinstance(r.doc, dict) else json.loads(r.doc) for r in rows]

    def interview_delete(self, project_id: str, interview_id: str) -> bool:
        with _tx(self.engine) as c:
            return c.execute(sa.text("delete from interviews where project_id = :p and id = :i"),
                             {"p": project_id, "i": interview_id}).rowcount > 0

    def interview_source_put(self, project_id: str, interview_id: str, source_id: str, name: str,
                             text: str) -> None:
        with _tx(self.engine) as c:
            try:
                c.execute(sa.text(
                    "insert into interview_sources (project_id, interview_id, id, name, text) "
                    "values (:p, :i, :s, :n, :t) on conflict (project_id, interview_id, id) "
                    "do update set name = excluded.name, text = excluded.text"),
                    {"p": project_id, "i": interview_id, "s": source_id, "n": _plain(name), "t": _plain(text)})
            except sa.exc.IntegrityError:
                raise NotFound("no such interview") from None

    def interview_source_text(self, project_id: str, interview_id: str, source_id: str) -> str:
        with _tx(self.engine) as c:
            r = c.execute(sa.text("select text from interview_sources where project_id = :p and "
                                  "interview_id = :i and id = :s"),
                          {"p": project_id, "i": interview_id, "s": source_id}).first()
        return r.text if r else ""

    def set_manifest(self, project_id: str, client: str, doc: dict) -> None:
        with _tx(self.engine) as c:
            live = c.execute(sa.text("select 1 from projects where id = :p and deleted_at is null for update"),
                             {"p": project_id}).first()
            if live is None:
                raise NotFound("no such project")
            c.execute(sa.text("insert into manifests (project_id, client, doc) values (:p, :c, cast(:d as json)) "
                              "on conflict (project_id, client) do update set doc = excluded.doc, updated_at = now()"),
                      {"p": project_id, "c": client, "d": json.dumps(doc)})

    # --- portrait templates (N3_PLAN.md D-3) ---------------------------------------------
    @staticmethod
    def _tpl(r) -> Template:
        doc = r.doc if isinstance(r.doc, dict) else json.loads(r.doc)
        return Template(r.id, doc, r.revision, bool(r.is_default), _iso(r.updated_at))

    def templates(self, project_id: str) -> list[Template]:
        with _tx(self.engine) as c:
            rows = c.execute(sa.text("select * from portrait_templates where project_id = :p"),
                             {"p": project_id}).all()
        return sorted((self._tpl(r) for r in rows), key=lambda t: (t.doc.get("name", "").lower(), t.id))

    def template(self, project_id: str, template_id: str) -> Template:
        with _tx(self.engine) as c:
            r = c.execute(sa.text("select * from portrait_templates where project_id = :p and id = :t"),
                          {"p": project_id, "t": template_id}).first()
        if r is None:
            raise NotFound("no such template")
        return self._tpl(r)

    def put_template(self, project_id: str, template_id: str, doc: dict, revision: Optional[int]) -> Template:
        with _tx(self.engine) as c:
            live = c.execute(sa.text("select 1 from projects where id = :p and deleted_at is null for update"),
                             {"p": project_id}).first()
            if live is None:
                raise NotFound("no such project")
            old = c.execute(sa.text("select revision from portrait_templates where project_id = :p and id = :t "
                                    "for update"), {"p": project_id, "t": template_id}).first()
            args = {"p": project_id, "t": template_id, "d": json.dumps(doc)}
            if revision is None:
                if old is not None:
                    raise Stale(old.revision)
                r = c.execute(sa.text("insert into portrait_templates (project_id, id, doc) "
                                      "values (:p, :t, cast(:d as json)) returning *"), args).first()
            else:
                if old is None:
                    raise NotFound("no such template")
                if old.revision != revision:
                    raise Stale(old.revision)
                r = c.execute(sa.text("update portrait_templates set doc = cast(:d as json), revision = revision + 1, "
                                      "updated_at = now() where project_id = :p and id = :t returning *"), args).first()
        return self._tpl(r)

    def delete_template(self, project_id: str, template_id: str) -> None:
        with _tx(self.engine) as c:
            n = c.execute(sa.text("delete from portrait_templates where project_id = :p and id = :t"),
                          {"p": project_id, "t": template_id}).rowcount
        if not n:
            raise NotFound("no such template")

    def set_default_template(self, project_id: str, template_id: Optional[str]) -> None:
        with _tx(self.engine) as c:
            c.execute(sa.text("select 1 from projects where id = :p for update"), {"p": project_id})
            if template_id is not None and c.execute(sa.text(
                    "select 1 from portrait_templates where project_id = :p and id = :t"),
                    {"p": project_id, "t": template_id}).first() is None:
                raise NotFound("no such template")
            c.execute(sa.text("update portrait_templates set is_default = false where project_id = :p and is_default"),
                      {"p": project_id})
            if template_id is not None:
                c.execute(sa.text("update portrait_templates set is_default = true where project_id = :p and id = :t"),
                          {"p": project_id, "t": template_id})

    # --- portrait candidates (N3_PLAN.md D-7) ------------------------------------------
    _CAND_COLS = ("id, npc_id, prompt, negative, seed, batch_index, checkpoint, family, template_id, "
                  "template_revision, created_by, image_type, created_at, approved_at")

    # --- portrait presets (PRESETS_PLAN.md D-1): app-wide -------------------------------
    def presets(self) -> list[Template]:
        from services.cast_store import _preset_order
        with _tx(self.engine) as c:
            rows = c.execute(sa.text("select *, false as is_default from portrait_presets")).all()
        return sorted((self._tpl(r) for r in rows), key=_preset_order)

    def preset(self, preset_id: str) -> Template:
        with _tx(self.engine) as c:
            r = c.execute(sa.text("select *, false as is_default from portrait_presets where id = :i"),
                          {"i": preset_id}).first()
        if r is None:
            raise NotFound("no such preset")
        return self._tpl(r)

    def put_preset(self, preset_id: str, doc: dict, revision: Optional[int]) -> Template:
        with _tx(self.engine) as c:
            old = c.execute(sa.text("select revision from portrait_presets where id = :i for update"),
                            {"i": preset_id}).first()
            args = {"i": preset_id, "d": json.dumps(doc)}
            if revision is None:
                if old is not None:
                    raise Stale(old.revision)
                r = c.execute(sa.text("insert into portrait_presets (id, doc) values (:i, cast(:d as json)) "
                                      "returning *, false as is_default"), args).first()
            else:
                if old is None:
                    raise NotFound("no such preset")
                if old.revision != revision:
                    raise Stale(old.revision)
                r = c.execute(sa.text("update portrait_presets set doc = cast(:d as json), revision = revision + 1, "
                                      "updated_at = now() where id = :i returning *, false as is_default"),
                              args).first()
        return self._tpl(r)

    def delete_preset(self, preset_id: str) -> None:
        with _tx(self.engine) as c:
            n = c.execute(sa.text("delete from portrait_presets where id = :i"), {"i": preset_id}).rowcount
        if not n:
            raise NotFound("no such preset")

    def project_default_preset(self, project_id: str) -> Optional[str]:
        with _tx(self.engine) as c:
            r = c.execute(sa.text("select default_preset from projects where id = :p"), {"p": project_id}).first()
        return r.default_preset if r else None

    def set_project_default_preset(self, project_id: str, preset_id: Optional[str]) -> None:
        with _tx(self.engine) as c:
            if preset_id is not None and c.execute(sa.text("select 1 from portrait_presets where id = :i"),
                                                   {"i": preset_id}).first() is None:
                raise NotFound("no such preset")
            c.execute(sa.text("update projects set default_preset = :i where id = :p"),
                      {"i": preset_id, "p": project_id})

    @staticmethod
    def _cand(r) -> Candidate:
        return Candidate(r.id, r.npc_id, r.prompt, r.negative, int(r.seed), r.batch_index, r.checkpoint, r.family,
                         r.template_id, r.template_revision, r.created_by, r.image_type, _iso(r.created_at),
                         _iso(r.approved_at) if r.approved_at else "")

    def add_candidates(self, project_id: str, npc_id: str, items: list[dict]) -> list[Candidate]:
        for it in items:
            check_portrait(it["image"], it["image_type"])
        out = []
        with _tx(self.engine) as c:
            if c.execute(sa.text("select 1 from npcs where project_id = :p and id = :i for share"),
                         {"p": project_id, "i": npc_id}).first() is None:
                raise NotFound("no such NPC")
            for it in items:
                args = {"p": project_id, "id": new_id(), "n": npc_id, "img": bytes(it["image"]),
                        "t": it["image_type"], **{k: it[k] for k in CANDIDATE_FIELDS}}
                r = c.execute(sa.text(
                    "insert into portrait_candidates (project_id, id, npc_id, image, image_type, prompt, negative, "
                    "seed, batch_index, checkpoint, family, template_id, template_revision, created_by) values "
                    "(:p, :id, :n, :img, :t, :prompt, :negative, :seed, :batch_index, :checkpoint, :family, "
                    f":template_id, :template_revision, :created_by) returning {self._CAND_COLS}"), args).first()
                out.append(self._cand(r))
        return out

    def candidates(self, project_id: str, npc_id: str) -> list[Candidate]:
        with _tx(self.engine) as c:
            if c.execute(sa.text("select 1 from npcs where project_id = :p and id = :i"),
                         {"p": project_id, "i": npc_id}).first() is None:
                raise NotFound("no such NPC")
            rows = c.execute(sa.text(f"select {self._CAND_COLS} from portrait_candidates where project_id = :p "
                                     "and npc_id = :i order by created_at desc, batch_index desc"),
                             {"p": project_id, "i": npc_id}).all()
        return [self._cand(r) for r in rows]

    def candidate(self, project_id: str, candidate_id: str) -> Candidate:
        with _tx(self.engine) as c:
            r = c.execute(sa.text(f"select {self._CAND_COLS} from portrait_candidates where project_id = :p "
                                  "and id = :c"), {"p": project_id, "c": candidate_id}).first()
        if r is None:
            raise NotFound("no such portrait candidate")
        return self._cand(r)

    def candidate_image(self, project_id: str, candidate_id: str) -> tuple[bytes, str]:
        with _tx(self.engine) as c:
            r = c.execute(sa.text("select image, image_type from portrait_candidates where project_id = :p "
                                  "and id = :c"), {"p": project_id, "c": candidate_id}).first()
        if r is None:
            raise NotFound("no such portrait candidate")
        return bytes(r.image), r.image_type

    def approve_candidate(self, project_id: str, candidate_id: str) -> Npc:
        with _tx(self.engine) as c:
            cand = c.execute(sa.text("select npc_id from portrait_candidates where project_id = :p and id = :c "
                                     "for update"), {"p": project_id, "c": candidate_id}).first()
            if cand is None:
                raise NotFound("no such portrait candidate")
            r = c.execute(sa.text(
                "update npcs set portrait = pc.image, portrait_type = pc.image_type, updated_at = now() "
                "from portrait_candidates pc where pc.project_id = :p and pc.id = :c and npcs.project_id = :p "
                "and npcs.id = pc.npc_id and npcs.archived_at is null returning "
                + ", ".join(f"npcs.{col.strip()}" for col in _NPC_COLS.split(","))),
                {"p": project_id, "c": candidate_id}).first()
            if r is None:
                raise Archived(_ARCHIVED)
            c.execute(sa.text("update portrait_candidates set approved_at = now() where project_id = :p and id = :c"),
                      {"p": project_id, "c": candidate_id})
        return self._npc(r)

    def delete_candidate(self, project_id: str, candidate_id: str) -> None:
        with _tx(self.engine) as c:
            n = c.execute(sa.text("delete from portrait_candidates where project_id = :p and id = :c"),
                          {"p": project_id, "c": candidate_id}).rowcount
        if not n:
            raise NotFound("no such portrait candidate")

    def prune_candidates(self, before: str) -> int:
        with _tx(self.engine) as c:
            n = c.execute(sa.text("delete from portrait_candidates where approved_at is null "
                                  "and created_at < cast(:b as timestamptz)"), {"b": before}).rowcount
        return int(n)

    # --- projects (records of jp-auth's, N2_PLAN.md D-9) -------------------------------
    @staticmethod
    def _project(r) -> Project:
        return Project(r.id, _iso(r.created_at), _iso(r.updated_at), _iso(r.deleted_at) if r.deleted_at else "")

    def project(self, project_id: str) -> Optional[Project]:
        with _tx(self.engine) as c:
            r = c.execute(sa.text("select * from projects where id = :p"), {"p": project_id}).first()
        return None if r is None else self._project(r)

    def ensure_project(self, project_id: str) -> Project:
        with _tx(self.engine) as c:
            c.execute(sa.text("insert into projects (id) values (:p) on conflict (id) do nothing"), {"p": project_id})
            r = c.execute(sa.text("select * from projects where id = :p"), {"p": project_id}).first()
        if r.deleted_at is not None:
            raise NotFound("no such project")
        return self._project(r)

    def delete_project_data(self, project_id: str) -> int:
        with _tx(self.engine) as c:
            c.execute(sa.text("insert into projects (id) values (:p) on conflict (id) do nothing"), {"p": project_id})
            c.execute(sa.text("select id from projects where id = :p for update"), {"p": project_id})
            n = c.execute(sa.text("delete from npcs where project_id = :p"), {"p": project_id}).rowcount
            c.execute(sa.text("delete from manifests where project_id = :p"), {"p": project_id})
            c.execute(sa.text("delete from portrait_templates where project_id = :p"), {"p": project_id})
            c.execute(sa.text("delete from portrait_candidates where project_id = :p"), {"p": project_id})
            c.execute(sa.text("delete from interviews where project_id = :p"), {"p": project_id})
            c.execute(sa.text("update projects set deleted_at = coalesce(deleted_at, now()), updated_at = now() "
                              "where id = :p"), {"p": project_id})
        return int(n)

    # --- NPCs ---------------------------------------------------------------------
    @staticmethod
    def _npc(r) -> Npc:
        doc = r.doc if isinstance(r.doc, dict) else json.loads(r.doc)
        return Npc(r.project_id, r.id, doc["name"], card_tags(doc), doc, r.revision, bool(r.has_portrait),
                   _iso(r.created_at), _iso(r.updated_at), _iso(r.archived_at) if r.archived_at else "")

    @staticmethod
    def _side(doc: dict) -> dict:
        return {"name": _plain(doc["name"]), "key": _plain(name_key(doc["name"])),
                "tags": [_plain(t) for t in card_tags(doc)], "doc": json.dumps(doc, ensure_ascii=False)}

    def npc_count(self, project_id: str) -> int:
        return self.npc_counts([project_id]).get(project_id, 0)

    def npc_counts(self, project_ids: Iterable[str]) -> dict:
        ids = [str(p) for p in project_ids]
        if not ids:
            return {}
        with _tx(self.engine) as c:
            rows = c.execute(sa.text("select project_id, count(*) as n from npcs where project_id = any(:ids) "
                                     "and archived_at is null group by project_id"), {"ids": ids}).all()
        got = {r.project_id: int(r.n) for r in rows}
        return {p: got.get(p, 0) for p in ids}

    def npcs(self, project_id: str, *, search: str = "", tags: Iterable[str] = (),
             archived: bool = False) -> list[Npc]:
        want = [str(t) for t in tags]
        q = (f"select {_NPC_COLS}, name, tags from npcs where project_id = :p and archived_at is "
             + ("not null" if archived else "null"))
        args: dict = {"p": project_id}
        if want:
            q += " and tags @> cast(:t as text[])"
            args["t"] = want
        with _tx(self.engine) as c:
            rows = c.execute(sa.text(q + " order by name_key, created_at, id"), args).all()
        # Search words may match a tag as well as the name, so the last step is the shared rule.
        return [self._npc(r) for r in rows if matches(r.name, r.tags, search, want)]

    def npc(self, project_id: str, npc_id: str) -> Npc:
        with _tx(self.engine) as c:
            r = c.execute(sa.text(f"select {_NPC_COLS} from npcs where project_id = :p and id = :i"),
                          {"p": project_id, "i": npc_id}).first()
        if r is None:
            raise NotFound("no such NPC")
        return self._npc(r)

    def create(self, project_id: str, doc: dict, portrait: Optional[tuple] = None) -> Npc:
        data, kind = portrait or (None, None)
        check_portrait(data, kind)
        npc_id = new_id()
        side = self._side(card_doc(doc, npc_id))
        with _tx(self.engine) as c:
            if c.execute(sa.text("select 1 from projects where id = :p and deleted_at is null"),
                         {"p": project_id}).first() is None:
                raise NotFound("no such project")
            r = c.execute(sa.text(
                "insert into npcs (project_id, id, name, name_key, tags, doc, portrait, portrait_type) "
                "values (:p, :i, :name, :key, :tags, cast(:doc as json), :d, :k) "
                f"returning {_NPC_COLS}"),
                {"p": project_id, "i": npc_id, **side, "d": bytes(data) if data is not None else None,
                 "k": kind if data is not None else None}).first()
        return self._npc(r)

    def update(self, project_id: str, npc_id: str, doc: dict, revision: int, portrait=KEEP) -> Npc:
        side = self._side(card_doc(doc, npc_id))
        picture_sql, picture = "", {}
        if portrait is not KEEP:
            data, kind = portrait or (None, None)
            check_portrait(data, kind)
            picture_sql = "portrait = :d, portrait_type = :k, "
            picture = {"d": bytes(data) if data is not None else None, "k": kind if data is not None else None}
        with _tx(self.engine) as c:
            r = c.execute(sa.text(
                "update npcs set name = :name, name_key = :key, tags = :tags, doc = cast(:doc as json), "
                f"{picture_sql}revision = revision + 1, updated_at = now() "
                f"where project_id = :p and id = :i and revision = :r and archived_at is null "
                f"returning {_NPC_COLS}"),
                {"p": project_id, "i": npc_id, "r": int(revision), **side, **picture}).first()
            if r is None:
                cur = c.execute(sa.text("select revision, archived_at from npcs where project_id = :p and id = :i"),
                                {"p": project_id, "i": npc_id}).first()
                if cur is None:
                    raise NotFound("no such NPC")
                if cur.archived_at is not None:
                    raise Archived(_ARCHIVED)
                raise Stale(int(cur.revision))
        return self._npc(r)

    def duplicate(self, project_id: str, npc_id: str, name: Optional[str] = None) -> Npc:
        src = self.npc(project_id, npc_id)
        new = new_id()
        doc = dict(src.doc)
        doc["name"] = name or f"{src.name} (copy)"
        side = self._side(card_doc(doc, new))
        with _tx(self.engine) as c:
            r = c.execute(sa.text(
                "insert into npcs (project_id, id, name, name_key, tags, doc, portrait, portrait_type) "
                "select project_id, :n, :name, :key, :tags, cast(:doc as json), portrait, portrait_type "
                f"from npcs where project_id = :p and id = :i returning {_NPC_COLS}"),
                {"p": project_id, "i": npc_id, "n": new, **side}).first()
        if r is None:
            raise NotFound("no such NPC")
        return self._npc(r)

    def archive(self, project_id: str, npc_id: str) -> Npc:
        return self._set_archived(project_id, npc_id, "coalesce(archived_at, now())")

    def restore(self, project_id: str, npc_id: str) -> Npc:
        return self._set_archived(project_id, npc_id, "null")

    def _set_archived(self, project_id: str, npc_id: str, value: str) -> Npc:
        with _tx(self.engine) as c:
            r = c.execute(sa.text(f"update npcs set archived_at = {value}, updated_at = now() "
                                  f"where project_id = :p and id = :i returning {_NPC_COLS}"),
                          {"p": project_id, "i": npc_id}).first()
        if r is None:
            raise NotFound("no such NPC")
        return self._npc(r)

    def delete(self, project_id: str, npc_id: str) -> None:
        with _tx(self.engine) as c:
            n = c.execute(sa.text("delete from npcs where project_id = :p and id = :i"),
                          {"p": project_id, "i": npc_id}).rowcount
        if not n:
            raise NotFound("no such NPC")

    def portrait(self, project_id: str, npc_id: str) -> Optional[tuple[bytes, str]]:
        with _tx(self.engine) as c:
            r = c.execute(sa.text("select portrait, portrait_type from npcs where project_id = :p and id = :i"),
                          {"p": project_id, "i": npc_id}).first()
        if r is None:
            raise NotFound("no such NPC")
        return (bytes(r.portrait), r.portrait_type) if r.portrait is not None else None

    def set_portrait(self, project_id: str, npc_id: str, data: Optional[bytes],
                     kind: Optional[str] = None) -> Npc:
        check_portrait(data, kind)
        with _tx(self.engine) as c:
            r = c.execute(sa.text(
                "update npcs set portrait = :d, portrait_type = :k, updated_at = now() "
                f"where project_id = :p and id = :i and archived_at is null returning {_NPC_COLS}"),
                {"p": project_id, "i": npc_id, "d": bytes(data) if data is not None else None,
                 "k": kind if data is not None else None}).first()
        if r is None:
            self.npc(project_id, npc_id)                          # NotFound if it isn't there
            raise Archived(_ARCHIVED)
        return self._npc(r)
