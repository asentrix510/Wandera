from geoalchemy2 import Geography
from sqlalchemy import CHAR, CheckConstraint, DateTime, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.schema import CreateIndex

from app.db.base import Base
from app.db.models import Place, PlaceCategory


def test_place_models_registered_on_base_metadata() -> None:
    assert {"users", "user_preferences", "place_categories", "places"}.issubset(
        Base.metadata.tables.keys()
    )


def test_place_categories_table_and_relationships() -> None:
    table = Base.metadata.tables["place_categories"]
    assert set(table.columns.keys()) == {
        "id",
        "slug",
        "name",
        "parent_category_id",
        "created_at",
        "updated_at",
    }

    assert [c.name for c in table.primary_key.columns] == ["id"]
    assert isinstance(table.c.id.type, UUID)
    assert table.c.slug.nullable is False
    assert table.c.slug.type.length == 64
    assert table.c.name.nullable is False
    assert table.c.name.type.length == 100
    assert table.c.parent_category_id.nullable is True

    # Self-referencing FK -> place_categories.id ON DELETE SET NULL
    fks = list(table.c.parent_category_id.foreign_keys)
    assert len(fks) == 1
    assert fks[0].target_fullname == "place_categories.id"
    assert fks[0].ondelete == "SET NULL"

    # Unique constraint on slug
    unique_slug = [
        c
        for c in table.constraints
        if isinstance(c, UniqueConstraint) and [col.name for col in c.columns] == ["slug"]
    ]
    assert len(unique_slug) == 1

    # Index on parent_category_id
    indexes = {idx.name: idx for idx in table.indexes}
    assert "ix_place_categories_parent_category_id" in indexes

    # Timestamps
    for ts_col in ("created_at", "updated_at"):
        col = table.c[ts_col]
        assert isinstance(col.type, DateTime)
        assert col.type.timezone is True
        assert col.nullable is False
        assert col.server_default is not None

    # Self-referencing relationships wired unambiguously
    parent_rel = PlaceCategory.__mapper__.relationships["parent"]
    children_rel = PlaceCategory.__mapper__.relationships["children"]
    places_rel = PlaceCategory.__mapper__.relationships["places"]
    assert parent_rel.uselist is False
    assert children_rel.uselist is True
    assert parent_rel.back_populates == "children"
    assert children_rel.back_populates == "parent"
    assert places_rel.back_populates == "category"


def test_places_table_columns_types_and_constraints() -> None:
    table = Base.metadata.tables["places"]
    assert set(table.columns.keys()) == {
        "id",
        "provider",
        "provider_place_id",
        "name",
        "category_id",
        "location",
        "formatted_address",
        "city",
        "region",
        "country_code",
        "opening_hours",
        "external_metadata",
        "verification_status",
        "verified_at",
        "last_refreshed_at",
        "created_at",
        "updated_at",
    }

    assert [c.name for c in table.primary_key.columns] == ["id"]
    assert isinstance(table.c.id.type, UUID)
    assert table.c.provider.nullable is False
    assert table.c.provider.type.length == 32
    assert table.c.provider_place_id.nullable is False
    assert table.c.provider_place_id.type.length == 128
    assert table.c.name.nullable is False
    assert table.c.name.type.length == 255
    assert table.c.category_id.nullable is True

    # PostGIS Geography(Point, 4326) NOT NULL, no auto duplicate spatial index
    assert isinstance(table.c.location.type, Geography)
    assert table.c.location.type.geometry_type == "POINT"
    assert table.c.location.type.srid == 4326
    assert table.c.location.type.spatial_index is False
    assert table.c.location.nullable is False

    # Optional address/geo fields
    assert table.c.formatted_address.nullable is True
    assert table.c.city.nullable is True
    assert table.c.city.type.length == 120
    assert table.c.region.nullable is True
    assert table.c.region.type.length == 120
    assert isinstance(table.c.country_code.type, CHAR)
    assert table.c.country_code.type.length == 2
    assert table.c.country_code.nullable is True

    # JSONB fields
    assert isinstance(table.c.opening_hours.type, JSONB)
    assert table.c.opening_hours.nullable is True
    assert isinstance(table.c.external_metadata.type, JSONB)
    assert table.c.external_metadata.nullable is False
    assert table.c.external_metadata.server_default is not None

    # Verification status + timestamps
    assert table.c.verification_status.nullable is False
    assert table.c.verification_status.server_default is not None
    assert isinstance(table.c.verified_at.type, DateTime)
    assert table.c.verified_at.type.timezone is True
    assert table.c.verified_at.nullable is False
    assert isinstance(table.c.last_refreshed_at.type, DateTime)
    assert table.c.last_refreshed_at.type.timezone is True
    assert table.c.last_refreshed_at.nullable is True

    # FK -> place_categories.id ON DELETE SET NULL
    fks = list(table.c.category_id.foreign_keys)
    assert len(fks) == 1
    assert fks[0].target_fullname == "place_categories.id"
    assert fks[0].ondelete == "SET NULL"

    # Unique (provider, provider_place_id)
    unique_provider = [
        c
        for c in table.constraints
        if isinstance(c, UniqueConstraint)
        and [col.name for col in c.columns] == ["provider", "provider_place_id"]
    ]
    assert len(unique_provider) == 1

    # CHECK verification_status
    checks = {
        c.name: str(c.sqltext)
        for c in table.constraints
        if isinstance(c, CheckConstraint)
    }
    assert "ck_places_verification_status" in checks
    assert (
        "verification_status IN ('verified', 'deprecated')"
        in checks["ck_places_verification_status"]
    )

    # Indexes (and exactly one GiST spatial index on location)
    indexes = {idx.name: idx for idx in table.indexes}
    assert set(indexes.keys()) == {
        "idx_places_location_gist",
        "ix_places_country_code_city",
        "ix_places_category_id",
    }
    gist_sql = str(
        CreateIndex(indexes["idx_places_location_gist"]).compile(
            dialect=postgresql.dialect()
        )
    )
    assert "USING gist (location)" in gist_sql

    # Relationship to PlaceCategory
    cat_rel = Place.__mapper__.relationships["category"]
    assert cat_rel.uselist is False
    assert cat_rel.back_populates == "places"
