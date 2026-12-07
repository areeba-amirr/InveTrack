"""Simplified stock system, Phase 2: migration 0009 schema rules and the stock dashboard."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.identity import User
from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.master import Product, Supplier, SupplierPrice
from app.models.quality import Batch
from app.models.warehouse import Warehouse
from tests.conftest import login
from tests.phase3_helpers import Locations, make_locations
from tests.procurement_helpers import create_po, make_world, po_body

API = "/api/v1"


def _direct_batch(
    db: Session,
    *,
    product: Product,
    supplier: Supplier,
    wh: Warehouse,
    locs: Locations,
    qty: int,
    actor: User,
    price: str = "100.00",
) -> Batch:
    """A batch as Stock In will create it: no grade / PO / GRN / inspection links."""
    now = datetime.now(UTC)
    batch = Batch(
        batch_code=f"SI-{uuid.uuid4().hex[:8].upper()}",
        product_id=product.id,
        supplier_id=supplier.id,
        warehouse_id=wh.id,
        is_quarantine=False,
        status="PUT_AWAY",
        initial_crates=qty,
        initial_kg=Decimal("0"),
        received_at=now,
        received_date=date.today(),
        unit_price=Decimal(price),
        created_by=actor.id,
    )
    db.add(batch)
    db.flush()
    db.add(
        InventoryBalance(
            batch_id=batch.id,
            is_quarantine=False,
            warehouse_id=wh.id,
            location_id=locs.bin1.id,
            location_type="BIN",
            product_id=product.id,
            crates=qty,
            kg=Decimal("0"),
        )
    )
    db.add(
        InventoryMovement(
            movement_type="STOCK_IN",
            batch_id=batch.id,
            product_id=product.id,
            warehouse_id=wh.id,
            location_id=locs.bin1.id,
            crates_delta=qty,
            kg_delta=Decimal("0"),
            balance_after_crates=qty,
            balance_after_kg=Decimal("0"),
            reference_type="BATCH",
            reference_id=batch.id,
            dedupe_key=f"stock_in:{batch.id}",
            actor_id=actor.id,
            idempotency_key=uuid.uuid4(),
        )
    )
    db.commit()
    return batch


@pytest.fixture
def env(db: Session, make_user: Any) -> dict[str, Any]:
    w = make_world(db)
    locs = make_locations(db, w.warehouse)
    admin = make_user("SUPER_ADMIN", all_warehouses=True)
    motor = Product(sku=f"MOT{uuid.uuid4().hex[:5].upper()}", name="Industrial Motor",
                    unit="pcs", min_stock_level=10, reorder_qty=20, barcode=f"590{uuid.uuid4().int % 10**10:010d}")  # fmt: skip
    belt = Product(sku=f"BLT{uuid.uuid4().hex[:5].upper()}", name="Drive Belt", unit="box",
                   min_stock_level=0)  # fmt: skip
    db.add_all([motor, belt])
    db.commit()
    return {"w": w, "locs": locs, "admin": admin, "motor": motor, "belt": belt}


# ------------------------------------------------------------------ migration 0009 schema rules


def test_product_defaults_and_rules(db: Session) -> None:
    p = Product(sku=f"P{uuid.uuid4().hex[:6].upper()}", name="Widget")
    db.add(p)
    db.flush()
    db.refresh(p)
    assert (p.unit, p.min_stock_level, p.reorder_qty, p.barcode) == ("pcs", 0, 1, None)

    for bad in ({"min_stock_level": -1}, {"reorder_qty": 0}, {"barcode": "has space"}):
        with db.begin_nested(), pytest.raises(IntegrityError):
            db.add(Product(sku=f"P{uuid.uuid4().hex[:6].upper()}", name="Bad", **bad))
            db.flush()


def test_barcode_unique_but_optional(db: Session) -> None:
    code = f"400{uuid.uuid4().int % 10**10:010d}"
    db.add_all([Product(sku=f"A{uuid.uuid4().hex[:6].upper()}", name="No barcode 1"),
                Product(sku=f"B{uuid.uuid4().hex[:6].upper()}", name="No barcode 2"),
                Product(sku=f"C{uuid.uuid4().hex[:6].upper()}", name="With barcode", barcode=code)])  # fmt: skip
    db.flush()  # several products without a barcode are fine
    with db.begin_nested(), pytest.raises(IntegrityError):
        db.add(Product(sku=f"D{uuid.uuid4().hex[:6].upper()}", name="Duplicate", barcode=code))
        db.flush()


def test_direct_batch_and_stock_in_movement_accepted(db: Session, env: dict[str, Any]) -> None:
    batch = _direct_batch(db, product=env["motor"], supplier=env["w"].supplier,
                          wh=env["w"].warehouse, locs=env["locs"], qty=5, actor=env["admin"])  # fmt: skip
    db.refresh(batch)
    assert batch.po_id is None and batch.grn_id is None and batch.inspection_id is None
    assert batch.unit_price == Decimal("100.00")


def test_movement_sign_rules_for_new_types(db: Session, env: dict[str, Any]) -> None:
    batch = _direct_batch(db, product=env["motor"], supplier=env["w"].supplier,
                          wh=env["w"].warehouse, locs=env["locs"], qty=5, actor=env["admin"])  # fmt: skip
    for mtype, delta in (("STOCK_IN", -1), ("STOCK_OUT", 1)):
        with db.begin_nested(), pytest.raises(IntegrityError):
            db.add(InventoryMovement(
                movement_type=mtype, batch_id=batch.id, product_id=batch.product_id,
                warehouse_id=batch.warehouse_id, location_id=env["locs"].bin1.id,
                crates_delta=delta, kg_delta=Decimal("0"), balance_after_crates=5,
                balance_after_kg=Decimal("0"), reference_type="BATCH", reference_id=batch.id,
                dedupe_key=f"bad:{uuid.uuid4()}", actor_id=env["admin"].id,
                idempotency_key=uuid.uuid4(),
            ))  # fmt: skip
            db.flush()


def test_supplier_price_rows(db: Session, env: dict[str, Any]) -> None:
    db.add(SupplierPrice(supplier_id=env["w"].supplier.id, product_id=env["motor"].id,
                         unit_price=Decimal("5000.00"), recorded_by=env["admin"].id))  # fmt: skip
    db.flush()
    with db.begin_nested(), pytest.raises(IntegrityError):
        db.add(SupplierPrice(supplier_id=env["w"].supplier.id, product_id=env["motor"].id,
                             unit_price=Decimal("-1")))  # fmt: skip
        db.flush()


# ------------------------------------------------------------------------------ dashboard


def _dash(client: TestClient, h: dict[str, str]) -> dict[str, Any]:
    r = client.get(f"{API}/stock/dashboard", headers=h)
    assert r.status_code == 200, r.text
    return dict(r.json())


def test_dashboard_requires_login(client: TestClient) -> None:
    assert client.get(f"{API}/stock/dashboard").status_code == 401


def test_dashboard_figures_come_from_records(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    h = login(client, env["admin"])
    before = _dash(client, h)

    _direct_batch(db, product=env["motor"], supplier=env["w"].supplier, wh=env["w"].warehouse,
                  locs=env["locs"], qty=5, actor=env["admin"])  # fmt: skip
    _direct_batch(db, product=env["belt"], supplier=env["w"].supplier, wh=env["w"].warehouse,
                  locs=env["locs"], qty=3, actor=env["admin"])  # fmt: skip
    create_po(client, h, po_body(env["w"]))  # a DRAFT purchase order

    d = _dash(client, h)
    assert d["total_stock_quantity"] == before["total_stock_quantity"] + 8
    assert d["pending_po_count"] == before["pending_po_count"] + 1
    # Motor: 5 available <= minimum 10 -> low. Belt has no minimum (0) -> never low.
    low = {p["name"]: p for p in d["low_stock"]}
    assert low["Industrial Motor"]["available"] == 5
    assert low["Industrial Motor"]["min_stock_level"] == 10
    assert "Drive Belt" not in low
    # Both rows were written in one test transaction (same timestamp), so check content, not order.
    recent = {(a["product_name"], a["movement_type"], a["quantity"], a["unit"])
              for a in d["recent_activity"][:2]}  # fmt: skip
    assert recent == {
        ("Industrial Motor", "STOCK_IN", 5, "pcs"),
        ("Drive Belt", "STOCK_IN", 3, "box"),
    }


def test_low_stock_includes_exactly_at_minimum(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    _direct_batch(db, product=env["motor"], supplier=env["w"].supplier, wh=env["w"].warehouse,
                  locs=env["locs"], qty=10, actor=env["admin"])  # fmt: skip
    d = _dash(client, login(client, env["admin"]))
    assert "Industrial Motor" in {p["name"] for p in d["low_stock"]}  # 10 <= 10


def test_dashboard_respects_warehouse_access(
    client: TestClient, db: Session, env: dict[str, Any], make_user: Any
) -> None:
    _direct_batch(db, product=env["motor"], supplier=env["w"].supplier, wh=env["w"].warehouse,
                  locs=env["locs"], qty=5, actor=env["admin"])  # fmt: skip
    outsider = make_user("WAREHOUSE_MANAGER", warehouses=[])  # no warehouse assigned
    d = _dash(client, login(client, outsider))
    assert d["total_stock_quantity"] == 0
    assert d["recent_activity"] == []
