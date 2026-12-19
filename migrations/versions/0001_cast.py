"""Projects and their NPCs (N1_PLAN.md, "Schema").

Written out rather than made from tables in code, which will move on. `json`, not `jsonb`:
it keeps key order and takes the \\u0000 an imported card can hold (D-4).
"""
from alembic import op

revision = "0001"
down_revision = None


def upgrade():
    op.execute("""
        create table projects (
          id text primary key, name text not null, owner text not null,
          created_at timestamptz not null default now(), updated_at timestamptz not null default now())""")
    op.execute("create index projects_by_owner on projects (owner)")
    op.execute("""
        create table npcs (
          project_id text not null references projects (id) on delete cascade,
          id text not null, name text not null, name_key text not null,
          tags text[] not null default '{}', doc json not null,
          portrait bytea, portrait_type text, revision integer not null default 1,
          created_at timestamptz not null default now(), updated_at timestamptz not null default now(),
          primary key (project_id, id))""")
    op.execute("create index npcs_by_name on npcs (project_id, name_key)")
