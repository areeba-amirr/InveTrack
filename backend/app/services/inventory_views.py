"""Read-only inventory dashboard and location stock views (Phase 4). Never writes.

Each figure is one bucket, computed once from its own source, so nothing is double counted:
- saleable / quarantine     inventory_balances (by the LOCATION's warehouse)
- in_transit                stock_transfers IN_TRANSIT (reported at the destination)
- pending_*                 batches.unassigned_* and unclassified GRN quantities (not stock)
"""

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.master import Product, ProductGrade
from app.models.quality import Batch
from app.models.stock_ops import StockAdjustment, StockCount, StockTransfer, WastageRecord
from app.models.warehouse import Warehouse, WarehouseLocation
from app.schemas.common import Ref
from app.schemas.stock_ops import (
    Bucket,
    Dashboard,
    DashboardTotals,
    GroupRow,
    LocationStock,
    PendingCounts,
)
from app.services import stock
from app.services.context import Actor
from app.services.errors import Forbidden, Unprocessable

ZERO = Decimal("0")


def _ids(actor: Actor) -> set[uuid.UUID]:
    return set(actor.warehouse_ids) or {uuid.UUID(int=0)}


def _scoped[S: Select[*tuple[Any, ...]]](
    stmt: S, actor: Actor, col: Any, warehouse_id: uuid.UUID | None
) -> S:
    if not actor.all_warehouses:
        stmt = stmt.where(col.in_(_ids(actor)))
    if warehouse_id:
        stmt = stmt.where(col == warehouse_id)
    return stmt


def _bucket(c: Any, k: Any) -> Bucket:
    return Bucket(crates=int(c or 0), kg=Decimal(k or 0))


def _grouped(
    db: Session,
    actor: Actor,
    warehouse_id: uuid.UUID | None,
    product_id: uuid.UUID | None,
    key: Any,
    *extra_joins: Any,
) -> list[tuple[Any, bool, int, Decimal, int]]:
    stmt = (
        select(
            key,
            InventoryBalance.is_quarantine,
            func.sum(InventoryBalance.crates),
            func.sum(InventoryBalance.kg),
            func.count(func.distinct(InventoryBalance.batch_id)),
        )
        .join(Batch, Batch.id == InventoryBalance.batch_id)
        .where((InventoryBalance.crates > 0) | (InventoryBalance.kg > 0))
        .group_by(key, InventoryBalance.is_quarantine)
    )
    for j in extra_joins:
        stmt = stmt.join(*j)
    stmt = _scoped(stmt, actor, InventoryBalance.warehouse_id, warehouse_id)
    if product_id:
        stmt = stmt.where(InventoryBalance.product_id == product_id)
    return [(r[0], r[1], int(r[2] or 0), Decimal(r[3] or 0), int(r[4])) for r in db.execute(stmt)]


def _rows(
    data: list[tuple[Any, bool, int, Decimal, int]], labels: dict[Any, tuple[str, str | None]]
) -> list[GroupRow]:
    acc: dict[Any, dict[str, Any]] = {}
    for key, quar, c, k, n in data:
        r = acc.setdefault(key, {"sc": 0, "sk": ZERO, "qc": 0, "qk": ZERO, "n": 0})
        if quar:
            r["qc"] += c
            r["qk"] += k
        else:
            r["sc"] += c
            r["sk"] += k
        r["n"] += n
    out = [
        GroupRow(
            key=key if isinstance(key, uuid.UUID) else uuid.uuid5(uuid.NAMESPACE_OID, str(key)),
            label=labels.get(key, (str(key), None))[0],
            sub_label=labels.get(key, (str(key), None))[1],
            saleable_crates=v["sc"],
            saleable_kg=v["sk"],
            quarantine_crates=v["qc"],
            quarantine_kg=v["qk"],
            batches=v["n"],
        )
        for key, v in acc.items()
    ]
    return sorted(out, key=lambda r: (-(r.saleable_kg + r.quarantine_kg), r.label))


def _doc_count(db: Session, stmt: Select[Any]) -> int:
    return int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)


