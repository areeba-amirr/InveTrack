"""Offline devices and synchronization (Phase 7).

`POST /sync/push` is the only write endpoint without its own Idempotency-Key header: every
operation in the batch carries its own client transaction UUID, which is used as the
Idempotency-Key of the replayed write, so re-sending a batch can never apply anything twice.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status

from app.api.deps import DbSession, Meta, require, writer
from app.core.permissions import P
from app.schemas.common import Page
from app.schemas.sync import (
    DeviceOut,
    DeviceRegister,
    DeviceUpdate,
    OperationOut,
    OpType,
    PullOut,
    PushIn,
    PushOut,
    ReviewIn,
    ReviewStatus,
    SyncStatus,
    SyncStatusOut,
)
from app.services import sync, sync_pull
from app.services.context import Actor
from app.services.idempotency import WriteContext

router = APIRouter(tags=["sync"])

OfflineUser = Annotated[Actor, Depends(require(P.OFFLINE_USE))]
DeviceRegistrar = Annotated[WriteContext, Depends(writer(P.OFFLINE_USE))]
DeviceAdmin = Annotated[Actor, Depends(require(P.DEVICES_MANAGE))]
DeviceWriter = Annotated[WriteContext, Depends(writer(P.DEVICES_MANAGE))]
Reviewer = Annotated[WriteContext, Depends(writer(P.SYNC_REVIEW))]
ReviewReader = Annotated[Actor, Depends(require(P.SYNC_REVIEW))]
PageN = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=200)]


# =============================================================================== devices


@router.post("/sync/devices", response_model=DeviceOut, status_code=status.HTTP_201_CREATED)
def register_device(body: DeviceRegister, w: DeviceRegistrar, request: Request) -> Response:
    """Register this browser for offline work. The server issues the device code."""
    ua = request.headers.get("user-agent")
    return w.run(201, lambda: sync.register_device(w, body, ua))


@router.get("/sync/devices/{device_id}", response_model=DeviceOut)
def get_device(device_id: uuid.UUID, db: DbSession, actor: OfflineUser) -> DeviceOut:
    return sync.device_out(db, sync.get_device(db, device_id))


@router.get("/devices", response_model=Page[DeviceOut])
def list_devices(
    db: DbSession, actor: DeviceAdmin, page: PageN = 1, page_size: PageSize = 50
) -> Page[DeviceOut]:
    items, total = sync.list_devices(db, page, page_size)
    return Page(items=items, total=total, page=page, page_size=page_size)


@router.put("/devices/{device_id}", response_model=DeviceOut)
def update_device(device_id: uuid.UUID, body: DeviceUpdate, w: DeviceWriter) -> Response:
    return w.run(200, lambda: sync.update_device(w, device_id, body))


# =============================================================================== sync


@router.get("/sync/pull", response_model=PullOut)
def pull(db: DbSession, actor: OfflineUser, warehouse_id: uuid.UUID | None = None) -> PullOut:
    """Read-only snapshot for the offline cache (scoped to the user's warehouses and
    permissions). Stock figures are stale as soon as they are downloaded."""
    return sync_pull.pull(db, actor, warehouse_id)


@router.post("/sync/push", response_model=PushOut)
def push(body: PushIn, db: DbSession, actor: OfflineUser, meta: Meta) -> PushOut:
    """Replay queued offline operations, in order, through the existing services. Each one is
    ACCEPTED, REJECTED, CONFLICT (supervisor review) or BLOCKED (waiting for a dependency)."""
    return sync.push(db, actor, meta, body)


@router.get("/sync/status", response_model=SyncStatusOut)
def sync_status(
    db: DbSession, actor: OfflineUser, device_id: uuid.UUID | None = None
) -> SyncStatusOut:
    return sync.status(db, actor, device_id)


@router.get("/sync/history", response_model=Page[OperationOut])
def history(
    db: DbSession,
    actor: OfflineUser,
    status_: Annotated[list[SyncStatus] | None, Query(alias="status")] = None,
    device_id: uuid.UUID | None = None,
    op_type: OpType | None = None,
    mine: bool = False,
    page: PageN = 1,
    page_size: PageSize = 50,
) -> Page[OperationOut]:
    """Synchronized transactions: your own, or (with sync.review) all in your warehouses."""
    return sync.list_operations(
        db, actor, status=list(status_ or []), review_status=None, device_id=device_id,
        op_type=op_type, mine=mine, page=page, page_size=page_size,
    )  # fmt: skip


@router.get("/sync/history/{op_id}", response_model=OperationOut)
def get_operation(op_id: uuid.UUID, db: DbSession, actor: OfflineUser) -> OperationOut:
    return sync.operation_out(db, actor, sync.get_operation(db, actor, op_id))


@router.get("/sync/conflicts", response_model=Page[OperationOut])
def conflicts(
    db: DbSession,
    actor: ReviewReader,
    review_status: Annotated[list[ReviewStatus] | None, Query()] = None,
    page: PageN = 1,
    page_size: PageSize = 50,
) -> Page[OperationOut]:
    return sync.list_operations(
        db, actor, status=["CONFLICT"], review_status=list(review_status or ["OPEN"]),
        device_id=None, op_type=None, mine=False, page=page, page_size=page_size,
    )  # fmt: skip


@router.post("/sync/conflicts/{op_id}/resolve", response_model=OperationOut)
def resolve_conflict(op_id: uuid.UUID, body: ReviewIn, w: Reviewer) -> Response:
    """Record the supervisor's decision. The offline operation is never replayed."""
    return w.run(200, lambda: sync.review(w, op_id, body))
