"""Builders for Phase 5 tests.

Batches are created with controlled dates (supplier best-before, estimated expiry, received
time) on one verified PO → GRN → inspection chain, then put away through the real putaway
API, so stock enters inventory exactly as in production.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.time import business_today, utcnow
from app.models.master import Customer
from app.models.procurement import GoodsReceipt, GoodsReceiptItem, PurchaseOrder, PurchaseOrderItem
from app.models.quality import Batch, InspectionResult, QualityInspection
from app.models.warehouse import Warehouse
from tests.conftest import login, write_headers
from tests.phase3_helpers import Locations, grades, make_locations, putaway
from tests.procurement_helpers import API, World, make_world

D = Decimal


@dataclass
class Env5:
    world: World
    wh2: Warehouse
    locs: Locations
    locs2: Locations
    customer: Customer
    people: dict[str, dict[str, str]]
    users: dict[str, Any]
    grades: dict[str, Any]
    chain: dict[str, Any] = field(default_factory=dict)
    n: int = 0


def build(client: TestClient, db: Session, make_user: Any, make_warehouse: Any) -> Env5:
    world = make_world(db)
    wh2 = make_warehouse()
    locs = make_locations(db, world.warehouse)
    locs2 = make_locations(db, wh2)
    cust = Customer(
        code=f"C{uuid.uuid4().hex[:6].upper()}",
        name="Lahore Fresh Mart",
        address="12 Mall Road, Lahore",
    )
    db.add(cust)
    db.commit()
    w1, both = [world.warehouse], [world.warehouse, wh2]
    users = {
        "sales": make_user("SALES_STAFF", warehouses=w1),
        "manager": make_user("WAREHOUSE_MANAGER", warehouses=both),
        "manager2": make_user("WAREHOUSE_MANAGER", warehouses=w1),
        "staff": make_user("WAREHOUSE_STAFF", warehouses=w1),
        "staff2": make_user("WAREHOUSE_STAFF", warehouses=[wh2]),
        "inspector": make_user("QUALITY_INSPECTOR", warehouses=w1),
        "admin": make_user("ADMIN", all_warehouses=True),
        "super": make_user("SUPER_ADMIN", all_warehouses=True),
    }
    people = {k: login(client, u) for k, u in users.items()}
    return Env5(world, wh2, locs, locs2, cust, people, users, grades(db))


def _chain(db: Session, e: Env5, wh: Warehouse, product: Any) -> dict[str, Any]:
    key = f"{wh.id}:{product.id}"
    if key in e.chain:
        return dict(e.chain[key])
    u = e.users["manager"].id
    tag = uuid.uuid4().hex[:6].upper()
    po = PurchaseOrder(po_number=f"PO-T-{tag}", supplier_id=e.world.supplier.id, warehouse_id=wh.id,
                       order_date=business_today(), status="FULLY_RECEIVED", created_by=u,
                       approved_by=e.users["admin"].id, approved_at=utcnow())  # fmt: skip
    po.items = [PurchaseOrderItem(line_no=1, product_id=product.id, ordered_kg=D(100000))]
    db.add(po)
    db.flush()
    grn = GoodsReceipt(grn_number=f"GRN-T-{tag}", po_id=po.id, supplier_id=e.world.supplier.id, warehouse_id=wh.id,
                       received_at=utcnow(), received_by=u, created_by=u, status="VERIFIED",
                       verified_at=utcnow(), verified_by=e.users["admin"].id)  # fmt: skip
    grn.items = [GoodsReceiptItem(line_no=1, po_id=po.id, po_item_id=po.items[0].id, product_id=product.id,
                                  received_crates=10000 if product.track_crates else None,
                                  weight_method="NET", net_kg=D(100000))]  # fmt: skip
    db.add(grn)
    db.flush()
    e.chain[key] = {"po": po, "grn": grn}
    return dict(e.chain[key])


def make_batch(
    client: TestClient,
    db: Session,
    e: Env5,
    *,
    bin_: Any,
    crates: int | None,
    kg: str,
    grade: str = "A",
    best_before: date | None = None,
    estimated: date | None = None,
    received_days_ago: int = 0,
    warehouse: Warehouse | None = None,
    product: Any = None,
    quarantine: bool = False,
    put_away: tuple[int | None, str] | None = None,
) -> str:
    """Create a batch with the given dates and put (all, or `put_away`) of it into `bin_`."""
    wh = warehouse or e.world.warehouse
    product = product or e.world.orange
    c = _chain(db, e, wh, product)
    e.n += 1
    g = e.grades["REJECTED" if quarantine else grade]
    u = e.users["manager"].id
    # One inspection per test batch (an inspection has one result per grade).
    insp = QualityInspection(
        inspection_number=f"QC-T-{uuid.uuid4().hex[:8].upper()}",
        grn_id=c["grn"].id,
        grn_item_id=c["grn"].items[0].id,
        product_id=product.id,
        supplier_id=e.world.supplier.id,
        warehouse_id=wh.id,
        status="COMPLETED",
        inspected_at=utcnow(),
        inspector_id=u,
        created_by=u,
        completed_at=utcnow(),
        completed_by=u,
    )
    db.add(insp)
    db.flush()
    res = InspectionResult(inspection_id=insp.id, line_no=1, grade_id=g.id,
                           is_rejection=quarantine, crates=crates, kg=D(kg),
                           rejection_reason="Split skins" if quarantine else None)  # fmt: skip
    db.add(res)
    db.flush()
    received = utcnow() - timedelta(days=received_days_ago)
    b = Batch(
        batch_code=f"{wh.code}-SRV-{e.n:04d}-{uuid.uuid4().hex[:4].upper()}", product_id=product.id,
        grade_id=g.id, supplier_id=e.world.supplier.id, warehouse_id=wh.id, po_id=c["po"].id,
        po_item_id=c["po"].items[0].id, grn_id=c["grn"].id, grn_item_id=c["grn"].items[0].id,
        inspection_id=insp.id, inspection_result_id=res.id, is_quarantine=quarantine,
        initial_crates=crates, initial_kg=D(kg), unassigned_crates=crates or 0, unassigned_kg=D(kg),
        received_at=received, received_date=(business_today() - timedelta(days=received_days_ago)),
        supplier_best_before=best_before, estimated_expiry_date=estimated, created_by=e.users["manager"].id,
    )  # fmt: skip
    db.add(b)
    db.commit()
    pc, pk = put_away if put_away else (crates or 0, kg)
    if pc or D(pk):
        h = e.people["staff"] if wh.id == e.world.warehouse.id else e.people["staff2"]
        r = putaway(client, h, str(b.id), [(bin_, pc or 0, pk)])
        assert r.status_code == 201, r.text
    return str(b.id)


def post(
    client: TestClient,
    h: dict[str, str],
    path: str,
    body: dict[str, Any] | None = None,
    key: str | None = None,
) -> Any:
    return client.post(f"{API}{path}", json=body, headers=write_headers(h, key))


def get(client: TestClient, h: dict[str, str], path: str, **params: Any) -> Any:
    r = client.get(f"{API}{path}", params=params, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def order_body(e: Env5, lines: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
    return {"customer_id": str(e.customer.id), "warehouse_id": str(kw.pop("warehouse_id", e.world.warehouse.id)),
            "lines": lines, **kw}  # fmt: skip


def line(
    e: Env5,
    crates: int | None = None,
    kg: str | None = None,
    grade: str | None = "A",
    product: Any = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {"product_id": str((product or e.world.orange).id)}
    if grade:
        out["grade_id"] = str(e.grades[grade].id)
    if crates is not None:
        out["ordered_crates"] = crates
    if kg is not None:
        out["ordered_kg"] = kg
    return out


def confirmed_order(
    client: TestClient, e: Env5, lines: list[dict[str, Any]], **kw: Any
) -> dict[str, Any]:
    """Created + submitted by Sales, confirmed by a manager."""
    r = post(client, e.people["sales"], "/sales-orders", order_body(e, lines, submit=True, **kw))
    assert r.status_code == 201, r.text
    r = post(client, e.people["manager"], f"/sales-orders/{r.json()['id']}/confirm")
    assert r.status_code == 200, r.text
    return dict(r.json())


def allocated_order(
    client: TestClient, e: Env5, lines: list[dict[str, Any]], **kw: Any
) -> tuple[dict[str, Any], dict[str, Any]]:
    o = confirmed_order(client, e, lines, **kw)
    r = post(client, e.people["manager"], f"/sales-orders/{o['id']}/allocate")
    assert r.status_code == 200, r.text
    return o, dict(r.json())


def balance(db: Session, batch_id: str, loc: Any) -> tuple[int, Decimal, int, Decimal]:
    from app.models.inventory import InventoryBalance  # noqa: PLC0415

    db.expire_all()
    b = db.scalar(select(InventoryBalance).where(InventoryBalance.batch_id == uuid.UUID(batch_id),
                                                 InventoryBalance.location_id == loc.id))  # fmt: skip
    return (b.crates, b.kg, b.reserved_crates, b.reserved_kg) if b else (0, D(0), 0, D(0))


def batch_code(db: Session, batch_id: str) -> str:
    b = db.get(Batch, uuid.UUID(batch_id))
    assert b is not None
    return b.batch_code


def picked_and_ready(
    client: TestClient,
    e: Env5,
    order_id: str,
    picks: dict[str, tuple[int, str]] | None = None,
    short_resolution: str = "RELEASE_SHORTFALL",
) -> dict[str, Any]:
    """Generate a task, assign it to staff, scan + pick each line fully (or per `picks`, keyed
    by batch code; a short pick is reported as a SHORTAGE exception and resolved by the
    manager with `short_resolution`), and complete it."""
    t = post(client, e.people["manager"], f"/sales-orders/{order_id}/picking-tasks")
    assert t.status_code == 201, t.text
    tid = t.json()["id"]
    a = post(
        client,
        e.people["manager"],
        f"/picking-tasks/{tid}/assign",
        {"user_id": str(e.users["staff"].id)},
    )
    assert a.status_code == 200, a.text
    assert post(client, e.people["staff"], f"/picking-tasks/{tid}/start").status_code == 200
    for pl in t.json()["lines"]:
        base = f"/picking-tasks/{tid}/lines/{pl['id']}"
        code = pl["batch"]["batch_code"]
        s = post(client, e.people["staff"], f"{base}/scan", {"code": code})
        assert s.status_code == 200 and s.json()["matched"], s.text
        c, k = (picks or {}).get(code, (pl["to_pick_crates"] or 0, pl["to_pick_kg"] or "0"))
        r = post(client, e.people["staff"], f"{base}/pick", {"picked_crates": c, "picked_kg": k})
        assert r.status_code == 200, r.text
        now = next(x for x in r.json()["lines"] if x["id"] == pl["id"])
        if now["status"] == "PARTIALLY_PICKED":
            x = post(
                client,
                e.people["staff"],
                f"{base}/exceptions",
                {"exception_type": "SHORTAGE", "notes": "Less than reserved in the bin"},
            )
            exc = next(v for v in x.json()["exceptions"] if v["status"] == "OPEN")
            rr = post(
                client,
                e.people["manager"],
                f"/picking-exceptions/{exc['id']}/resolve",
                {"resolution": short_resolution, "notes": "Checked by supervisor"},
            )
            assert rr.status_code == 200, rr.text
    done = post(client, e.people["staff"], f"/picking-tasks/{tid}/complete")
    assert done.status_code == 200, done.text
    return dict(done.json())
