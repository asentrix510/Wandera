from sqlalchemy import CheckConstraint, DateTime, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.schema import CreateIndex

from app.db.base import Base
from app.db.models import User, UserPreference


def test_models_registered_on_base_metadata() -> None:
    assert {"users", "user_preferences"}.issubset(Base.metadata.tables.keys())


def test_users_table_columns_and_types() -> None:
    table = Base.metadata.tables["users"]
    expected_columns = {
        "id",
        "email",
        "password_hash",
        "display_name",
        "is_active",
        "created_at",
        "updated_at",
    }
    assert set(table.columns.keys()) == expected_columns

    assert [c.name for c in table.primary_key.columns] == ["id"]
    assert isinstance(table.c.id.type, UUID)
    assert table.c.id.type.as_uuid is True

    assert table.c.email.nullable is False
    assert table.c.email.type.length == 320
    assert table.c.password_hash.nullable is False
    assert table.c.display_name.nullable is False
    assert table.c.display_name.type.length == 120
    assert table.c.is_active.nullable is False
    assert table.c.is_active.server_default is not None

    for ts_col in ("created_at", "updated_at"):
        col = table.c[ts_col]
        assert isinstance(col.type, DateTime)
        assert col.type.timezone is True
        assert col.nullable is False
        assert col.server_default is not None


def test_users_email_case_insensitive_unique_index() -> None:
    table = Base.metadata.tables["users"]

    # Ensure there is no ordinary unique constraint on email.
    unique_email_constraints = [
        c
        for c in table.constraints
        if isinstance(c, UniqueConstraint) and [col.name for col in c.columns] == ["email"]
    ]
    assert unique_email_constraints == []

    # Ensure the functional unique index on lower(email) is present.
    indexes = {idx.name: idx for idx in table.indexes}
    assert "uq_users_email_lower" in indexes
    idx = indexes["uq_users_email_lower"]
    assert idx.unique is True

    compiled = str(CreateIndex(idx).compile(dialect=postgresql.dialect()))
    assert "CREATE UNIQUE INDEX uq_users_email_lower ON users (lower(email))" == compiled


def test_user_email_normalization() -> None:
    user = User(
        email="  Alice.Smith@Example.COM  ",
        password_hash="hashed",
        display_name="Alice",
    )
    assert user.email == "alice.smith@example.com"


def test_user_preferences_table_columns_and_constraints() -> None:
    table = Base.metadata.tables["user_preferences"]
    expected_columns = {
        "id",
        "user_id",
        "default_transport_mode",
        "budget_level",
        "distance_unit",
        "timezone",
        "preferred_categories",
        "extra_settings",
        "created_at",
        "updated_at",
    }
    assert set(table.columns.keys()) == expected_columns

    assert [c.name for c in table.primary_key.columns] == ["id"]
    assert isinstance(table.c.id.type, UUID)
    assert isinstance(table.c.user_id.type, UUID)
    assert table.c.user_id.nullable is False

    # Foreign key -> users.id ON DELETE CASCADE
    fks = list(table.c.user_id.foreign_keys)
    assert len(fks) == 1
    assert fks[0].target_fullname == "users.id"
    assert fks[0].ondelete == "CASCADE"

    # One-to-one unique constraint on user_id
    unique_user_id_constraints = [
        c
        for c in table.constraints
        if isinstance(c, UniqueConstraint) and [col.name for col in c.columns] == ["user_id"]
    ]
    assert len(unique_user_id_constraints) == 1

    # CHECK constraint on distance_unit
    check_constraints = {
        c.name: str(c.sqltext)
        for c in table.constraints
        if isinstance(c, CheckConstraint)
    }
    assert "ck_user_preferences_distance_unit" in check_constraints
    assert "distance_unit IN ('km', 'mi')" in check_constraints["ck_user_preferences_distance_unit"]

    # Nullability, types, and defaults
    assert table.c.default_transport_mode.nullable is True
    assert table.c.budget_level.nullable is True
    assert table.c.distance_unit.nullable is False
    assert table.c.distance_unit.server_default is not None
    assert table.c.timezone.nullable is False
    assert table.c.timezone.server_default is not None

    assert isinstance(table.c.preferred_categories.type, JSONB)
    assert table.c.preferred_categories.nullable is False
    assert table.c.preferred_categories.server_default is not None

    assert isinstance(table.c.extra_settings.type, JSONB)
    assert table.c.extra_settings.nullable is False
    assert table.c.extra_settings.server_default is not None

    for ts_col in ("created_at", "updated_at"):
        col = table.c[ts_col]
        assert isinstance(col.type, DateTime)
        assert col.type.timezone is True
        assert col.nullable is False
        assert col.server_default is not None


def test_user_preference_relationship_is_one_to_one() -> None:
    pref_rel = User.__mapper__.relationships["preferences"]
    user_rel = UserPreference.__mapper__.relationships["user"]

    assert pref_rel.uselist is False
    assert pref_rel.back_populates == "user"
    assert user_rel.back_populates == "preferences"
    assert pref_rel.mapper.class_ is UserPreference
    assert user_rel.mapper.class_ is User
