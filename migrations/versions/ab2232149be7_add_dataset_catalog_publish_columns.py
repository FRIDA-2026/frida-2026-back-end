"""add dataset catalog publish columns

Revision ID: ab2232149be7
Revises: a49c5b4e6e96
Create Date: 2026-07-28 15:22:13.804524

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'ab2232149be7'
down_revision: str | Sequence[str] | None = 'a49c5b4e6e96'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "datasets",
        sa.Column("is_published", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column(
        "datasets",
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("datasets", "published_at")
    op.drop_column("datasets", "is_published")
