"""npc_maker N2 (N2_PLAN.md S-7, D-10): Create with AI's interviews move from files to the project.

`doc` is the interview as services/creator.py keeps it (models.schema.Interview); a source's text is kept
beside it, and its notes stay in the interview's document. N1's interview files are not carried over.
"""
from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade():
    op.execute("""
        create table interviews (
          project_id text not null references projects (id) on delete cascade,
          id text not null,
          started_by text not null,
          doc json not null,
          updated_at timestamptz not null default now(),
          primary key (project_id, id))""")
    op.execute("create index interviews_recent on interviews (project_id, updated_at desc)")
    op.execute("""
        create table interview_sources (
          project_id text not null,
          interview_id text not null,
          id text not null,
          name text not null,
          text text not null,
          primary key (project_id, interview_id, id),
          foreign key (project_id, interview_id) references interviews (project_id, id) on delete cascade)""")


def downgrade():
    op.execute("drop table interview_sources")
    op.execute("drop table interviews")
