"""add hub lease ttl columns

Revision ID: a49c5b4e6e96
Revises: 58b416912ecf
Create Date: 2026-07-28 14:47:46.200992

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'a49c5b4e6e96'
down_revision: str | Sequence[str] | None = '58b416912ecf'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "hub_jobs",
        sa.Column("lease_seconds", sa.Integer(), nullable=False, server_default="300"),
    )
    op.add_column(
        "hub_batches",
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("hub_batches", "assigned_at")
    op.drop_column("hub_jobs", "lease_seconds")
