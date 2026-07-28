"""Create hub jobs and hub batches tables

Revision ID: eed477f1cdc5
Revises: f6c9be5d5dc5
Create Date: 2026-07-28 18:00:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "eed477f1cdc5"
down_revision: str | Sequence[str] | None = "f6c9be5d5dc5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "hub_jobs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dataset_id", sa.Integer(), nullable=False),
        sa.Column("owner_user_id", sa.Integer(), nullable=True),
        sa.Column("method", sa.String(length=100), nullable=False),
        sa.Column("params", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("columns", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("constraints", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "status",
            postgresql.ENUM(
                "PENDING", "PROCESSING", "COMPLETED", "FAILED", "CANCELLED", "AWAITING_ACCEPTANCE", name="hubjobstatus"
            ),
            server_default="PENDING",
            nullable=False,
        ),
        sa.Column("total_batches", sa.Integer(), nullable=True),
        sa.Column("completed_batches", sa.Integer(), server_default="0", nullable=False),
        sa.Column("encryption_token", sa.String(length=36), nullable=False),
        sa.Column("raw_file_path", sa.String(length=512), nullable=True),
        sa.Column("output_file_path", sa.String(length=512), nullable=True),
        sa.Column("meta_data", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_hub_jobs_dataset_id", "hub_jobs", ["dataset_id"])
    op.create_index("ix_hub_jobs_owner_user_id", "hub_jobs", ["owner_user_id"])
    op.create_index("ix_hub_jobs_id", "hub_jobs", ["id"])

    op.create_table(
        "hub_batches",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            postgresql.ENUM("PENDING", "ASSIGNED", "COMPLETED", "FAILED", name="hubbatchstatus"),
            server_default="PENDING",
            nullable=False,
        ),
        sa.Column("assigned_peer_id", sa.Integer(), nullable=True),
        sa.Column("raw_file_path", sa.String(length=512), nullable=False),
        sa.Column("result_file_path", sa.String(length=512), nullable=True),
        sa.Column("retries", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["hub_jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["assigned_peer_id"], ["peers.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_hub_batches_job_id", "hub_batches", ["job_id"])
    op.create_index("ix_hub_batches_assigned_peer_id", "hub_batches", ["assigned_peer_id"])
    op.create_index("ix_hub_batches_id", "hub_batches", ["id"])


def downgrade() -> None:
    op.drop_index("ix_hub_batches_id", table_name="hub_batches")
    op.drop_index("ix_hub_batches_assigned_peer_id", table_name="hub_batches")
    op.drop_index("ix_hub_batches_job_id", table_name="hub_batches")
    op.drop_table("hub_batches")
    op.execute("DROP TYPE IF EXISTS hubbatchstatus")

    op.drop_index("ix_hub_jobs_id", table_name="hub_jobs")
    op.drop_index("ix_hub_jobs_owner_user_id", table_name="hub_jobs")
    op.drop_index("ix_hub_jobs_dataset_id", table_name="hub_jobs")
    op.drop_table("hub_jobs")
    op.execute("DROP TYPE IF EXISTS hubjobstatus")
