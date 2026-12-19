"""npc_maker N3 (N3_PLAN.md S-1, D-3): a project's portrait templates, one of them its default.
The document is kept as `services/portrait_templates.check` left it; each save adds one to `revision`."""
from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade():
    op.execute("""
        create table portrait_templates (
          project_id text not null references projects (id) on delete cascade,
          id text not null,
          doc json not null,
          revision integer not null default 1,
          is_default boolean not null default false,
          updated_at timestamptz not null default now(),
          primary key (project_id, id))""")
    op.execute("create unique index portrait_templates_one_default on portrait_templates (project_id) "
               "where is_default")


def downgrade():
    op.execute("drop table portrait_templates")
