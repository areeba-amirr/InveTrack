"""Purchase orders and goods receiving notes."""

import uuid
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import DbSession, require, writer
from app.core.permissions import P
from app.core.time import business_day_bounds_utc
from app.schemas.common import Page
from app.schemas.procurement import (
    GRNCreate,
    GRNListItem,
    GRNOut,
    GRNStatus,
    GRNUpdate,
    POListItem,
    POOut,
    POStatus,
    POUpdate,
    POWrite,
    ReasonIn,
    VerifyIn,
)
from app.services import procurement as po_svc
from app.services import receiving as grn_svc
from app.services.context import Actor
from app.services.errors import Forbidden
from app.services.idempotency import WriteContext

router = APIRouter()

POReader = Annotated[Actor, Depends(require(P.PO_READ))]
POManager = Annotated[WriteContext, Depends(writer(P.PO_MANAGE))]
POApprover = Annotated[WriteContext, Depends(writer(P.PO_APPROVE))]
# Cancel: managers may cancel drafts, approvers may cancel approved POs; the service decides.
POAnyWriter = Annotated[WriteContext, Depends(writer(P.PO_READ))]
GRNReader = Annotated[Actor, Depends(require(P.GRN_READ))]
GRNManager = Annotated[WriteContext, Depends(writer(P.GRN_MANAGE))]
GRNVerifier = Annotated[WriteContext, Depends(writer(P.GRN_VERIFY))]
GRNAnyWriter = Annotated[WriteContext, Depends(writer(P.GRN_READ))]

Page_ = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=200)]


# =============================================================================== POs


