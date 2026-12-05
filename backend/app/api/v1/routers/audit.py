"""Read-only access to the audit log. There are intentionally no write endpoints."""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.api.deps import DbSession, require
from app.core.permissions import P
from app.core.time import business_day_bounds_utc
from app.models.audit import AuditLog
from app.models.identity import User
from app.schemas.common import Page
from app.schemas.identity import AuditActor, AuditLogOut
from app.services import crud
from app.services.context import Actor

router = APIRouter(prefix="/audit-logs", tags=["audit"])


@router.get("", response_model=Page[AuditLogOut])
def list_audit_logs(
    db: DbSession,
    _: Annotated[Actor, Depends(require(P.AUDIT_READ))],
    entity_type: Annotated[str | None, Query(max_length=60)] = None,
    entity_id: Annotated[str | None, Query(max_length=64)] = None,
    actor_user_id: Annotated[uuid.UUID | None, Query()] = None,
    action: Annotated[str | None, Query(max_length=40)] = None,
    date_from: Annotated[date | None, Query(description="Business date (Asia/Karachi)")] = None,
    date_to: Annotated[date | None, Query(description="Business date, inclusive")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> Page[AuditLogOut]:
    stmt = select(AuditLog).order_by(AuditLog.occurred_at.desc(), AuditLog.id.desc())
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    if actor_user_id:
        stmt = stmt.where(AuditLog.actor_user_id == actor_user_id)
    if action:
        stmt = stmt.where(AuditLog.action == action.upper())
    if date_from:
        stmt = stmt.where(AuditLog.occurred_at >= business_day_bounds_utc(date_from)[0])
    if date_to:
        stmt = stmt.where(AuditLog.occurred_at < business_day_bounds_utc(date_to)[1])
    rows, total = crud.paginate(db, stmt, page, page_size)

    actor_ids = {r.actor_user_id for r in rows if r.actor_user_id}
    actors = {
        u.id: AuditActor(id=u.id, email=u.email, full_name=u.full_name)
        for u in db.scalars(select(User).where(User.id.in_(actor_ids)))
    } if actor_ids else {}  # fmt: skip
    items = [
        AuditLogOut(
            id=r.id,
            occurred_at=r.occurred_at,
            actor=actors.get(r.actor_user_id) if r.actor_user_id else None,
            action=r.action,
            entity_type=r.entity_type,
            entity_id=r.entity_id,
            before=r.before,
            after=r.after,
            request_id=r.request_id,
            ip=str(r.ip) if r.ip else None,
        )  # fmt: skip
        for r in rows
    ]
    return Page[AuditLogOut](items=items, total=total, page=page, page_size=page_size)
