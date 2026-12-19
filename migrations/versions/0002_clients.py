"""npc_maker N2 (N2_PLAN.md, "Schema changes"): projects become records of jp-auth's (D-9), NPCs can be
archived (D-8), and web sessions are kept for jp-auth sign-in (D-3).

Dropping `projects.name` and `owner` loses N1's project names: jp-auth has the names now, and N1 had
only one empty project on this machine (S-10 removes it).

The refresh token is a secret held for the browser, which never sees it (spec D-9); the session id
is kept only as its SHA-256.
"""
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade():
    op.execute("alter table projects drop column name, drop column owner, add column deleted_at timestamptz")
    op.execute("alter table npcs add column archived_at timestamptz")
    op.execute("""
        create table web_sessions (
          id_hash text primary key, account_id text not null, account_name text not null,
          is_admin boolean not null default false, refresh_token text not null,
          created_at timestamptz not null default now(), last_used_at timestamptz not null default now())""")
    op.execute("create index web_sessions_by_account on web_sessions (account_id)")


def downgrade():
    op.execute("drop table web_sessions")
    op.execute("alter table npcs drop column archived_at")
    op.execute("alter table projects drop column deleted_at, add column name text not null default '', "
               "add column owner text not null default ''")
