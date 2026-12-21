"""create_content_ingestion_tables

Revision ID: bf1c187515ee
Revises: 2ea9b40b221e
Create Date: 2026-12-21 21:37:52.176180

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'bf1c187515ee'
down_revision: Union[str, Sequence[str], None] = '2ea9b40b221e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'content_sources',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('user_id', sa.UUID(), nullable=False),
        sa.Column('source_type', sa.String(length=24), nullable=False),
        sa.Column('title', sa.String(length=255), nullable=True),
        sa.Column('raw_text', sa.Text(), nullable=True),
        sa.Column('source_url', sa.Text(), nullable=True),
        sa.Column('storage_key', sa.Text(), nullable=True),
        sa.Column('idempotency_key', sa.String(length=128), nullable=False),
        sa.Column('status', sa.String(length=24), server_default=sa.text("'pending'"), nullable=False),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("source_type IN ('text', 'url', 'file')", name='ck_content_sources_source_type'),
        sa.CheckConstraint("status IN ('pending', 'processing', 'extracted', 'failed')", name='ck_content_sources_status'),
        sa.CheckConstraint(
            "(source_type = 'text' AND raw_text IS NOT NULL AND btrim(raw_text) <> '' "
            "AND source_url IS NULL AND storage_key IS NULL) "
            "OR (source_type = 'url' AND source_url IS NOT NULL AND btrim(source_url) <> '' "
            "AND storage_key IS NULL) "
            "OR (source_type = 'file' AND storage_key IS NOT NULL AND btrim(storage_key) <> '' "
            "AND source_url IS NULL)",
            name='ck_content_sources_payload_integrity',
        ),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'idempotency_key', name='uq_content_sources_user_id_idempotency_key'),
    )
    op.create_index('ix_content_sources_status', 'content_sources', ['status'], unique=False)
    op.create_index(
        'ix_content_sources_user_id_created_at_desc',
        'content_sources',
        ['user_id', sa.literal_column('created_at DESC')],
        unique=False,
    )

    op.create_table(
        'extraction_results',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('content_source_id', sa.UUID(), nullable=False),
        sa.Column('provider', sa.String(length=64), nullable=False),
        sa.Column('model_name', sa.String(length=128), nullable=False),
        sa.Column('prompt_version', sa.String(length=32), nullable=False),
        sa.Column('status', sa.String(length=24), nullable=False),
        sa.Column('raw_response', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('validation_errors', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('latency_ms', sa.Integer(), nullable=True),
        sa.Column('token_usage', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("status IN ('valid', 'partial', 'invalid', 'failed')", name='ck_extraction_results_status'),
        sa.CheckConstraint('latency_ms IS NULL OR latency_ms >= 0', name='ck_extraction_results_latency_ms'),
        sa.ForeignKeyConstraint(['content_source_id'], ['content_sources.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_extraction_results_content_source_id_created_at_desc',
        'extraction_results',
        ['content_source_id', sa.literal_column('created_at DESC')],
        unique=False,
    )
    op.create_index('ix_extraction_results_status', 'extraction_results', ['status'], unique=False)

    op.create_table(
        'place_mentions',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('extraction_result_id', sa.UUID(), nullable=False),
        sa.Column('raw_name', sa.String(length=255), nullable=False),
        sa.Column('normalized_name', sa.String(length=255), nullable=False),
        sa.Column('category_hint', sa.String(length=64), nullable=True),
        sa.Column('location_context', sa.String(length=255), nullable=True),
        sa.Column('evidence_snippet', sa.Text(), nullable=True),
        sa.Column('extraction_confidence', sa.Numeric(precision=4, scale=3), nullable=True),
        sa.Column('resolution_status', sa.String(length=24), server_default=sa.text("'unresolved'"), nullable=False),
        sa.Column('resolved_place_id', sa.UUID(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint(
            'extraction_confidence IS NULL OR (extraction_confidence >= 0 AND extraction_confidence <= 1)',
            name='ck_place_mentions_extraction_confidence',
        ),
        sa.CheckConstraint(
            "resolution_status IN ('unresolved', 'needs_review', 'resolved', 'rejected')",
            name='ck_place_mentions_resolution_status',
        ),
        sa.CheckConstraint(
            "(resolution_status = 'resolved' AND resolved_place_id IS NOT NULL) "
            "OR (resolution_status <> 'resolved' AND resolved_place_id IS NULL)",
            name='ck_place_mentions_resolution_invariant',
        ),
        sa.ForeignKeyConstraint(['extraction_result_id'], ['extraction_results.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['resolved_place_id'], ['places.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_place_mentions_extraction_result_id', 'place_mentions', ['extraction_result_id'], unique=False)
    op.create_index('ix_place_mentions_normalized_name', 'place_mentions', ['normalized_name'], unique=False)
    op.create_index('ix_place_mentions_resolution_status', 'place_mentions', ['resolution_status'], unique=False)
    op.create_index('ix_place_mentions_resolved_place_id', 'place_mentions', ['resolved_place_id'], unique=False)

    op.add_column('user_places', sa.Column('source_mention_id', sa.UUID(), nullable=True))
    op.create_foreign_key(
        'fk_user_places_source_mention_id',
        'user_places',
        'place_mentions',
        ['source_mention_id'],
        ['id'],
        ondelete='SET NULL',
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint('fk_user_places_source_mention_id', 'user_places', type_='foreignkey')
    op.drop_column('user_places', 'source_mention_id')

    op.drop_index('ix_place_mentions_resolved_place_id', table_name='place_mentions')
    op.drop_index('ix_place_mentions_resolution_status', table_name='place_mentions')
    op.drop_index('ix_place_mentions_normalized_name', table_name='place_mentions')
    op.drop_index('ix_place_mentions_extraction_result_id', table_name='place_mentions')
    op.drop_table('place_mentions')

    op.drop_index('ix_extraction_results_status', table_name='extraction_results')
    op.drop_index('ix_extraction_results_content_source_id_created_at_desc', table_name='extraction_results')
    op.drop_table('extraction_results')

    op.drop_index('ix_content_sources_user_id_created_at_desc', table_name='content_sources')
    op.drop_index('ix_content_sources_status', table_name='content_sources')
    op.drop_table('content_sources')
