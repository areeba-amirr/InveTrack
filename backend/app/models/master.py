"""Product and partner master data."""

import uuid
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, Index, Integer, Numeric, String, Text, text, true
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import AuditedMixin, Base, UUIDPrimaryKeyMixin, fk

CODE_CHECK = "code ~ '^[A-Z0-9][A-Z0-9_-]{0,31}$'"


class ProductCategory(UUIDPrimaryKeyMixin, AuditedMixin, Base):
    __tablename__ = "product_categories"
    __table_args__ = (CheckConstraint(CODE_CHECK, name="code_format"),)

    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)


class CrateType(UUIDPrimaryKeyMixin, AuditedMixin, Base):
    """Tare = empty-crate weight for THIS crate type. Actual tare is still weighed at GRN."""

    __tablename__ = "crate_types"
    __table_args__ = (
        CheckConstraint(CODE_CHECK, name="code_format"),
        CheckConstraint("tare_weight_kg > 0 AND tare_weight_kg < 1000", name="tare_weight_range"),
    )

    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    tare_weight_kg: Mapped[Decimal] = mapped_column(Numeric(8, 3), nullable=False)


class Product(UUIDPrimaryKeyMixin, AuditedMixin, Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("sku ~ '^[A-Z0-9][A-Z0-9_-]{0,31}$'", name="sku_format"),
        CheckConstraint("track_crates OR track_weight", name="tracks_at_least_one_unit"),
    )

    sku: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("product_categories.id"), index=True
    )
    #: Default tracking units. Crates and kg are always independent measured quantities.
    track_crates: Mapped[bool] = mapped_column(Boolean, server_default=true(), nullable=False)
    track_weight: Mapped[bool] = mapped_column(Boolean, server_default=true(), nullable=False)
    default_crate_type_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("crate_types.id")
    )

    category: Mapped[ProductCategory | None] = relationship(lazy="joined")
    default_crate_type: Mapped[CrateType | None] = relationship(lazy="joined")


class ProductGrade(UUIDPrimaryKeyMixin, AuditedMixin, Base):
    """Configurable quality classification (A / B / C / Rejected ...).

    `is_rejection` marks a classification meaning "failed quality". How rejected goods are
    stored (quarantine) is decided in Phase 3, not here.
    """

    __tablename__ = "product_grades"
    __table_args__ = (CheckConstraint(CODE_CHECK, name="code_format"),)

    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_rejection: Mapped[bool] = mapped_column(Boolean, server_default="false", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)


SHELF_LIFE_UNITS = ("HOURS", "DAYS", "WEEKS")


class ShelfLifeRule(UUIDPrimaryKeyMixin, AuditedMixin, Base):
    """ESTIMATED shelf life used to compute an estimated best-before date. Not a prediction.

    Targets exactly one of product or category, optionally narrowed to a grade. Resolution
    order (Phase 3): product+grade > product > category+grade > category.
    """

    __tablename__ = "shelf_life_rules"
    __table_args__ = (
        CheckConstraint("num_nonnulls(product_id, category_id) = 1", name="exactly_one_target"),
        CheckConstraint("duration_value > 0 AND duration_value <= 3650", name="duration_range"),
        CheckConstraint("duration_unit IN ('HOURS', 'DAYS', 'WEEKS')", name="duration_unit_valid"),
        # One ACTIVE rule per (target, grade); NULL grade counts as a value ("any grade").
        Index(
            "uq_shelf_life_rules_active_target",
            "product_id",
            "category_id",
            "grade_id",
            unique=True,
            postgresql_where=text("is_active"),
            postgresql_nulls_not_distinct=True,
        ),
    )

    product_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("products.id"), index=True
    )
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("product_categories.id"), index=True
    )
    grade_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("product_grades.id"))
    duration_value: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_unit: Mapped[str] = mapped_column(String(10), server_default="DAYS", nullable=False)
    storage_conditions: Mapped[str | None] = mapped_column(String(200))
    notes: Mapped[str | None] = mapped_column(Text)

    product: Mapped[Product | None] = relationship(lazy="joined")
    category: Mapped[ProductCategory | None] = relationship(lazy="joined")
    grade: Mapped[ProductGrade | None] = relationship(lazy="joined")


class _PartnerColumns:
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    contact_person: Mapped[str | None] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(40))
    email: Mapped[str | None] = mapped_column(String(254))
    address: Mapped[str | None] = mapped_column(Text)


class Supplier(UUIDPrimaryKeyMixin, _PartnerColumns, AuditedMixin, Base):
    __tablename__ = "suppliers"
    __table_args__ = (
        CheckConstraint(CODE_CHECK, name="code_format"),
        Index("ix_suppliers_name", "name"),
    )


class Customer(UUIDPrimaryKeyMixin, _PartnerColumns, AuditedMixin, Base):
    __tablename__ = "customers"
    __table_args__ = (
        CheckConstraint(CODE_CHECK, name="code_format"),
        Index("ix_customers_name", "name"),
    )