def dashboard(
    db: Session, actor: Actor, *, warehouse_id: uuid.UUID | None, product_id: uuid.UUID | None
) -> Dashboard:
    if warehouse_id and not actor.can_access_warehouse(warehouse_id):
        raise Forbidden("You do not have access to this warehouse.")
    summary = stock.stock_summary(db, actor, warehouse_id=warehouse_id, product_id=product_id)

    def total(field: str) -> Bucket:
        return Bucket(
            crates=sum(getattr(r, f"{field}_crates") for r in summary),
            kg=sum((getattr(r, f"{field}_kg") for r in summary), ZERO),
        )

    in_use = _scoped(
        select(
            func.count(func.distinct(InventoryBalance.batch_id)),
            func.count(func.distinct(InventoryBalance.location_id)),
        ).where((InventoryBalance.crates > 0) | (InventoryBalance.kg > 0)),
        actor,
        InventoryBalance.warehouse_id,
        warehouse_id,
    )
    if product_id:
        in_use = in_use.where(InventoryBalance.product_id == product_id)
    batches_n, locations_n = db.execute(in_use).one()

    # Groupings
    by_product = _grouped(db, actor, warehouse_id, product_id, InventoryBalance.product_id)
    by_grade = _grouped(db, actor, warehouse_id, product_id, Batch.grade_id)
    by_wh = _grouped(db, actor, warehouse_id, product_id, InventoryBalance.warehouse_id)
    zone = func.concat(
        func.cast(InventoryBalance.warehouse_id, WarehouseLocation.full_code.type),
        "|",
        func.split_part(WarehouseLocation.full_code, "-", 1),
    )
    by_zone = _grouped(
        db,
        actor,
        warehouse_id,
        product_id,
        zone,
        (WarehouseLocation, WarehouseLocation.id == InventoryBalance.location_id),
    )
    products = {p.id: p for p in db.scalars(select(Product))}
    grades = {g.id: g for g in db.scalars(select(ProductGrade))}
    whs = {w.id: w for w in db.scalars(select(Warehouse))}
    zone_labels: dict[Any, tuple[str, str | None]] = {}
    for key, *_ in by_zone:
        wh_id, code = str(key).split("|", 1)
        zone_labels[key] = (code, whs[uuid.UUID(wh_id)].code)

    # Workflow queues (scoped like their lists)
    def tr(status: str) -> int:
        stmt = select(StockTransfer.id).where(StockTransfer.status == status)
        if not actor.all_warehouses:
            ids = _ids(actor)
            stmt = stmt.where(
                StockTransfer.source_warehouse_id.in_(ids)
                | StockTransfer.dest_warehouse_id.in_(ids)
            )
        if warehouse_id:
            stmt = stmt.where(
                (StockTransfer.source_warehouse_id == warehouse_id)
                | (StockTransfer.dest_warehouse_id == warehouse_id)
            )
        return _doc_count(db, stmt)

    def doc(model: Any, status: str) -> int:
        stmt = _scoped(
            select(model.id).where(model.status == status), actor, model.warehouse_id, warehouse_id
        )
        return _doc_count(db, stmt)

    since = utcnow() - timedelta(days=30)
    waste_stmt = _scoped(
        select(
            func.sum(InventoryMovement.crates_delta), func.sum(InventoryMovement.kg_delta)
        ).where(
            InventoryMovement.movement_type == "WASTAGE", InventoryMovement.occurred_at >= since
        ),
        actor,
        InventoryMovement.warehouse_id,
        warehouse_id,
    )
    if product_id:
        waste_stmt = waste_stmt.where(InventoryMovement.product_id == product_id)
    wc, wk = db.execute(waste_stmt).one()
    recent, _ = stock.list_movements(
        db,
        actor,
        batch_id=None,
        warehouse_id=warehouse_id,
        product_id=product_id,
        movement_type=None,
        page=1,
        page_size=10,
    )
    return Dashboard(
        totals=DashboardTotals(
            saleable=total("saleable"),
            quarantine=total("quarantine"),
            in_transit=total("in_transit"),
            pending_putaway=total("pending_putaway"),
            pending_quarantine=total("pending_quarantine"),
            pending_inspection=total("pending_inspection"),
            batches_in_stock=int(batches_n or 0),
            locations_in_use=int(locations_n or 0),
        ),
        by_product=_rows(by_product, {k: (p.name, p.sku) for k, p in products.items()}),
        by_grade=_rows(
            by_grade,
            {k: (g.name, g.code) for k, g in grades.items()},
        ),  # fmt: skip
        by_warehouse=_rows(by_wh, {k: (w.name, w.code) for k, w in whs.items()}),
        by_zone=_rows(by_zone, zone_labels),
        pending=PendingCounts(
            transfers_pending_approval=tr("PENDING_APPROVAL"),
            transfers_approved=tr("APPROVED"),
            transfers_in_transit=tr("IN_TRANSIT"),
            adjustments_pending_approval=doc(StockAdjustment, "PENDING_APPROVAL"),
            adjustments_approved=doc(StockAdjustment, "APPROVED"),
            wastage_pending_approval=doc(WastageRecord, "PENDING_APPROVAL"),
            wastage_approved=doc(WastageRecord, "APPROVED"),
            counts_open=doc(StockCount, "OPEN"),
            counts_submitted=doc(StockCount, "SUBMITTED"),
        ),
        wastage_applied_30d=Bucket(crates=-int(wc or 0), kg=-Decimal(wk or 0)),
        recent_movements=recent,
    )


