"""Alert rules, alerts and alert history (Phase 6).

Alerts are notifications only: evaluating rules never changes stock or documents.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UUIDPrimaryKeyMixin, fk

ALERT_TYPES = (
    "EXPIRING",
    "EXPIRED",
    "LOW_STOCK",
    "OVERSTOCK",
    "HIGH_WASTAGE",
    "PENDING_QC",
    "PENDING_PUTAWAY",
    "DELAYED_PO",
    "PENDING_GRN_VERIFICATION",
    "SO_DELAYED",
    "PICKING_EXCEPTION",
    "PENDING_DISPATCH",
)
SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW")


def _in(values: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{v}'" for v in values) + ")"


class AlertRule(UUIDPrimaryKeyMixin, Base):
    """Configurable thresholds. warehouse_id / product_id NULL = applies to all; the most
    specific enabled rule wins (product+warehouse > product > warehouse > global)."""

    __tablename__ = "alert_rules"
    __table_args__ = (
        CheckConstraint(f"rule_type IN {_in(ALERT_TYPES)}", name="type_valid"),
        CheckConstraint(f"severity IN {_in(SEVERITIES)}", name="severity_valid"),
        CheckConstraint(
            "(threshold_kg IS NULL OR threshold_kg >= 0)"
            " AND (threshold_crates IS NULL OR threshold_crates >= 0)"
            " AND (threshold_pct IS NULL OR (threshold_pct >= 0 AND threshold_pct <= 100))"
            " AND (threshold_days IS NULL OR threshold_days >= 0)"
            " AND (threshold_hours IS NULL OR threshold_hours >= 0)",
            name="thresholds_nonneg",
        ),
        Index(
            "uq_alert_rules_scope",
            "rule_type",
            "warehouse_id",
            "product_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )

    rule_type: Mapped[str] = mapped_column(String(32), nullable=False)
    warehouse_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("warehouses.id"))
    product_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("products.id"))
    threshold_kg: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    threshold_crates: Mapped[int | None] = mapped_column(Integer)
    threshold_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    threshold_days: Mapped[int | None] = mapped_column(Integer)
    threshold_hours: Mapped[int | None] = mapped_column(Integer)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    description: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)


ALERT_STATUSES = ("ACTIVE", "ACKNOWLEDGED", "RESOLVED", "DISMISSED")


class Alert(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "alerts"
    __table_args__ = (
        CheckConstraint(f"alert_type IN {_in(ALERT_TYPES)}", name="type_valid"),
        CheckConstraint(f"severity IN {_in(SEVERITIES)}", name="severity_valid"),
        CheckConstraint(f"status IN {_in(ALERT_STATUSES)}", name="status_valid"),
        CheckConstraint(
            "resolution IS NULL OR resolution IN ('MANUAL', 'AUTO')", name="resolution_valid"
        ),
        CheckConstraint(
            "status <> 'RESOLVED' OR (resolved_at IS NOT NULL AND resolution IS NOT NULL)",
            name="resolved_recorded",
        ),
        CheckConstraint(
            "status <> 'DISMISSED' OR (dismissed_at IS NOT NULL AND dismiss_reason IS NOT NULL)",
            name="dismissed_recorded",
        ),
        # One open alert per condition: re-evaluation updates it instead of inserting. A
        # dismissed alert keeps suppressing its condition until the condition clears.
        Index(
            "uq_alerts_open_condition",
            "alert_type",
            "entity_type",
            "entity_id",
            "condition_key",
            unique=True,
            postgresql_where=text(
                "status IN ('ACTIVE', 'ACKNOWLEDGED')"
                " OR (status = 'DISMISSED' AND condition_cleared_at IS NULL)"
            ),
        ),
        Index("ix_alerts_status_severity", "status", "severity"),
        Index("ix_alerts_warehouse", "warehouse_id"),
        Index("ix_alerts_type", "alert_type"),
    )

    alert_type: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    entity_type: Mapped[str] = mapped_column(String(40), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    entity_label: Mapped[str | None] = mapped_column(String(120))
    condition_key: Mapped[str] = mapped_column(String(60), nullable=False, server_default="")
    warehouse_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("warehouses.id"))
    product_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("products.id"))
    status: Mapped[str] = mapped_column(String(14), nullable=False, server_default="ACTIVE")
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    occurrences: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    condition_cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution: Mapped[str | None] = mapped_column(String(10))
    resolution_note: Mapped[str | None] = mapped_column(Text)
    dismissed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dismiss_reason: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)


ALERT_EVENTS = (
    "RAISED",
    "ESCALATED",
    "ACKNOWLEDGED",
    "RESOLVED",
    "AUTO_RESOLVED",
    "DISMISSED",
    "CLEARED",
)


class AlertEvent(UUIDPrimaryKeyMixin, Base):
    """Append-only alert history."""

    __tablename__ = "alert_events"
    __table_args__ = (
        CheckConstraint(f"event IN {_in(ALERT_EVENTS)}", name="event_valid"),
        Index("ix_alert_events_alert", "alert_id", "at"),
    )

    alert_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), fk("alerts.id"), nullable=False)
    event: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    note: Mapped[str | None] = mapped_column(Text)


class AlertEvaluation(UUIDPrimaryKeyMixin, Base):
    """One evaluation run (for 'last evaluated' and throttling)."""

    __tablename__ = "alert_evaluations"
    __table_args__ = (Index("ix_alert_evaluations_started", "started_at"),)

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    triggered_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    source: Mapped[str] = mapped_column(String(10), nullable=False)  # AUTO / MANUAL / CLI
    raised: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    updated: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    resolved: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
