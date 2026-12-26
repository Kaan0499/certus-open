"""0018: org-level pricing preferences (plan §3.2).

Two nullable org SETTING columns on ``organizations`` (no new tables, no RLS
change — org settings travel the privileged session factory like ``market``):

- ``default_pricing_region`` — "DE" | "AT" | "BY"; NULL = derive from the
  org's market setting ("de" -> "DE", "at" -> "AT", unknown -> "DE").
- ``default_atlas_source`` — preferred atlas source tag (e.g. "EXAMPLE");
  NULL = engine default.

Purely additive (P1 - core trunk unchanged).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0018_pricing_preferences"
down_revision = "0017_pricing_reference"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "organizations",
        sa.Column("default_pricing_region", sa.String(10), nullable=True),
    )
    op.add_column(
        "organizations",
        sa.Column("default_atlas_source", sa.String(50), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("organizations", "default_atlas_source")
    op.drop_column("organizations", "default_pricing_region")
