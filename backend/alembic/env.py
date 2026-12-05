from logging.config import fileConfig

from sqlalchemy import create_engine, pool, text

from alembic import context
from app.core.config import DB_SCHEMA, get_settings
from app.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

# Used ONLY to pick the SQL dialect when rendering migrations as SQL (`alembic upgrade head --sql`).
# No connection is ever made with it.
_OFFLINE_DIALECT_URL = "postgresql+psycopg://"


def _include_object(obj: object, name: str | None, type_: str, *args: object) -> bool:
    # Only manage our own schema; ignore Supabase-managed schemas (auth, storage, ...).
    if type_ == "table":
        return getattr(obj, "schema", None) == DB_SCHEMA
    return True


def _common_options() -> dict[str, object]:
    return {
        "target_metadata": target_metadata,
        "version_table_schema": DB_SCHEMA,
        "include_schemas": True,
        "include_object": _include_object,
        "compare_type": True,
    }


def run_migrations_offline() -> None:
    url = get_settings().effective_migration_url or _OFFLINE_DIALECT_URL
    context.configure(url=url, literal_binds=True, **_common_options())  # type: ignore[arg-type]
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # An explicit URL on the Alembic config (used by the test suite) wins over settings.
    url = config.get_main_option("sqlalchemy.url") or get_settings().effective_migration_url
    if not url:
        raise RuntimeError("Set MIGRATION_DATABASE_URL or DATABASE_URL in backend/.env")
    # search_path is pinned at connect time (not via SET): SQLAlchemy caches the default schema
    # on first connect, and if the DB user is named like our schema, Postgres' default
    # ("$user", public) would make reflection treat invtrack tables as schema-less.
    engine = create_engine(
        url,
        poolclass=pool.NullPool,
        connect_args={"connect_timeout": 10, "options": "-c search_path=public"},
    )
    with engine.connect() as connection:
        # The version table lives in our schema, so the schema must exist before Alembic
        # creates it. Idempotent; the baseline migration owns the schema's privileges.
        connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {DB_SCHEMA}"))
        connection.commit()
        context.configure(connection=connection, **_common_options())  # type: ignore[arg-type]
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
