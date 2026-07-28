"""rename file_path to canonical_path
 
Revision ID: e71b2d3e4f5a
Revises: 405c9f1a6b2a
Create Date: 2026-07-28 15:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e71b2d3e4f5a"
down_revision: str | Sequence[str] | None = "405c9f1a6b2a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("datasets") as batch_op:
        batch_op.alter_column("file_path", new_column_name="canonical_path")
        batch_op.add_column(sa.Column("original_format", sa.String(length=10), server_default="csv", nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("datasets") as batch_op:
        batch_op.drop_column("original_format")
        batch_op.alter_column("canonical_path", new_column_name="file_path")
