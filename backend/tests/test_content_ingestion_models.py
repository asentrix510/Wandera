from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Integer,
    Numeric,
    UniqueConstraint,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import configure_mappers
from sqlalchemy.schema import CreateIndex

from app.db.base import Base
from app.db.models import (
    ContentSource,
    ExtractionResult,
    Place,
    PlaceMention,
    User,
    UserPlace,
)


def test_content_ingestion_models_registered_and_mappers_configure() -> None:
    assert {"content_sources", "extraction_results", "place_mentions"}.issubset(
        Base.metadata.tables.keys()
    )
    configure_mappers()


def test_content_sources_table_constraints_and_indexes() -> None:
    table = Base.metadata.tables["content_sources"]
    assert set(table.columns.keys()) == {
        "id",
        "user_id",
        "source_type",
        "title",
        "raw_text",
        "source_url",
        "storage_key",
        "idempotency_key",
        "status",
        "error_message",
        "metadata",
        "created_at",
        "updated_at",
    }

    assert [c.name for c in table.primary_key.columns] == ["id"]
    assert isinstance(table.c.id.type, UUID)
    assert isinstance(table.c.user_id.type, UUID)
    assert table.c.user_id.nullable is False
    assert table.c.source_type.nullable is False
    assert table.c.source_type.type.length == 24
    assert table.c.title.nullable is True
    assert table.c.raw_text.nullable is True
    assert table.c.source_url.nullable is True
    assert table.c.storage_key.nullable is True
    assert table.c.idempotency_key.nullable is False
    assert table.c.idempotency_key.type.length == 128
    assert table.c.status.nullable is False
    assert table.c.status.server_default is not None
    assert table.c.error_message.nullable is True
    assert isinstance(table.c.metadata.type, JSONB)
    assert table.c.metadata.nullable is False
    assert table.c.metadata.server_default is not None

    for ts_col in ("created_at", "updated_at"):
        col = table.c[ts_col]
        assert isinstance(col.type, DateTime)
        assert col.type.timezone is True
        assert col.nullable is False
        assert col.server_default is not None

    # FK -> users.id ON DELETE CASCADE
    user_fks = list(table.c.user_id.foreign_keys)
    assert len(user_fks) == 1
    assert user_fks[0].target_fullname == "users.id"
    assert user_fks[0].ondelete == "CASCADE"

    # Unique (user_id, idempotency_key)
    unique_col_sets = {
        tuple(col.name for col in c.columns)
        for c in table.constraints
        if isinstance(c, UniqueConstraint)
    }
    assert ("user_id", "idempotency_key") in unique_col_sets

    # CHECK constraints including strict payload integrity
    checks = {
        c.name: str(c.sqltext)
        for c in table.constraints
        if isinstance(c, CheckConstraint)
    }
    assert "ck_content_sources_source_type" in checks
    assert "ck_content_sources_status" in checks
    assert "ck_content_sources_payload_integrity" in checks
    payload_check = checks["ck_content_sources_payload_integrity"]
    assert "source_type = 'text'" in payload_check
    assert "source_url IS NULL AND storage_key IS NULL" in payload_check
    assert "source_type = 'url'" in payload_check
    assert "source_type = 'file'" in payload_check

    # Indexes
    indexes = {idx.name: idx for idx in table.indexes}
    assert set(indexes.keys()) == {
        "ix_content_sources_user_id_created_at_desc",
        "ix_content_sources_status",
    }
    desc_sql = str(
        CreateIndex(indexes["ix_content_sources_user_id_created_at_desc"]).compile(
            dialect=postgresql.dialect()
        )
    )
    assert "created_at DESC" in desc_sql

    # Relationships
    assert ContentSource.__mapper__.relationships["user"].mapper.class_ is User
    assert User.__mapper__.relationships["content_sources"].back_populates == "user"
    assert (
        ContentSource.__mapper__.relationships["extraction_results"].back_populates
        == "content_source"
    )


