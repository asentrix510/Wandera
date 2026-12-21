from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Integer,
    SmallInteger,
    UniqueConstraint,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import configure_mappers
from sqlalchemy.schema import CreateIndex

from app.db.base import Base
from app.db.models import Collection, CollectionPlace, Place, User, UserPlace


def test_personal_knowledge_models_registered_and_mappers_configure() -> None:
    assert {"user_places", "collections", "collection_places"}.issubset(
        Base.metadata.tables.keys()
    )
    configure_mappers()


def test_user_places_table_columns_constraints_and_indexes() -> None:
    table = Base.metadata.tables["user_places"]
    assert set(table.columns.keys()) == {
        "id",
        "user_id",
        "place_id",
        "source_mention_id",
        "personal_notes",
        "is_visited",
        "visited_at",
        "personal_rating",
        "created_at",
        "updated_at",
    }
    assert table.c.source_mention_id.nullable is True

    assert [c.name for c in table.primary_key.columns] == ["id"]
    assert isinstance(table.c.id.type, UUID)
    assert isinstance(table.c.user_id.type, UUID)
    assert isinstance(table.c.place_id.type, UUID)
    assert table.c.user_id.nullable is False
    assert table.c.place_id.nullable is False
    assert table.c.personal_notes.nullable is True
    assert isinstance(table.c.is_visited.type, Boolean)
    assert table.c.is_visited.nullable is False
    assert table.c.is_visited.server_default is not None
    assert isinstance(table.c.visited_at.type, DateTime)
    assert table.c.visited_at.type.timezone is True
    assert table.c.visited_at.nullable is True
    assert isinstance(table.c.personal_rating.type, SmallInteger)
    assert table.c.personal_rating.nullable is True

    for ts_col in ("created_at", "updated_at"):
        col = table.c[ts_col]
        assert isinstance(col.type, DateTime)
        assert col.type.timezone is True
        assert col.nullable is False
        assert col.server_default is not None

    # Foreign keys and ON DELETE behavior
    user_fks = list(table.c.user_id.foreign_keys)
    assert len(user_fks) == 1
    assert user_fks[0].target_fullname == "users.id"
    assert user_fks[0].ondelete == "CASCADE"

    place_fks = list(table.c.place_id.foreign_keys)
    assert len(place_fks) == 1
    assert place_fks[0].target_fullname == "places.id"
    assert place_fks[0].ondelete == "RESTRICT"

    # Unique constraints: (user_id, place_id) and (id, user_id)
    unique_col_sets = {
        tuple(col.name for col in c.columns)
        for c in table.constraints
        if isinstance(c, UniqueConstraint)
    }
    assert ("user_id", "place_id") in unique_col_sets
    assert ("id", "user_id") in unique_col_sets

    # CHECK constraint on personal_rating
    checks = {
        c.name: str(c.sqltext)
        for c in table.constraints
        if isinstance(c, CheckConstraint)
    }
    assert "ck_user_places_personal_rating" in checks
    assert "personal_rating BETWEEN 1 AND 5" in checks["ck_user_places_personal_rating"]

    # Indexes
    indexes = {idx.name: idx for idx in table.indexes}
    assert set(indexes.keys()) == {
        "ix_user_places_user_id_created_at_desc",
        "ix_user_places_user_id_is_visited",
        "ix_user_places_place_id",
    }
    desc_sql = str(
        CreateIndex(indexes["ix_user_places_user_id_created_at_desc"]).compile(
            dialect=postgresql.dialect()
        )
    )
    assert "created_at DESC" in desc_sql

    # Relationships
    assert UserPlace.__mapper__.relationships["user"].mapper.class_ is User
    assert UserPlace.__mapper__.relationships["place"].mapper.class_ is Place
    assert User.__mapper__.relationships["saved_places"].back_populates == "user"
    assert Place.__mapper__.relationships["saved_by"].back_populates == "place"


