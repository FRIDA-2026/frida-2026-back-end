"""create certificates table

Revision ID: 8b9a12c4d9e0
Revises: 853f85d35f82
Create Date: 2026-07-14 13:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8b9a12c4d9e0'
down_revision: Union[str, Sequence[str], None] = '853f85d35f82'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: create certificates table and its required enums."""
    bind = op.get_bind()
    
    if bind.dialect.name == "postgresql":
        op.execute("DROP TYPE IF EXISTS certificatetype CASCADE;")
        op.execute("DROP TYPE IF EXISTS certificatestatus CASCADE;")

    op.create_table(
        'certificates',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('dataset_id', sa.Integer(), nullable=True),
        sa.Column('dataset_name', sa.String(length=255), nullable=False),
        sa.Column(
            'certificate_type',
            sa.Enum('anonymization', 'deletion', name='certificatetype'),
            nullable=False
        ),
        sa.Column('algorithm', sa.String(length=100), nullable=True),
        sa.Column(
            'execution_timestamp',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False
        ),
        sa.Column(
            'status',
            sa.Enum('pending', 'processing', 'completed', 'failure', name='certificatestatus'),
            nullable=False
        ),
        sa.Column('hash_sha256', sa.String(length=255), nullable=False),
        sa.Column('certificate_identifier', sa.String(length=255), nullable=False),
        sa.Column('pdf_path', sa.String(length=512), nullable=True),
        sa.Column('owner_user_id', sa.Integer(), nullable=False),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False
        ),
        sa.Column(
            'updated_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False
        ),
        sa.ForeignKeyConstraint(['dataset_id'], ['datasets.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['owner_user_id'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('certificate_identifier')
    )
    
    op.create_index(op.f('ix_certificates_id'), 'certificates', ['id'], unique=False)
    op.create_index(op.f('ix_certificates_dataset_id'), 'certificates', ['dataset_id'], unique=False)
    op.create_index(op.f('ix_certificates_owner_user_id'), 'certificates', ['owner_user_id'], unique=False)
    op.create_index(op.f('ix_certificates_certificate_type'), 'certificates', ['certificate_type'], unique=False)


def downgrade() -> None:
    """Downgrade schema: drop certificates table and its enum types."""
    op.drop_index(op.f('ix_certificates_certificate_type'), table_name='certificates')
    op.drop_index(op.f('ix_certificates_owner_user_id'), table_name='certificates')
    op.drop_index(op.f('ix_certificates_dataset_id'), table_name='certificates')
    op.drop_index(op.f('ix_certificates_id'), table_name='certificates')
    op.drop_table('certificates')

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP TYPE IF EXISTS certificatetype CASCADE;")
        op.execute("DROP TYPE IF EXISTS certificatestatus CASCADE;")
