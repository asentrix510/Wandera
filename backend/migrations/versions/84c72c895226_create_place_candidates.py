"""create_place_candidates

Revision ID: 84c72c895226
Revises: bf1c187515ee
Create Date: 2026-12-23 21:48:00.000000

"""
from typing import Sequence, Union

from alembic import op
import geoalchemy2
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '84c72c895226'
down_revision: Union[str, Sequence[str], None] = 'bf1c187515ee'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'place_candidates',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('place_mention_id', sa.UUID(), nullable=False),
        sa.Column('matched_place_id', sa.UUID(), nullable=True),
        sa.Column('provider', sa.String(length=32), nullable=False),
        sa.Column('provider_place_id', sa.String(length=128), nullable=False),
        sa.Column('display_name', sa.String(length=500), nullable=False),
        sa.Column('formatted_address', sa.Text(), nullable=True),
        sa.Column(
            'location',
            geoalchemy2.types.Geography(
                geometry_type='POINT',
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text='ST_GeogFromText',
                name='geography',
            ),
            nullable=True,
        ),
        sa.Column('match_score', sa.Numeric(precision=4, scale=3), nullable=True),
        sa.Column('score_breakdown', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('is_selected', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('raw_payload', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('match_score IS NULL OR (match_score >= 0 AND match_score <= 1)', name='ck_place_candidates_match_score'),
        sa.ForeignKeyConstraint(['matched_place_id'], ['places.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['place_mention_id'], ['place_mentions.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('place_mention_id', 'provider', 'provider_place_id', name='uq_place_candidates_mention_provider_place_id'),
    )
    op.create_index('idx_place_candidates_location_gist', 'place_candidates', ['location'], unique=False, postgresql_using='gist')
    op.create_index(
        'ix_place_candidates_place_mention_id_match_score_desc',
        'place_candidates',
        ['place_mention_id', sa.literal_column('match_score DESC')],
        unique=False,
    )
    op.create_index('ix_place_candidates_provider_provider_place_id', 'place_candidates', ['provider', 'provider_place_id'], unique=False)
    op.create_index(
        'uq_place_candidates_selected_per_mention',
        'place_candidates',
        ['place_mention_id'],
        unique=True,
        postgresql_where=sa.text('is_selected = true'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('uq_place_candidates_selected_per_mention', table_name='place_candidates', postgresql_where=sa.text('is_selected = true'))
    op.drop_index('ix_place_candidates_provider_provider_place_id', table_name='place_candidates')
    op.drop_index('ix_place_candidates_place_mention_id_match_score_desc', table_name='place_candidates')
    op.drop_index('idx_place_candidates_location_gist', table_name='place_candidates', postgresql_using='gist')
    op.drop_table('place_candidates')
