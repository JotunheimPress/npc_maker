"""npc_maker N3 (N3_PLAN.md S-4, D-7): generated portraits waiting for the GM, with what made them.
They go with their NPC; unapproved ones older than 30 days are pruned by the app."""
from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade():
    op.execute("""
        create table portrait_candidates (
          project_id text not null,
          id text not null,
          npc_id text not null,
          image bytea not null,
          image_type text not null,
          prompt text not null,
          negative text not null default '',
          seed bigint not null,
          batch_index integer not null default 0,
          checkpoint text not null,
          family text not null,
          template_id text not null,
          template_revision integer not null,
          created_by text not null,
          created_at timestamptz not null default now(),
          approved_at timestamptz,
          primary key (project_id, id),
          foreign key (project_id, npc_id) references npcs (project_id, id) on delete cascade)""")
    op.execute("create index portrait_candidates_by_npc on portrait_candidates (project_id, npc_id, created_at)")
    op.execute("create index portrait_candidates_unapproved on portrait_candidates (created_at) "
               "where approved_at is null")


def downgrade():
    op.execute("drop table portrait_candidates")
