"""0016: market switch - per-org market + market-tagged domain knowledge.

Adds ``market`` (``"at"`` | ``"de"``, default ``"at"``) to:

- ``organizations`` - the tenant's procurement market as an org SETTING
  (not a feature flag; core/flags.py stays boolean-only). Default ``"at"``
  keeps every existing org on the Austrian path.
- ``regulations`` / ``regulation_classes`` - the D2 curated domain-knowledge
  tables carry the same tag so rules resolve per market. Existing rows are
  backfilled ``"at"`` via ``server_default``.

Purely additive (P1 - core trunk unchanged).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0016_market_switch"
down_revision = "0015_webhooks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "organizations", sa.Column("market", sa.String(16), nullable=False, server_default="at")
    )
    op.add_column(
        "regulations", sa.Column("market", sa.String(16), nullable=False, server_default="at")
    )
    op.add_column(
        "regulation_classes",
        sa.Column("market", sa.String(16), nullable=False, server_default="at"),
    )


def downgrade() -> None:
    op.drop_column("regulation_classes", "market")
    op.drop_column("regulations", "market")
    op.drop_column("organizations", "market")
