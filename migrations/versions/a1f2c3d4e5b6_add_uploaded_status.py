"""add UPLOADED status to datasetstatus enum

Revision ID: a1f2c3d4e5b6
Revises: e71b2d3e4f5a
Create Date: 2026-08-10 10:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1f2c3d4e5b6"
down_revision: str | Sequence[str] | None = "e71b2d3e4f5a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TYPE datasetstatus ADD VALUE 'UPLOADED'")


def downgrade() -> None:
    # PostgreSQL does not support removing enum values; do nothing.
    pass
