"""Create peers table

Revision ID: f6c9be5d5dc5
Revises: 405c9f1a6b2a
Create Date: 2026-07-28 17:00:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "f6c9be5d5dc5"
down_revision: str | Sequence[str] | None = "405c9f1a6b2a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "peers",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("region", sa.String(length=50), nullable=True),
        sa.Column("tier", sa.String(length=50), nullable=True),
        sa.Column(
            "status",
            postgresql.ENUM("PENDING", "ACTIVE", "INACTIVE", "SUSPENDED", name="peerstatus"),
            server_default="PENDING",
            nullable=False,
        ),
        sa.Column("api_token_hash", sa.String(length=64), nullable=True),
        sa.Column("last_poll_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.String(length=50), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_peers_api_token_hash", "peers", ["api_token_hash"])
    op.create_index("ix_peers_user_id", "peers", ["user_id"])
    op.create_index("ix_peers_id", "peers", ["id"])


def downgrade() -> None:
    op.drop_index("ix_peers_id", table_name="peers")
    op.drop_index("ix_peers_user_id", table_name="peers")
    op.drop_index("ix_peers_api_token_hash", table_name="peers")
    op.drop_table("peers")
    op.execute("DROP TYPE IF EXISTS peerstatus")
