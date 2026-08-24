"""make_privacy_level_nullable

Revision ID: 069a213e84c4
Revises: 78fcfbccf5a6
Create Date: 2026-08-24 14:16:00.838563

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '069a213e84c4'
down_revision: Union[str, Sequence[str], None] = '78fcfbccf5a6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.alter_column('privacy_profiles', 'level', nullable=True)


def downgrade() -> None:
    """Downgrade schema."""
    op.alter_column('privacy_profiles', 'level', nullable=False)