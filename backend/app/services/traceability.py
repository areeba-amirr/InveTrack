"""Customer forward traceability (read-only).

Supplier → PO → GRN → quality inspection → batch → warehouse → sales order → dispatch →
customer. Every link comes from stored foreign keys: dispatch lines reference the batch,
reservation and order line; batches reference their supplier, PO, GRN and inspection.
Nothing is inferred, and only CONFIRMED (DISPATCHED) dispatches count as deliveries.
"""

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Load, Session, selectinload

from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.master import Customer, Product, Supplier
from app.models.procurement import GoodsReceipt, PurchaseOrder
from app.models.quality import Batch, QualityInspection
from app.models.sales import Dispatch, DispatchLine, SalesOrder
from app.models.warehouse import Warehouse
from app.schemas.common import Ref
from app.schemas.sales import BatchTrace, TraceRow, TraceSource
from app.services import crud
from app.services import sales_orders as orders
from app.services import stock_docs as docs
from app.services.context import Actor
from app.services.stock import _balance_row, _loc, get_batch, movement_rows

ZERO = Decimal("0")


def _base() -> Any:
    return (
        select(
            DispatchLine,
            Dispatch,
            SalesOrder,
            Batch,
            GoodsReceipt,
            PurchaseOrder,
            QualityInspection,
        )
        .join(Dispatch, Dispatch.id == DispatchLine.dispatch_id)
        .join(SalesOrder, SalesOrder.id == Dispatch.order_id)
        .join(Customer, Customer.id == Dispatch.customer_id)
        .join(Batch, Batch.id == DispatchLine.batch_id)
        .join(Product, Product.id == Batch.product_id)
        .join(GoodsReceipt, GoodsReceipt.id == Batch.grn_id)
        .join(PurchaseOrder, PurchaseOrder.id == Batch.po_id)
        .join(QualityInspection, QualityInspection.id == Batch.inspection_id)
        .where(Dispatch.status == "DISPATCHED")
        # The 7 entities each eager-join their own relationships (~25 joins in one statement,
        # measured at ~800 ms to plan even on a small database). Load only what a trace row
        # uses, in a few batched IN queries instead.
        .options(
            *(
                Load(e).lazyload("*")
                for e in (
                    DispatchLine,
                    Dispatch,
                    SalesOrder,
                    Batch,
                    GoodsReceipt,
                    PurchaseOrder,
                    QualityInspection,
                )
            ),
            selectinload(DispatchLine.location),
            selectinload(Dispatch.customer),
            selectinload(Batch.supplier),
            selectinload(Batch.product),
            selectinload(Batch.grade),
        )  # fmt: skip
    )


def _row(
    whs: dict[uuid.UUID, Warehouse],
    db: Session,
    dl: DispatchLine,
    d: Dispatch,
    o: SalesOrder,
    b: Batch,
    g: GoodsReceipt,
    po: PurchaseOrder,
    qi: QualityInspection,
) -> TraceRow:
    assert d.dispatched_at is not None
    return TraceRow(
        dispatch_line_id=dl.id,
        dispatch_id=d.id,
        dispatch_number=d.dispatch_number,
        dispatched_at=d.dispatched_at,
        customer=orders.customer_ref(d.customer),
        order_id=o.id,
        order_number=o.order_number,
        batch=docs.batch_brief(b),
        warehouse=Ref.model_validate(whs[d.warehouse_id]),
        location=_loc(dl.location),
        crates=dl.crates,
        kg=dl.kg,
        supplier=Ref.model_validate(b.supplier),
        po_number=po.po_number,
        grn_id=g.id,
        grn_number=g.grn_number,
        inspection_number=qi.inspection_number,
        received_date=b.received_date,
    )


def search(
    db: Session,
    actor: Actor,
    *,
    q: str | None,
    customer_id: uuid.UUID | None,
    order_id: uuid.UUID | None,
    dispatch_id: uuid.UUID | None,
    batch_id: uuid.UUID | None,
    product_id: uuid.UUID | None,
    page: int,
    page_size: int,
) -> tuple[list[TraceRow], int]:
    stmt = _base().order_by(
        Dispatch.dispatched_at.desc(), Dispatch.dispatch_number, DispatchLine.line_no
    )
    if not actor.all_warehouses:
        stmt = stmt.where(Dispatch.warehouse_id.in_(set(actor.warehouse_ids) or {uuid.UUID(int=0)}))
    if q and q.strip():
        term = q.strip()
        cond = crud.search_filter(
            term,
            Dispatch.dispatch_number,
            SalesOrder.order_number,
            Batch.batch_code,
            Customer.name,
            Customer.code,
            Product.name,
            GoodsReceipt.grn_number,
        )
        assert cond is not None
        stmt = stmt.where(cond)
    for col, val in {
        Dispatch.customer_id: customer_id,
        Dispatch.order_id: order_id,
        Dispatch.id: dispatch_id,
        DispatchLine.batch_id: batch_id,
        Batch.product_id: product_id,
    }.items():
        if val is not None:
            stmt = stmt.where(col == val)
    total = (
        db.scalar(
            select(func.count()).select_from(
                stmt.with_only_columns(DispatchLine.id).order_by(None).subquery()
            )
        )
        or 0
    )
    rows = db.execute(stmt.limit(min(page_size, 200)).offset((max(page, 1) - 1) * page_size)).all()
    whs = {w.id: w for w in db.scalars(select(Warehouse))}
    return [_row(whs, db, *r) for r in rows], total


def batch_trace(db: Session, actor: Actor, batch_id: uuid.UUID) -> BatchTrace:
    b = get_batch(db, actor, batch_id)
    g = db.get(GoodsReceipt, b.grn_id)
    po = db.get(PurchaseOrder, b.po_id)
    qi = db.get(QualityInspection, b.inspection_id)
    sup = db.get(Supplier, b.supplier_id)
    wh = db.get(Warehouse, b.warehouse_id)
    assert g and po and qi and sup and wh
    whs = {w.id: w for w in db.scalars(select(Warehouse))}
    dispatched = [
        _row(whs, db, *r)
        for r in db.execute(
            _base().where(DispatchLine.batch_id == b.id).order_by(Dispatch.dispatched_at)
        )
    ]
    on_hand = list(
        db.scalars(
            select(InventoryBalance).where(
                InventoryBalance.batch_id == b.id,
                (InventoryBalance.crates > 0) | (InventoryBalance.kg > 0),
            )
        )
    )
    mv = list(
        db.scalars(
            select(InventoryMovement)
            .where(InventoryMovement.batch_id == b.id)
            .order_by(InventoryMovement.occurred_at, InventoryMovement.id)
        )
    )
    return BatchTrace(
        batch=docs.batch_brief(b),
        source=TraceSource(
            supplier=Ref.model_validate(sup),
            po_id=po.id,
            po_number=po.po_number,
            grn_id=g.id,
            grn_number=g.grn_number,
            received_at=g.received_at,
            inspection_id=qi.id,
            inspection_number=qi.inspection_number,
            inspected_at=qi.inspected_at,
            received_warehouse=Ref.model_validate(wh),
            initial_crates=b.initial_crates,
            initial_kg=b.initial_kg,
        ),
        on_hand=[_balance_row(x) for x in on_hand],
        movements=movement_rows(db, mv),
        dispatches=dispatched,
        dispatched_crates=sum(x.crates for x in dispatched),
        dispatched_kg=sum((x.kg for x in dispatched), ZERO),
    )
