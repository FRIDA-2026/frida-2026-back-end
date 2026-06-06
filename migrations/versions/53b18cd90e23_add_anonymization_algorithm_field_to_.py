"""add anonymization algorithm field to datasets table

Revision ID: 53b18cd90e23
Revises: 1c6c811b1e7b
Create Date: 2026-06-01 18:34:46.382097

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '53b18cd90e23'
down_revision: Union[str, Sequence[str], None] = '1c6c811b1e7b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('datasets', sa.Column('anonymization_algorithm', sa.String(length=100), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('datasets', 'anonymization_algorithm')