def test_extraction_results_table_constraints_and_indexes() -> None:
    table = Base.metadata.tables["extraction_results"]
    assert set(table.columns.keys()) == {
        "id",
        "content_source_id",
        "provider",
        "model_name",
        "prompt_version",
        "status",
        "raw_response",
        "validation_errors",
        "latency_ms",
        "token_usage",
        "created_at",
    }

    assert [c.name for c in table.primary_key.columns] == ["id"]
    assert isinstance(table.c.id.type, UUID)
    assert isinstance(table.c.content_source_id.type, UUID)
    assert table.c.content_source_id.nullable is False
    assert table.c.provider.nullable is False
    assert table.c.provider.type.length == 64
    assert table.c.model_name.nullable is False
    assert table.c.model_name.type.length == 128
    assert table.c.prompt_version.nullable is False
    assert table.c.prompt_version.type.length == 32
    assert table.c.status.nullable is False
    assert isinstance(table.c.raw_response.type, JSONB)
    assert table.c.raw_response.nullable is True
    assert isinstance(table.c.validation_errors.type, JSONB)
    assert table.c.validation_errors.nullable is False
    assert table.c.validation_errors.server_default is not None
    assert isinstance(table.c.latency_ms.type, Integer)
    assert table.c.latency_ms.nullable is True
    assert isinstance(table.c.token_usage.type, JSONB)
    assert table.c.token_usage.nullable is False
    assert table.c.token_usage.server_default is not None
    assert isinstance(table.c.created_at.type, DateTime)
    assert table.c.created_at.type.timezone is True
    assert table.c.created_at.nullable is False

    # FK -> content_sources.id ON DELETE CASCADE
    src_fks = list(table.c.content_source_id.foreign_keys)
    assert len(src_fks) == 1
    assert src_fks[0].target_fullname == "content_sources.id"
    assert src_fks[0].ondelete == "CASCADE"

    checks = {
        c.name: str(c.sqltext)
        for c in table.constraints
        if isinstance(c, CheckConstraint)
    }
    assert "ck_extraction_results_status" in checks
    assert "ck_extraction_results_latency_ms" in checks

    indexes = {idx.name: idx for idx in table.indexes}
    assert set(indexes.keys()) == {
        "ix_extraction_results_content_source_id_created_at_desc",
        "ix_extraction_results_status",
    }

    assert (
        ExtractionResult.__mapper__.relationships["content_source"].mapper.class_
        is ContentSource
    )
    assert (
        ExtractionResult.__mapper__.relationships["place_mentions"].back_populates
        == "extraction_result"
    )


def test_place_mentions_table_and_resolution_invariant() -> None:
    table = Base.metadata.tables["place_mentions"]
    assert set(table.columns.keys()) == {
        "id",
        "extraction_result_id",
        "raw_name",
        "normalized_name",
        "category_hint",
        "location_context",
        "evidence_snippet",
        "extraction_confidence",
        "resolution_status",
        "resolved_place_id",
        "created_at",
        "updated_at",
    }

    assert [c.name for c in table.primary_key.columns] == ["id"]
    assert isinstance(table.c.id.type, UUID)
    assert isinstance(table.c.extraction_result_id.type, UUID)
    assert table.c.extraction_result_id.nullable is False
    assert table.c.raw_name.nullable is False
    assert table.c.raw_name.type.length == 255
    assert table.c.normalized_name.nullable is False
    assert table.c.normalized_name.type.length == 255
    assert table.c.category_hint.nullable is True
    assert table.c.location_context.nullable is True
    assert table.c.evidence_snippet.nullable is True
    assert isinstance(table.c.extraction_confidence.type, Numeric)
    assert table.c.extraction_confidence.type.precision == 4
    assert table.c.extraction_confidence.type.scale == 3
    assert table.c.extraction_confidence.nullable is True
    assert table.c.resolution_status.nullable is False
    assert table.c.resolution_status.server_default is not None
    assert isinstance(table.c.resolved_place_id.type, UUID)
    assert table.c.resolved_place_id.nullable is True

    # FKs
    ext_fks = list(table.c.extraction_result_id.foreign_keys)
    assert len(ext_fks) == 1
    assert ext_fks[0].target_fullname == "extraction_results.id"
    assert ext_fks[0].ondelete == "CASCADE"

    place_fks = list(table.c.resolved_place_id.foreign_keys)
    assert len(place_fks) == 1
    assert place_fks[0].target_fullname == "places.id"
    assert place_fks[0].ondelete == "RESTRICT"

    # CHECK constraints including if-and-only-if resolution invariant
    checks = {
        c.name: str(c.sqltext)
        for c in table.constraints
        if isinstance(c, CheckConstraint)
    }
    assert "ck_place_mentions_extraction_confidence" in checks
    assert "ck_place_mentions_resolution_status" in checks
    assert "ck_place_mentions_resolution_invariant" in checks
    inv = checks["ck_place_mentions_resolution_invariant"]
    assert "resolution_status = 'resolved' AND resolved_place_id IS NOT NULL" in inv
    assert "resolution_status <> 'resolved' AND resolved_place_id IS NULL" in inv

    # Indexes
    indexes = {idx.name: idx for idx in table.indexes}
    assert set(indexes.keys()) == {
        "ix_place_mentions_extraction_result_id",
        "ix_place_mentions_resolution_status",
        "ix_place_mentions_resolved_place_id",
        "ix_place_mentions_normalized_name",
    }

    # Relationships
    assert (
        PlaceMention.__mapper__.relationships["extraction_result"].mapper.class_
        is ExtractionResult
    )
    assert PlaceMention.__mapper__.relationships["resolved_place"].mapper.class_ is Place
    assert (
        Place.__mapper__.relationships["resolved_mentions"].back_populates
        == "resolved_place"
    )


def test_user_place_source_mention_fk_nullable() -> None:
    table = Base.metadata.tables["user_places"]
    col = table.c.source_mention_id
    assert isinstance(col.type, UUID)
    assert col.nullable is True

    fks = list(col.foreign_keys)
    assert len(fks) == 1
    assert fks[0].target_fullname == "place_mentions.id"
    assert fks[0].ondelete == "SET NULL"

    assert (
        UserPlace.__mapper__.relationships["source_mention"].mapper.class_
        is PlaceMention
    )
    assert (
        PlaceMention.__mapper__.relationships["saved_user_places"].back_populates
        == "source_mention"
    )
