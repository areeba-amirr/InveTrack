import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, MetaData, func, true
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column

from app.core.config import DB_SCHEMA

# Deterministic constraint names so Alembic autogenerate produces stable migrations.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    # Every table is created in the private `invtrack` schema (ADR-013).
    metadata = MetaData(schema=DB_SCHEMA, naming_convention=NAMING_CONVENTION)


def fk(target: str, **kw: object) -> ForeignKey:
    """Schema-qualified foreign key with RESTRICT as the safe default."""
    kw.setdefault("ondelete", "RESTRICT")
    return ForeignKey(f"{DB_SCHEMA}.{target}", **kw)  # type: ignore[arg-type]


class UUIDPrimaryKeyMixin:
    """UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise."""

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class AuditedMixin(TimestampMixin):
    """Master-data columns: timestamps, who created/updated, active flag, optimistic version."""

    is_active: Mapped[bool] = mapped_column(Boolean, server_default=true(), nullable=False)
    version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)

    @declared_attr
    def created_by(cls) -> Mapped[uuid.UUID | None]:
        return mapped_column(UUID(as_uuid=True), fk("users.id"), nullable=True)

    @declared_attr
    def updated_by(cls) -> Mapped[uuid.UUID | None]:
        return mapped_column(UUID(as_uuid=True), fk("users.id"), nullable=True)
