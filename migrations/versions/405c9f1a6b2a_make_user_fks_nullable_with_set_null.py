"""Make user FKs nullable with ondelete SET NULL

Makes datasets.uploaded_by_user_id and certificates.owner_user_id nullable
so that permanently deleting a user doesn't fail on FK constraints.

Revision ID: 405c9f1a6b2a
Revises: 8b9a12c4d9e0
Create Date: 2026-07-23

"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "405c9f1a6b2a"
down_revision: Union[str, Sequence[str], None] = "8b9a12c4d9e0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    if dialect == "postgresql":
        # Drop auto-named FK constraints and re-create with ondelete SET NULL

        # datasets.uploaded_by_user_id
        op.execute(
            "ALTER TABLE datasets DROP CONSTRAINT IF EXISTS datasets_uploaded_by_user_id_fkey"
        )
        op.execute(
            "ALTER TABLE datasets ALTER COLUMN uploaded_by_user_id DROP NOT NULL"
        )
        op.execute(
            "ALTER TABLE datasets ADD CONSTRAINT datasets_uploaded_by_user_id_fkey "
            "FOREIGN KEY (uploaded_by_user_id) REFERENCES users(id) ON DELETE SET NULL"
        )

        # certificates.owner_user_id
        op.execute(
            "ALTER TABLE certificates DROP CONSTRAINT IF EXISTS certificates_owner_user_id_fkey"
        )
        op.execute(
            "ALTER TABLE certificates ALTER COLUMN owner_user_id DROP NOT NULL"
        )
        op.execute(
            "ALTER TABLE certificates ADD CONSTRAINT certificates_owner_user_id_fkey "
            "FOREIGN KEY (owner_user_id) REFERENCES users(id) ON DELETE SET NULL"
        )
    else:
        # SQLite — can't alter FKs easily; use batch mode
        with op.batch_alter_table("datasets") as batch_op:
            batch_op.drop_constraint("fk_datasets_uploaded_by_user_id", type_="foreignkey")
            batch_op.alter_column("uploaded_by_user_id", nullable=True)
            batch_op.create_foreign_key(
                "fk_datasets_uploaded_by_user_id",
                "users",
                ["uploaded_by_user_id"],
                ["id"],
                ondelete="SET NULL",
            )

        with op.batch_alter_table("certificates") as batch_op:
            batch_op.drop_constraint("fk_certificates_owner_user_id", type_="foreignkey")
            batch_op.alter_column("owner_user_id", nullable=True)
            batch_op.create_foreign_key(
                "fk_certificates_owner_user_id",
                "users",
                ["owner_user_id"],
                ["id"],
                ondelete="SET NULL",
            )


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    if dialect == "postgresql":
        # Restore original NOT NULL constraints without ondelete
        op.execute(
            "ALTER TABLE datasets DROP CONSTRAINT IF EXISTS datasets_uploaded_by_user_id_fkey"
        )
        op.execute(
            "ALTER TABLE datasets ALTER COLUMN uploaded_by_user_id SET NOT NULL"
        )
        op.execute(
            "ALTER TABLE datasets ADD CONSTRAINT datasets_uploaded_by_user_id_fkey "
            "FOREIGN KEY (uploaded_by_user_id) REFERENCES users(id)"
        )

        op.execute(
            "ALTER TABLE certificates DROP CONSTRAINT IF EXISTS certificates_owner_user_id_fkey"
        )
        op.execute(
            "ALTER TABLE certificates ALTER COLUMN owner_user_id SET NOT NULL"
        )
        op.execute(
            "ALTER TABLE certificates ADD CONSTRAINT certificates_owner_user_id_fkey "
            "FOREIGN KEY (owner_user_id) REFERENCES users(id)"
        )
    else:
        with op.batch_alter_table("datasets") as batch_op:
            batch_op.drop_constraint("fk_datasets_uploaded_by_user_id", type_="foreignkey")
            batch_op.alter_column("uploaded_by_user_id", nullable=False)
            batch_op.create_foreign_key(
                "fk_datasets_uploaded_by_user_id",
                "users",
                ["uploaded_by_user_id"],
                ["id"],
            )

        with op.batch_alter_table("certificates") as batch_op:
            batch_op.drop_constraint("fk_certificates_owner_user_id", type_="foreignkey")
            batch_op.alter_column("owner_user_id", nullable=False)
            batch_op.create_foreign_key(
                "fk_certificates_owner_user_id",
                "users",
                ["owner_user_id"],
                ["id"],
            )
