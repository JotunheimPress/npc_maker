"""npc_maker portrait presets (PRESETS_PLAN.md S-1, D-1 to D-3): an app-wide library admins manage, seeded
once with the shipped presets (FLUX.2 and SDXL), and the preset a project chose as its default."""
import json

from alembic import op
from sqlalchemy import text

revision = "0007"
down_revision = "0006"


def upgrade():
    from services import portrait_templates as pt
    op.execute("""
        create table portrait_presets (
          id text primary key,
          doc json not null,
          revision integer not null default 1,
          updated_at timestamptz not null default now())""")
    op.execute("alter table projects add column default_preset text")
    for pid, doc in pt.presets().items():                 # once: a preset deleted later stays deleted
        op.get_bind().execute(text("insert into portrait_presets (id, doc) values (:i, cast(:d as json))"),
                              {"i": pid, "d": json.dumps(pt.check(doc))})


def downgrade():
    op.execute("alter table projects drop column default_preset")
    op.execute("drop table portrait_presets")
