"""Add AWAITING_ACCEPTANCE to datasetstatus enum

Revision ID: 58b416912ecf
Revises: eed477f1cdc5
Create Date: 2026-07-28 19:00:00.000000+00:00

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "58b416912ecf"
down_revision: str | Sequence[str] | None = "eed477f1cdc5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TYPE datasetstatus ADD VALUE IF NOT EXISTS 'AWAITING_ACCEPTANCE'")


def downgrade() -> None:
    # PostgreSQL does not support removing enum values without rebuilding the type.
    # Reversing this migration is intentionally left as a no-op.
    pass