def location_stock(
    db: Session,
    actor: Actor,
    *,
    warehouse_id: uuid.UUID,
    product_id: uuid.UUID | None,
    grade_id: uuid.UUID | None,
    include_empty: bool,
) -> list[LocationStock]:
    """Every location of a warehouse with the stock in it (zones/racks roll up children)."""
    if not actor.can_access_warehouse(warehouse_id):
        raise Forbidden("You do not have access to this warehouse.")
    wh = db.get(Warehouse, warehouse_id)
    if wh is None:
        raise Unprocessable("Warehouse not found.", field="warehouse_id")
    locs = list(
        db.scalars(
            select(WarehouseLocation)
            .where(WarehouseLocation.warehouse_id == warehouse_id)
            .order_by(WarehouseLocation.full_code)
        )
    )
    stmt = (
        select(
            InventoryBalance.location_id,
            InventoryBalance.batch_id,
            InventoryBalance.crates,
            InventoryBalance.kg,
        )
        .join(Batch, Batch.id == InventoryBalance.batch_id)
        .where(
            InventoryBalance.warehouse_id == warehouse_id,
            (InventoryBalance.crates > 0) | (InventoryBalance.kg > 0),
        )
    )
    if product_id:
        stmt = stmt.where(InventoryBalance.product_id == product_id)
    if grade_id:
        stmt = stmt.where(Batch.grade_id == grade_id)
    by_id = {loc.id: loc for loc in locs}
    agg: dict[uuid.UUID, dict[str, Any]] = {loc.id: {"c": 0, "k": ZERO, "b": set()} for loc in locs}
    for loc_id, batch_id, c, k in db.execute(stmt):
        node: WarehouseLocation | None = by_id.get(loc_id)
        while node is not None:  # roll up into every ancestor
            a = agg[node.id]
            a["c"] += c
            a["k"] += k
            a["b"].add(batch_id)
            node = by_id.get(node.parent_id) if node.parent_id else None
    out = []
    for loc in locs:
        a = agg[loc.id]
        if not include_empty and not a["c"] and not a["k"]:
            continue
        parent = by_id.get(loc.parent_id) if loc.parent_id else None
        out.append(
            LocationStock(
                location=stock._loc(loc),
                warehouse=Ref.model_validate(wh),
                parent_code=parent.full_code if parent else None,
                is_active=loc.is_active,
                crates=a["c"],
                kg=a["k"],
                batches=len(a["b"]),
                saleable=loc.location_type != "QUARANTINE",
            )
        )
    return out
