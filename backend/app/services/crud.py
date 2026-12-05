"""Reusable building blocks for master-data services."""

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import ColumnElement, Select, func, or_, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.services import audit
from app.services.audit import AuditAction
from app.services.errors import Conflict, NotFound
from app.services.idempotency import WriteContext

MAX_PAGE_SIZE = 500


def paginate(db: Session, stmt: Select[Any], page: int, page_size: int) -> tuple[list[Any], int]:
    page = max(page, 1)
    page_size = min(max(page_size, 1), MAX_PAGE_SIZE)
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = db.scalars(stmt.limit(page_size).offset((page - 1) * page_size)).unique().all()
    return list(rows), int(total)


def prefetch(db: Session, model: Any, ids: Any, *options: Any) -> list[Any]:
    """Load the rows a page refers to in ONE query, so per-row `db.get()` calls hit the
    session's identity map instead of the database. Keep the returned list referenced while
    building the page (the identity map holds objects weakly)."""
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return []
    return list(db.scalars(select(model).where(model.id.in_(wanted)).options(*options)).unique())


def search_filter(q: str | None, *cols: InstrumentedAttribute[Any]) -> ColumnElement[bool] | None:
    if not q or not q.strip():
        return None
    term = f"%{q.strip().replace('%', r'\%').replace('_', r'\_')}%"
    return or_(*[c.ilike(term) for c in cols])


def apply_common_filters(
    stmt: Select[Any],
    model: Any,
    *,
    q: str | None,
    search_cols: Sequence[InstrumentedAttribute[Any]],
    is_active: bool | None,
) -> Select[Any]:
    cond = search_filter(q, *search_cols)
    if cond is not None:
        stmt = stmt.where(cond)
    if is_active is not None:
        stmt = stmt.where(model.is_active.is_(is_active))
    return stmt


def get_or_404[M](db: Session, model: type[M], entity_id: uuid.UUID, label: str) -> M:
    obj = db.get(model, entity_id)
    if obj is None:
        raise NotFound(f"{label} not found.")
    return obj


def check_version(entity: Any, expected: int | None) -> None:
    if expected is not None and entity.version != expected:
        raise Conflict(
            "This record was changed by someone else. Reload it and try again.", field="version"
        )


def create_entity(w: WriteContext, entity: Any, entity_type: str) -> Any:
    if hasattr(entity, "created_by"):
        entity.created_by = w.actor.id
        entity.updated_by = w.actor.id
    w.db.add(entity)
    w.db.flush()
    audit.record(
        w.db, action=AuditAction.CREATE, entity_type=entity_type, entity_id=entity.id,
        actor_id=w.actor.id, meta=w.meta, after=audit.snapshot(entity),
    )  # fmt: skip
    return entity


def update_entity(
    w: WriteContext,
    entity: Any,
    entity_type: str,
    changes: dict[str, Any],
    version: int | None,
    extra_before: dict[str, Any] | None = None,
    extra_after: dict[str, Any] | None = None,
) -> Any:
    """Apply field changes, bump version, and audit only what actually changed."""
    check_version(entity, version)
    before = audit.snapshot(entity) | (extra_before or {})
    for key, value in changes.items():
        setattr(entity, key, value)
    after_full = audit.snapshot(entity) | (extra_after or {})
    b, a = audit.diff(before, after_full)
    if not a:
        return entity  # no-op: no version bump, no audit row
    entity.version += 1
    if hasattr(entity, "updated_by"):
        entity.updated_by = w.actor.id
    w.db.flush()
    if set(a) == {"is_active"}:
        action = AuditAction.ACTIVATE if a["is_active"] else AuditAction.DEACTIVATE
    else:
        action = AuditAction.UPDATE
    audit.record(
        w.db, action=action, entity_type=entity_type, entity_id=entity.id,
        actor_id=w.actor.id, meta=w.meta, before=b, after=a,
    )  # fmt: skip
    w.db.refresh(entity)
    return entity
