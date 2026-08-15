"""create privacy_profiles table

Revision ID: 78fcfbccf5a6
Revises: a1f2c3d4e5b6
Create Date: 2026-08-13 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "78fcfbccf5a6"
down_revision: str | Sequence[str] | None = "a1f2c3d4e5b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema: create privacy_profiles table and its required enum."""
    bind = op.get_bind()

    if bind.dialect.name == "postgresql":
        op.execute(
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'privacylevel') "
            "THEN CREATE TYPE privacylevel AS ENUM ('HIGH_PRIVACY', 'BALANCED', 'HIGH_UTILITY'); END IF; END $$;"
        )

        from sqlalchemy.dialects.postgresql import ENUM as PG_ENUM

        level_col = PG_ENUM("HIGH_PRIVACY", "BALANCED", "HIGH_UTILITY", name="privacylevel", create_type=False)
    else:
        level_col = sa.Enum("HIGH_PRIVACY", "BALANCED", "HIGH_UTILITY", name="privacylevel")

    from sqlalchemy.dialects import postgresql

    strategy_params_col = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")

    op.create_table(
        "privacy_profiles",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("level", level_col, nullable=False, server_default="BALANCED"),
        sa.Column("strategy_params", strategy_params_col, nullable=False),
        sa.Column("is_builtin", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("owner_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_index(op.f("ix_privacy_profiles_id"), "privacy_profiles", ["id"], unique=False)
    op.create_index(op.f("ix_privacy_profiles_owner_id"), "privacy_profiles", ["owner_id"], unique=False)


def downgrade() -> None:
    """Downgrade schema: drop privacy_profiles table and its enum type."""
    op.drop_index(op.f("ix_privacy_profiles_owner_id"), table_name="privacy_profiles")
    op.drop_index(op.f("ix_privacy_profiles_id"), table_name="privacy_profiles")
    op.drop_table("privacy_profiles")

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP TYPE IF EXISTS privacylevel CASCADE;")
