from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from app.core.config import settings
from app.db.base import Base
import app.db.models  # noqa: F401 - register ORM models on Base.metadata

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Shared SQLAlchemy 2.x DeclarativeBase metadata for 'autogenerate' support.
# Future ORM models should be imported here (or via a central models module).
target_metadata = Base.metadata

# PostGIS / TIGER / Topology system objects managed by database extensions.
EXCLUDED_SCHEMAS = {"tiger", "tiger_data", "topology"}
EXCLUDED_TABLES = {"spatial_ref_sys"}


def include_object(
    object_: object,
    name: str | None,
    type_: str,
    reflected: bool,
    compare_to: object | None,
) -> bool:
    """Ignore PostGIS/TIGER/Topology system tables during autogenerate."""
    schema = getattr(object_, "schema", None)
    if schema in EXCLUDED_SCHEMAS:
        return False
    if type_ == "table" and name in EXCLUDED_TABLES:
        return False
    return True


def _get_database_url() -> str:
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is not configured.")
    return settings.database_url


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.
    """
    url = _get_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        include_object=include_object,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    Creates a temporary Engine with NullPool so migration connections
    are not pooled or tied to the application's runtime engine/session.
    Restricts search_path to public so extension schemas (tiger, topology)
    are not reflected as dropped application tables during autogenerate.
    """
    connectable = create_engine(
        _get_database_url(),
        poolclass=pool.NullPool,
        connect_args={"options": "-csearch_path=public"},
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            include_object=include_object,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
