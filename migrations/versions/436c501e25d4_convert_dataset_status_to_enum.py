"""Convert dataset status to enum

Revision ID: 436c501e25d4
Revises: b7e2f1a4c9d0
Create Date: 2026-06-30 16:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '436c501e25d4'
down_revision: Union[str, Sequence[str], None] = 'b7e2f1a4c9d0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: turn the datasets.status string column into a native enum."""
    datasetstatus = sa.Enum(
        'METADATA_ONLY', 'PROCESSING', 'PROCESSED', name='datasetstatus'
    )
    datasetstatus.create(op.get_bind(), checkfirst=True)

    # Drop the old string default before changing the column type.
    op.execute("ALTER TABLE datasets ALTER COLUMN status DROP DEFAULT")

    # Convert existing lowercase values to the uppercase enum labels.
    op.execute(
        "ALTER TABLE datasets ALTER COLUMN status TYPE datasetstatus "
        "USING upper(status)::datasetstatus"
    )

    op.execute("ALTER TABLE datasets ALTER COLUMN status SET DEFAULT 'METADATA_ONLY'")


def downgrade() -> None:
    """Downgrade schema: revert the enum column back to a lowercase string."""
    op.execute("ALTER TABLE datasets ALTER COLUMN status DROP DEFAULT")

    op.execute(
        "ALTER TABLE datasets ALTER COLUMN status TYPE VARCHAR(50) "
        "USING lower(status::text)"
    )

    op.execute("ALTER TABLE datasets ALTER COLUMN status SET DEFAULT 'metadata_only'")

    sa.Enum(name='datasetstatus').drop(op.get_bind(), checkfirst=True)
