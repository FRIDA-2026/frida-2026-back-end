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
        op.execute("DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'certificatetype') THEN CREATE TYPE certificatetype AS ENUM ('ANONYMIZATION', 'DELETION'); END IF; END $$;")
        op.execute("DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'certificatestatus') THEN CREATE TYPE certificatestatus AS ENUM ('PENDING', 'PROCESSING', 'COMPLETED', 'FAILURE'); END IF; END $$;")
        
        from sqlalchemy.dialects.postgresql import ENUM as PG_ENUM
        cert_type_col = PG_ENUM('ANONYMIZATION', 'DELETION', name='certificatetype', create_type=False)
        status_col = PG_ENUM('PENDING', 'PROCESSING', 'COMPLETED', 'FAILURE', name='certificatestatus', create_type=False)
    else:
        cert_type_col = sa.Enum('ANONYMIZATION', 'DELETION', name='certificatetype')
        status_col = sa.Enum('PENDING', 'PROCESSING', 'COMPLETED', 'FAILURE', name='certificatestatus')

    op.create_table(
        'certificates',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('dataset_id', sa.Integer(), nullable=True),
        sa.Column('dataset_name', sa.String(length=255), nullable=False),
        sa.Column('certificate_type', cert_type_col, nullable=False),
        sa.Column('algorithm', sa.String(length=100), nullable=True),
        sa.Column(
            'execution_timestamp',
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False
        ),
        sa.Column('status', status_col, nullable=False, server_default="COMPLETED"),
        sa.Column('hash_sha256', sa.String(length=64), nullable=False),
        sa.Column('certificate_identifier', sa.String(length=255), nullable=False),
        sa.Column('pdf_path', sa.String(length=512), nullable=True),
        sa.Column('owner_user_id', sa.Integer(), nullable=False),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False
        ),
        sa.Column(
            'updated_at',
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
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
