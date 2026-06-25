"""widen background_tasks.error_message to Text

Revision ID: b7e2f1a4c9d0
Revises: 9d49fa3f4a08
Create Date: 2026-06-18 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b7e2f1a4c9d0'
down_revision: Union[str, Sequence[str], None] = '9d49fa3f4a08'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.alter_column(
        'background_tasks',
        'error_message',
        existing_type=sa.String(length=500),
        type_=sa.Text(),
        existing_nullable=True,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.alter_column(
        'background_tasks',
        'error_message',
        existing_type=sa.Text(),
        type_=sa.String(length=500),
        existing_nullable=True,
    )
