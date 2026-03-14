"""replace_is_active_with_status_enum

Revision ID: f038ca2d1ef9
Revises: b13f4595bd05
Create Date: 2026-03-13 21:33:26.902131

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f038ca2d1ef9'
down_revision: Union[str, Sequence[str], None] = 'b13f4595bd05'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE TYPE userstatus AS ENUM ('PENDING', 'ACTIVE', 'DISABLED', 'DELETED')")

    op.add_column('users', sa.Column(
        'status',
        sa.Enum('PENDING', 'ACTIVE', 'DISABLED', 'DELETED', name='userstatus'),
        nullable=True
    ))

    op.execute("""
        UPDATE users SET status = CASE
            WHEN is_active = TRUE THEN 'ACTIVE'::userstatus
            WHEN deleted_at IS NOT NULL THEN 'DELETED'::userstatus
            ELSE 'PENDING'::userstatus
        END
    """)

    op.alter_column('users', 'status', nullable=False)
    op.drop_column('users', 'is_active')


def downgrade() -> None:
    op.add_column('users', sa.Column('is_active', sa.Boolean(), nullable=True))

    op.execute("""
        UPDATE users SET is_active = CASE
            WHEN status = 'ACTIVE' THEN TRUE
            ELSE FALSE
        END
    """)

    op.alter_column('users', 'is_active', nullable=False)
    op.drop_column('users', 'status')
    op.execute("DROP TYPE userstatus")