@router.get("/purchase-orders", response_model=Page[POListItem], tags=["purchase orders"])
def list_purchase_orders(
    db: DbSession,
    actor: POReader,
    q: Annotated[str | None, Query(max_length=100)] = None,
    status_: Annotated[list[POStatus] | None, Query(alias="status")] = None,
    supplier_id: uuid.UUID | None = None,
    warehouse_id: uuid.UUID | None = None,
    date_from: Annotated[date | None, Query(description="Order date from (business date)")] = None,
    date_to: Annotated[date | None, Query(description="Order date to, inclusive")] = None,
    sort: Annotated[
        str, Query(pattern=r"^-?(po_number|order_date|expected_date|status|created_at|supplier)$")
    ] = "-created_at",
    page: Page_ = 1,
    page_size: PageSize = 25,
) -> Page[POListItem]:
    rows, total = po_svc.list_pos(
        db, actor, q=q, status=list(status_) if status_ else None, supplier_id=supplier_id,
        warehouse_id=warehouse_id, date_from=date_from, date_to=date_to, sort=sort,
        page=page, page_size=page_size,
    )  # fmt: skip
    users = po_svc.user_refs(db, {r.created_by for r in rows})
    return Page[POListItem](
        items=[po_svc.po_list_item(r, users) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/purchase-orders/receivable", response_model=list[POListItem], tags=["purchase orders"]
)
def receivable_purchase_orders(
    db: DbSession, actor: GRNReader, q: Annotated[str | None, Query(max_length=100)] = None
) -> list[POListItem]:
    """Approved / partially received POs that goods can be received against."""
    rows = po_svc.search_receivable(db, actor, q)
    users = po_svc.user_refs(db, {r.created_by for r in rows})
    return [po_svc.po_list_item(r, users) for r in rows]


@router.get("/purchase-orders/{po_id}", response_model=POOut, tags=["purchase orders"])
def get_purchase_order(po_id: uuid.UUID, db: DbSession, actor: POReader) -> POOut:
    return po_svc.po_out(db, actor, po_svc.get_po(db, actor, po_id))


@router.post(
    "/purchase-orders",
    response_model=POOut,
    status_code=status.HTTP_201_CREATED,
    tags=["purchase orders"],
)
def create_purchase_order(body: POWrite, w: POManager) -> Response:
    """Create a DRAFT purchase order. Never affects inventory."""
    return w.run(201, lambda: po_svc.create_po(w, body))


@router.put("/purchase-orders/{po_id}", response_model=POOut, tags=["purchase orders"])
def update_purchase_order(po_id: uuid.UUID, body: POUpdate, w: POManager) -> Response:
    """Replace header and lines of a DRAFT purchase order (optimistic `version` required)."""
    return w.run(200, lambda: po_svc.update_po(w, po_id, body))


@router.post("/purchase-orders/{po_id}/submit", response_model=POOut, tags=["purchase orders"])
def submit_purchase_order(po_id: uuid.UUID, w: POManager) -> Response:
    return w.run(200, lambda: po_svc.submit_po(w, po_id))


@router.post("/purchase-orders/{po_id}/approve", response_model=POOut, tags=["purchase orders"])
def approve_purchase_order(po_id: uuid.UUID, w: POApprover) -> Response:
    return w.run(200, lambda: po_svc.approve_po(w, po_id))


@router.post("/purchase-orders/{po_id}/reject", response_model=POOut, tags=["purchase orders"])
def reject_purchase_order(po_id: uuid.UUID, body: ReasonIn, w: POApprover) -> Response:
    """Return a pending PO to DRAFT with a reason."""
    return w.run(200, lambda: po_svc.reject_po(w, po_id, body.reason))


@router.post("/purchase-orders/{po_id}/reopen", response_model=POOut, tags=["purchase orders"])
def reopen_purchase_order(po_id: uuid.UUID, body: ReasonIn, w: POApprover) -> Response:
    """Controlled amendment: APPROVED PO without receipts back to DRAFT (needs re-approval)."""
    return w.run(200, lambda: po_svc.reopen_po(w, po_id, body.reason))


@router.post("/purchase-orders/{po_id}/cancel", response_model=POOut, tags=["purchase orders"])
def cancel_purchase_order(po_id: uuid.UUID, body: ReasonIn, w: POAnyWriter) -> Response:
    """Cancel a PO (for a partially received PO this cancels the remaining quantity)."""
    return w.run(200, lambda: po_svc.cancel_po(w, po_id, body.reason))


# =============================================================================== GRNs


@router.get("/goods-receipts", response_model=Page[GRNListItem], tags=["goods receipts"])
def list_goods_receipts(
    db: DbSession,
    actor: GRNReader,
    q: Annotated[str | None, Query(max_length=100)] = None,
    status_: Annotated[list[GRNStatus] | None, Query(alias="status")] = None,
    po_id: uuid.UUID | None = None,
    supplier_id: uuid.UUID | None = None,
    warehouse_id: uuid.UUID | None = None,
    date_from: Annotated[date | None, Query(description="Received from (business date)")] = None,
    date_to: Annotated[date | None, Query(description="Received to, inclusive")] = None,
    sort: Annotated[
        str, Query(pattern=r"^-?(grn_number|received_at|status|created_at|supplier)$")
    ] = "-received_at",
    page: Page_ = 1,
    page_size: PageSize = 25,
) -> Page[GRNListItem]:
    start: datetime | None = business_day_bounds_utc(date_from)[0] if date_from else None
    end: datetime | None = business_day_bounds_utc(date_to)[1] if date_to else None
    rows, total = grn_svc.list_grns(
        db, actor, q=q, status=list(status_) if status_ else None, po_id=po_id,
        supplier_id=supplier_id, warehouse_id=warehouse_id, date_from=start, date_to=end,
        sort=sort, page=page, page_size=page_size,
    )  # fmt: skip
    users = po_svc.user_refs(db, {r.received_by for r in rows})
    return Page[GRNListItem](
        items=[grn_svc.grn_list_item(r, users) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/goods-receipts/{grn_id}", response_model=GRNOut, tags=["goods receipts"])
def get_goods_receipt(grn_id: uuid.UUID, db: DbSession, actor: GRNReader) -> GRNOut:
    return grn_svc.grn_out(db, actor, grn_svc.get_grn(db, actor, grn_id))


@router.post(
    "/goods-receipts",
    response_model=GRNOut,
    status_code=status.HTTP_201_CREATED,
    tags=["goods receipts"],
)
def create_goods_receipt(body: GRNCreate, w: GRNManager) -> Response:
    """Record a delivery (DRAFT) against an approved PO. Never creates inventory."""
    return w.run(201, lambda: grn_svc.create_grn(w, body))


@router.put("/goods-receipts/{grn_id}", response_model=GRNOut, tags=["goods receipts"])
def update_goods_receipt(grn_id: uuid.UUID, body: GRNUpdate, w: GRNManager) -> Response:
    return w.run(200, lambda: grn_svc.update_grn(w, grn_id, body))


@router.post("/goods-receipts/{grn_id}/submit", response_model=GRNOut, tags=["goods receipts"])
def submit_goods_receipt(grn_id: uuid.UUID, w: GRNManager) -> Response:
    return w.run(200, lambda: grn_svc.submit_grn(w, grn_id))


@router.post("/goods-receipts/{grn_id}/return", response_model=GRNOut, tags=["goods receipts"])
def return_goods_receipt(grn_id: uuid.UUID, body: ReasonIn, w: GRNVerifier) -> Response:
    """Send a SUBMITTED GRN back to DRAFT for correction."""
    return w.run(200, lambda: grn_svc.return_grn(w, grn_id, body.reason))


@router.post("/goods-receipts/{grn_id}/verify", response_model=GRNOut, tags=["goods receipts"])
def verify_goods_receipt(grn_id: uuid.UUID, body: VerifyIn, w: GRNVerifier) -> Response:
    """Verify a SUBMITTED GRN and add its quantities to the PO's received totals."""
    return w.run(200, lambda: grn_svc.verify_grn(w, grn_id, body.over_receipt_reason))


@router.post("/goods-receipts/{grn_id}/cancel", response_model=GRNOut, tags=["goods receipts"])
def cancel_goods_receipt(grn_id: uuid.UUID, body: ReasonIn, w: GRNAnyWriter) -> Response:
    """Cancel a DRAFT or SUBMITTED GRN (requires manage or verify permission)."""
    if not (w.actor.has(P.GRN_MANAGE) or w.actor.has(P.GRN_VERIFY)):
        raise Forbidden("You do not have permission to cancel receiving notes.")
    return w.run(200, lambda: grn_svc.cancel_grn(w, grn_id, body.reason))


@router.post("/goods-receipts/{grn_id}/reverse", response_model=GRNOut, tags=["goods receipts"])
def reverse_goods_receipt(grn_id: uuid.UUID, body: ReasonIn, w: GRNVerifier) -> Response:
    """Reverse a VERIFIED GRN: its quantities are removed from the PO totals and it becomes
    CANCELLED. Record the correct delivery as a new GRN with `corrects_grn_id`."""
    return w.run(200, lambda: grn_svc.reverse_grn(w, grn_id, body.reason))
