"""Keep matches when a recall is re-extracted; allow one alert per match and channel.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-28 12:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PRODUCT_FK = "fk_matches_recall_product_id_recall_products"


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_constraint(op.f(PRODUCT_FK), "matches", type_="foreignkey")
    op.create_foreign_key(
        op.f(PRODUCT_FK),
        "matches",
        "recall_products",
        ["recall_product_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_unique_constraint(
        op.f("uq_alerts_match_id_channel"), "alerts", ["match_id", "channel"]
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(op.f("uq_alerts_match_id_channel"), "alerts", type_="unique")
    op.drop_constraint(op.f(PRODUCT_FK), "matches", type_="foreignkey")
    op.create_foreign_key(
        op.f(PRODUCT_FK),
        "matches",
        "recall_products",
        ["recall_product_id"],
        ["id"],
        ondelete="CASCADE",
    )