def test_collections_table_columns_constraints_and_indexes() -> None:
    table = Base.metadata.tables["collections"]
    assert set(table.columns.keys()) == {
        "id",
        "user_id",
        "name",
        "description",
        "created_at",
        "updated_at",
    }

    assert [c.name for c in table.primary_key.columns] == ["id"]
    assert isinstance(table.c.id.type, UUID)
    assert isinstance(table.c.user_id.type, UUID)
    assert table.c.user_id.nullable is False
    assert table.c.name.nullable is False
    assert table.c.name.type.length == 120
    assert table.c.description.nullable is True

    for ts_col in ("created_at", "updated_at"):
        col = table.c[ts_col]
        assert isinstance(col.type, DateTime)
        assert col.type.timezone is True
        assert col.nullable is False
        assert col.server_default is not None

    # User FK -> users.id ON DELETE CASCADE
    user_fks = list(table.c.user_id.foreign_keys)
    assert len(user_fks) == 1
    assert user_fks[0].target_fullname == "users.id"
    assert user_fks[0].ondelete == "CASCADE"

    # Unique constraints: (user_id, name) and (id, user_id)
    unique_col_sets = {
        tuple(col.name for col in c.columns)
        for c in table.constraints
        if isinstance(c, UniqueConstraint)
    }
    assert ("user_id", "name") in unique_col_sets
    assert ("id", "user_id") in unique_col_sets

    # Index on (user_id, created_at DESC)
    indexes = {idx.name: idx for idx in table.indexes}
    assert set(indexes.keys()) == {"ix_collections_user_id_created_at_desc"}
    desc_sql = str(
        CreateIndex(indexes["ix_collections_user_id_created_at_desc"]).compile(
            dialect=postgresql.dialect()
        )
    )
    assert "created_at DESC" in desc_sql

    # Relationships
    assert Collection.__mapper__.relationships["user"].mapper.class_ is User
    assert User.__mapper__.relationships["collections"].back_populates == "user"
    assert (
        Collection.__mapper__.relationships["collection_links"].back_populates
        == "collection"
    )


def test_collection_places_composite_pk_and_ownership_fks() -> None:
    table = Base.metadata.tables["collection_places"]
    assert set(table.columns.keys()) == {
        "collection_id",
        "user_place_id",
        "user_id",
        "position",
        "created_at",
    }

    # Composite PK (collection_id, user_place_id)
    assert [c.name for c in table.primary_key.columns] == [
        "collection_id",
        "user_place_id",
    ]
    assert isinstance(table.c.collection_id.type, UUID)
    assert isinstance(table.c.user_place_id.type, UUID)
    assert isinstance(table.c.user_id.type, UUID)
    assert table.c.user_id.nullable is False
    assert isinstance(table.c.position.type, Integer)
    assert table.c.position.nullable is True
    assert isinstance(table.c.created_at.type, DateTime)
    assert table.c.created_at.type.timezone is True
    assert table.c.created_at.nullable is False
    assert table.c.created_at.server_default is not None

    # Exactly two composite foreign keys, both including user_id and ON DELETE CASCADE
    fk_constraints = [
        c for c in table.constraints if isinstance(c, ForeignKeyConstraint)
    ]
    assert len(fk_constraints) == 2

    fk_map = {
        fk.name: (
            tuple(col.name for col in fk.columns),
            tuple(elem.target_fullname for elem in fk.elements),
            fk.ondelete,
        )
        for fk in fk_constraints
    }
    assert fk_map["fk_collection_places_collection_owner"] == (
        ("collection_id", "user_id"),
        ("collections.id", "collections.user_id"),
        "CASCADE",
    )
    assert fk_map["fk_collection_places_user_place_owner"] == (
        ("user_place_id", "user_id"),
        ("user_places.id", "user_places.user_id"),
        "CASCADE",
    )

    # Indexes on (user_place_id) and (user_id)
    indexes = {idx.name: idx for idx in table.indexes}
    assert set(indexes.keys()) == {
        "ix_collection_places_user_place_id",
        "ix_collection_places_user_id",
    }

    # Relationships wired unambiguously
    assert CollectionPlace.__mapper__.relationships["collection"].mapper.class_ is Collection
    assert CollectionPlace.__mapper__.relationships["user_place"].mapper.class_ is UserPlace
