"""Full-text search indexes on recalls, products and vehicles.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-27 22:40:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Copied from models/recall.py on purpose: a migration must not change when the models do.
INDEXES = {
    "recalls": "to_tsvector('english', title || ' ' || coalesce(hazard, '') || ' ' || "
    "coalesce(raw->>'Summary', raw->>'Description', raw->>'product_description', ''))",
    "recall_vehicles": "to_tsvector('simple', make || ' ' || model || ' ' || "
    "replace(model, '-', '') || ' ' || model_year::text)",
    "recall_products": "to_tsvector('simple', "
    "coalesce(brand, '') || ' ' || coalesce(product_name, ''))",
}


def upgrade() -> None:
    """Upgrade schema."""
    for table, expression in INDEXES.items():
        op.create_index(f"ix_{table}_fts", table, [sa.text(expression)], postgresql_using="gin")


def downgrade() -> None:
    """Downgrade schema."""
    for table in INDEXES:
        op.drop_index(f"ix_{table}_fts", table_name=table)
