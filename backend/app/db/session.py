from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import DB_SCHEMA, get_settings


class DatabaseNotConfiguredError(RuntimeError):
    pass


@event.listens_for(Session, "after_commit")
@event.listens_for(Session, "after_soft_rollback")
def _clear_read_caches(session: Session, *_: object) -> None:
    """Per-session read caches (e.g. user display names) never outlive a transaction."""
    session.info.pop("user_refs", None)


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    if not settings.database_configured:
        raise DatabaseNotConfiguredError(
            "DATABASE_URL is not configured (see backend/.env.example)"
        )
    return create_engine(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        connect_args={
            "connect_timeout": settings.db_connect_timeout_seconds,
            # Disable server-side prepared statements: safe behind PgBouncer-style poolers.
            "prepare_threshold": None,
            # Resolve unqualified names to our schema first.
            "options": f"-c search_path={DB_SCHEMA},public -c timezone=UTC",
        },
    )


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request. Services own commit boundaries."""
    session = get_sessionmaker()()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
