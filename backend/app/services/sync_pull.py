"""Offline data bundle (Phase 7): a read-only snapshot of what the user may work on offline.

Everything is scoped to the user's warehouses and permissions and reuses the existing read
services, so offline screens see exactly what the online screens show. The stock figures are
the server's balances at `server_time`; the client must treat them as stale from then on.
"""

import uuid
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.time import utcnow
from app.models.inventory import InventoryBalance
from app.models.master import Product, ProductGrade
from app.models.procurement import PurchaseOrder
from app.models.quality import Batch
from app.models.sales import PickingTask, PickingTaskLine, SalesOrder
from app.models.warehouse import Warehouse, WarehouseLocation
from app.schemas.procurement import POOut
from app.schemas.quality import PendingLine
from app.schemas.sales import TaskOut
from app.schemas.sync import (
    OffBalance,
    OffBatch,
    OffDispatchable,
    OffGrade,
    OffLocation,
    OffProduct,
    OffWarehouse,
    PullOut,
)
from app.services import dispatch, picking, procurement, quality
from app.services.context import Actor
from app.services.errors import NotFound

#: Section size limits (a device works one warehouse; these are generous for that).
LIMITS = {"batches": 3000, "balances": 6000, "purchase_orders": 200, "inspection_lines": 300}
TASK_LIMIT = 100
DISPATCH_ORDER_LIMIT = 100


def _scope(stmt: Any, actor: Actor, col: Any, warehouse_id: uuid.UUID | None) -> Any:
    if not actor.all_warehouses:
        stmt = stmt.where(col.in_(actor.warehouse_ids or {uuid.UUID(int=0)}))
    if warehouse_id:
        stmt = stmt.where(col == warehouse_id)
    return stmt


def pull(db: Session, actor: Actor, warehouse_id: uuid.UUID | None) -> PullOut:
    if warehouse_id and not actor.can_access_warehouse(warehouse_id):
        raise NotFound("Warehouse not found.")
    now = utcnow()
    truncated: list[str] = []

    def capped(name: str, rows: list[Any]) -> list[Any]:
        if len(rows) > LIMITS[name]:
            truncated.append(name)
            return rows[: LIMITS[name]]
        return rows

    products = [OffProduct.model_validate(p, from_attributes=True) for p in db.scalars(
        select(Product).where(Product.is_active.is_(True)).order_by(Product.name)
    )]  # fmt: skip
    grades = [OffGrade.model_validate(g, from_attributes=True) for g in db.scalars(
        select(ProductGrade).order_by(ProductGrade.code)
    )]  # fmt: skip
    warehouses = [OffWarehouse.model_validate(w, from_attributes=True) for w in db.scalars(
        _scope(select(Warehouse).where(Warehouse.is_active.is_(True)), actor, Warehouse.id,
               warehouse_id).order_by(Warehouse.name)
    )]  # fmt: skip
    locations = [OffLocation.model_validate(loc, from_attributes=True) for loc in db.scalars(
        _scope(select(WarehouseLocation).where(WarehouseLocation.is_active.is_(True)), actor,
               WarehouseLocation.warehouse_id, warehouse_id).order_by(WarehouseLocation.full_code)
    )]  # fmt: skip

    balance_rows = list(
        db.scalars(
            _scope(
                select(InventoryBalance).where(
                    or_(InventoryBalance.crates > 0, InventoryBalance.kg > 0)
                ),
                actor,
                InventoryBalance.warehouse_id,
                warehouse_id,
            ).limit(LIMITS["balances"] + 1)
        )
    )
    balances = capped(
        "balances", [OffBalance.model_validate(b, from_attributes=True) for b in balance_rows]
    )
    stocked = {b.batch_id for b in balances}
    batch_rows = list(
        db.scalars(
            _scope(
                select(Batch).where(
                    or_(Batch.unassigned_crates > 0, Batch.unassigned_kg > 0, Batch.id.in_(stocked))
                ),
                actor,
                Batch.warehouse_id,
                warehouse_id,
            )
            .order_by(Batch.received_date.desc(), Batch.batch_code)
            .limit(LIMITS["batches"] + 1)
        )
    )
    batches = capped(
        "batches", [OffBatch.model_validate(b, from_attributes=True) for b in batch_rows]
    )

    pos: list[POOut] = []
    if actor.has(P.GRN_MANAGE) and actor.has(P.PO_READ):
        rows = db.scalars(
            _scope(
                select(PurchaseOrder).where(
                    PurchaseOrder.status.in_(("APPROVED", "PARTIALLY_RECEIVED"))
                ),
                actor,
                PurchaseOrder.warehouse_id,
                warehouse_id,
            )
            .order_by(PurchaseOrder.expected_date.asc().nulls_last(), PurchaseOrder.po_number)
            .limit(LIMITS["purchase_orders"] + 1)
        ).all()
        pos = capped("purchase_orders", [procurement.po_out(db, actor, po) for po in rows])

    lines: list[PendingLine] = []
    if actor.has(P.QC_INSPECT):
        lines, total = quality.pending_lines(
            db, actor, q=None, warehouse_id=warehouse_id, page=1,
            page_size=LIMITS["inspection_lines"],
        )  # fmt: skip
        if total > len(lines):
            truncated.append("inspection_lines")

    tasks: list[TaskOut] = []
    if actor.has(P.PICK_COMPLETE):
        stmt = _scope(
            select(PickingTask).where(PickingTask.status.in_(("ASSIGNED", "IN_PROGRESS",
                                                               "PARTIALLY_PICKED", "EXCEPTION"))),
            actor, PickingTask.warehouse_id, warehouse_id,
        )  # fmt: skip
        if not actor.has(P.PICK_ASSIGN):  # pickers get their own tasks; supervisors all
            stmt = stmt.where(PickingTask.assigned_to == actor.id)
        rows_t = db.scalars(stmt.order_by(PickingTask.created_at).limit(TASK_LIMIT + 1)).all()
        if len(rows_t) > TASK_LIMIT:
            truncated.append("picking_tasks")
        tasks = [picking.task_out(db, actor, t, detail=True) for t in rows_t[:TASK_LIMIT]]

    ready: list[OffDispatchable] = []
    if actor.has(P.DISPATCH_CREATE) and actor.has(P.DISPATCH_CONFIRM):
        picked = (
            select(PickingTask.order_id)
            .join(PickingTaskLine, PickingTaskLine.task_id == PickingTask.id)
            .where(or_(PickingTaskLine.picked_crates > 0, PickingTaskLine.picked_kg > 0))
        )
        orders = db.scalars(
            _scope(
                select(SalesOrder).where(
                    SalesOrder.status.in_(("PICKING", "PARTIALLY_DISPATCHED")),
                    SalesOrder.id.in_(picked),
                ),
                actor, SalesOrder.warehouse_id, warehouse_id,
            ).order_by(SalesOrder.order_number).limit(DISPATCH_ORDER_LIMIT)
        ).all()  # fmt: skip
        for o in orders:
            items = dispatch.dispatchable(db, actor, o.id)
            if items:
                ready.append(
                    OffDispatchable(
                        order_id=o.id,
                        order_number=o.order_number,
                        customer=o.customer.name,
                        warehouse_id=o.warehouse_id,
                        lines=items,
                    )
                )

    return PullOut(
        server_time=now,
        user_id=actor.id,
        warehouse_id=warehouse_id,
        products=products,
        grades=grades,
        warehouses=warehouses,
        locations=locations,
        batches=batches,
        balances=balances,
        purchase_orders=pos,
        inspection_lines=lines,
        picking_tasks=tasks,
        dispatchable=ready,
        truncated=truncated,
    )
