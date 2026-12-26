"""0010: vault_feedback unique (vault_record_id, action) + DB-clock timestamps.

Adversarial-review fixes:

- ``uq_vault_feedback_record_action`` - one feedback row per (record,
  action). A double-confirm must never inflate the D8
  accepted_feedback_count() that gates the mandatory-confirm safety net;
  repository.write_back handles re-submission idempotently in Python, the
  constraint is the DB-level backstop.
- ``audit_log.created_at`` gets ``server_default=now()`` so audit timestamps
  are DB-authoritative, not app-server clock (drift risk).

SQLite note: the test auth DB is created via metadata.create_all, which
applies the model-level constraint directly; the ALTER TABLE branch only
runs on Postgres.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_vault_feedback_unique"
down_revision = "0009_v31_skeleton"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.create_unique_constraint(
            "uq_vault_feedback_record_action",
            "vault_feedback",
            ["vault_record_id", "action"],
        )
        op.alter_column(
            "audit_log",
            "created_at",
            server_default=sa.text("now()"),
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.alter_column("audit_log", "created_at", server_default=None)
        op.drop_constraint("uq_vault_feedback_record_action", "vault_feedback", type_="unique")
