"""npc_maker N2 (N2_PLAN.md S-6, D-7): a manifest per project and client, narrowing what that client may do.
The document is kept as the client's owner sent it, after `services/manifests.py` checked it."""
from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade():
    op.execute("""
        create table manifests (
          project_id text not null references projects (id) on delete cascade,
          client text not null,
          doc json not null,
          updated_at timestamptz not null default now(),
          primary key (project_id, client))""")


def downgrade():
    op.execute("drop table manifests")
