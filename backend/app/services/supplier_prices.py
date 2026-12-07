"""Dealer (supplier) prices for products: record, history, latest price and comparison.

Rules:
- A price is never edited or deleted. Recording a new price adds a row, so earlier prices stay
  in the history.
- A dealer "supplies" a product when at least one price has been recorded for the pair.
- The latest row of a pair is the dealer's current price; the row before it is the previous price.
- Comparison ("lowest") only considers ACTIVE dealers, so a deactivated dealer is never
  recommended. Its prices are still shown and kept.
"""

import uuid
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.models.identity import User
from app.models.master import Product, Supplier, SupplierPrice
from app.schemas.stock import (
    CurrentPriceOut,
    PriceDealer,
    PriceProduct,
    SupplierPriceCreate,
    SupplierPriceOut,
)
from app.services import audit
from app.services.audit import AuditAction
from app.services.errors import Unprocessable
from app.services.idempotency import WriteContext


def _out(row: SupplierPrice, recorded_by_name: str | None) -> SupplierPriceOut:
    return SupplierPriceOut(
        id=row.id,
        supplier=PriceDealer.model_validate(row.supplier),
        product=PriceProduct.model_validate(row.product),
        unit_price=row.unit_price,
        recorded_at=row.recorded_at,
        recorded_by_name=recorded_by_name,
        notes=row.notes,
    )


def _require(obj: Product | Supplier | None, field: str, label: str) -> None:
    if obj is None:
        raise Unprocessable(f"{label} does not exist.", field=field)
    if not obj.is_active:
        raise Unprocessable(f"{label} is inactive. Reactivate it first.", field=field)


def record(w: WriteContext, body: SupplierPriceCreate) -> SupplierPriceOut:
    """Record a dealer's price for a product (a new history row)."""
    _require(w.db.get(Supplier, body.supplier_id), "supplier_id", "Dealer")
    _require(w.db.get(Product, body.product_id), "product_id", "Product")
    row = SupplierPrice(
        supplier_id=body.supplier_id,
        product_id=body.product_id,
        unit_price=body.unit_price,
        notes=body.notes,
        recorded_by=w.actor.id,
        # Wall-clock time (not the transaction start), so two prices saved in one transaction
        # still have a defined order.
        recorded_at=datetime.now(UTC),
    )
    w.db.add(row)
    w.db.flush()
    w.db.refresh(row)
    audit.record(
        w.db, action=AuditAction.CREATE, entity_type="supplier_price", entity_id=row.id,
        actor_id=w.actor.id, meta=w.meta, after=audit.snapshot(row),
    )  # fmt: skip
    return _out(row, w.actor.user.full_name)


def history(
    db: Session,
    *,
    product_id: uuid.UUID | None,
    supplier_id: uuid.UUID | None,
    page: int,
    page_size: int,
) -> tuple[list[SupplierPriceOut], int]:
    """Every recorded price, newest first."""
    stmt = select(SupplierPrice, User.full_name).outerjoin(
        User, User.id == SupplierPrice.recorded_by
    )
    if product_id:
        stmt = stmt.where(SupplierPrice.product_id == product_id)
    if supplier_id:
        stmt = stmt.where(SupplierPrice.supplier_id == supplier_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(
        stmt.order_by(SupplierPrice.recorded_at.desc(), SupplierPrice.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    return [_out(r, name) for r, name in rows], total


def current(
    db: Session, *, product_id: uuid.UUID | None, supplier_id: uuid.UUID | None
) -> list[CurrentPriceOut]:
    """Latest price per (dealer, product), with the previous price and a comparison against the
    cheapest active dealer for the same product. Sorted by product, then cheapest first."""
    ranked = select(
        SupplierPrice.id,
        SupplierPrice.supplier_id,
        SupplierPrice.product_id,
        SupplierPrice.unit_price,
        SupplierPrice.recorded_at,
        func.row_number()
        .over(
            partition_by=(SupplierPrice.supplier_id, SupplierPrice.product_id),
            order_by=(SupplierPrice.recorded_at.desc(), SupplierPrice.id.desc()),
        )
        .label("rn"),
        func.count()
        .over(partition_by=(SupplierPrice.supplier_id, SupplierPrice.product_id))
        .label("n"),
    )
    # The comparison needs every dealer of the products in scope, so a dealer filter narrows
    # the PRODUCTS first and the rows afterwards.
    if product_id:
        ranked = ranked.where(SupplierPrice.product_id == product_id)
    if supplier_id:
        ranked = ranked.where(
            SupplierPrice.product_id.in_(
                select(SupplierPrice.product_id).where(SupplierPrice.supplier_id == supplier_id)
            )
        )
    r = ranked.subquery()
    latest, prev = r.alias("latest"), r.alias("prev")
    rows = db.execute(
        select(
            latest.c.supplier_id,
            latest.c.product_id,
            latest.c.unit_price,
            latest.c.recorded_at,
            latest.c.n,
            prev.c.unit_price,
        )  # fmt: skip
        .outerjoin(
            prev,
            and_(
                prev.c.supplier_id == latest.c.supplier_id,
                prev.c.product_id == latest.c.product_id,
                prev.c.rn == 2,
            ),
        )
        .where(latest.c.rn == 1)
    ).all()
    if not rows:
        return []

    suppliers = {
        s.id: s for s in db.scalars(select(Supplier).where(Supplier.id.in_({x[0] for x in rows})))
    }
    products = {
        p.id: p for p in db.scalars(select(Product).where(Product.id.in_({x[1] for x in rows})))
    }

    lowest: dict[uuid.UUID, Decimal] = {}
    for sid, pid, price, *_ in rows:
        if suppliers[sid].is_active and (pid not in lowest or price < lowest[pid]):
            lowest[pid] = price

    by_product: dict[uuid.UUID, list[CurrentPriceOut]] = defaultdict(list)
    for sid, pid, price, recorded_at, n, previous in rows:
        if supplier_id and sid != supplier_id:
            continue
        low = lowest.get(pid)
        active = suppliers[sid].is_active
        by_product[pid].append(
            CurrentPriceOut(
                supplier=PriceDealer.model_validate(suppliers[sid]),
                product=PriceProduct.model_validate(products[pid]),
                unit_price=price,
                recorded_at=recorded_at,
                previous_price=previous,
                change=None if previous is None else price - previous,
                is_lowest=active and low is not None and price == low,
                above_lowest=None if low is None or not active else price - low,
                price_count=n,
            )
        )
    out: list[CurrentPriceOut] = []
    for pid in sorted(by_product, key=lambda p: products[p].name.lower()):
        out.extend(
            sorted(
                by_product[pid],
                key=lambda c: (not c.supplier.is_active, c.unit_price, c.supplier.name.lower()),
            )
        )
    return out
