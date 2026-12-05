"""Real concurrent putaways (separate connections and threads, committed transactions)."""

import threading
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.security import hash_password
from app.core.time import utcnow
from app.models.identity import Role, User
from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.master import Product, ProductGrade, Supplier
from app.models.procurement import GoodsReceipt, GoodsReceiptItem, PurchaseOrder, PurchaseOrderItem
from app.models.quality import Batch, InspectionResult, QualityInspection
from app.models.warehouse import Warehouse, WarehouseLocation
from app.schemas.inventory import PutawayLineIn
from app.services import auth as auth_service
from app.services import inventory, stock
from app.services.context import RequestMeta
from app.services.errors import DomainError
from app.services.idempotency import WriteContext


@pytest.fixture
def factory(migrated_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=migrated_engine, expire_on_commit=False)


def _setup(factory: sessionmaker[Session]) -> dict[str, Any]:
    """A verified, inspected batch of 100 crates / 1000 kg awaiting putaway, plus two bins."""
    tag = uuid.uuid4().hex[:6].upper()
    with factory() as db:
        role = db.scalar(select(Role).where(Role.code == "WAREHOUSE_STAFF"))
        grade = db.scalar(select(ProductGrade).where(ProductGrade.code == "A"))
        assert role and grade
        users = [User(email=f"p{i}-{tag.lower()}@test.local", full_name=f"Putaway {i}", password_hash=hash_password("x1x1x1x1x1x1"),
                      role=role, all_warehouses=True) for i in range(2)]  # fmt: skip
        wh = Warehouse(code=f"IC{tag}", name="Concurrency WH")
        sup = Supplier(code=f"IS{tag}", name="Supplier")
        prod = Product(sku=f"IP{tag}", name="Orange")
        db.add_all([*users, wh, sup, prod])
        db.flush()
        zone = WarehouseLocation(
            warehouse_id=wh.id, location_type="ZONE", code="Z1", full_code="Z1"
        )
        db.add(zone)
        db.flush()
        rack = WarehouseLocation(
            warehouse_id=wh.id,
            parent_id=zone.id,
            parent_type="ZONE",
            location_type="RACK",
            code="R1",
            full_code="Z1-R1",
        )
        db.add(rack)
        db.flush()
        bins = [
            WarehouseLocation(
                warehouse_id=wh.id,
                parent_id=rack.id,
                parent_type="RACK",
                location_type="BIN",
                code=f"B{i}",
                full_code=f"Z1-R1-B{i}",
            )
            for i in (1, 2)
        ]
        db.add_all(bins)
        po = PurchaseOrder(po_number=f"PO-I-{tag}", supplier_id=sup.id, warehouse_id=wh.id, order_date=date(2026, 1, 1),
                           status="FULLY_RECEIVED", created_by=users[0].id, approved_by=users[1].id, approved_at=utcnow())  # fmt: skip
        po.items = [
            PurchaseOrderItem(
                line_no=1,
                product_id=prod.id,
                ordered_crates=100,
                ordered_kg=Decimal(1000),
                received_crates=100,
                received_kg=Decimal(1000),
            )
        ]
        db.add(po)
        db.flush()
        grn = GoodsReceipt(grn_number=f"GRN-I-{tag}", po_id=po.id, supplier_id=sup.id, warehouse_id=wh.id, received_at=utcnow(),
                           received_by=users[0].id, created_by=users[0].id, status="VERIFIED", verified_at=utcnow(), verified_by=users[1].id)  # fmt: skip
        grn.items = [
            GoodsReceiptItem(
                line_no=1,
                po_id=po.id,
                po_item_id=po.items[0].id,
                product_id=prod.id,
                received_crates=100,
                weight_method="NET",
                net_kg=Decimal(1000),
            )
        ]
        db.add(grn)
        db.flush()
        insp = QualityInspection(inspection_number=f"QC-I-{tag}", grn_id=grn.id, grn_item_id=grn.items[0].id, product_id=prod.id,
                                 supplier_id=sup.id, warehouse_id=wh.id, status="COMPLETED", inspected_at=utcnow(), inspector_id=users[0].id,
                                 created_by=users[0].id, completed_at=utcnow(), completed_by=users[0].id)  # fmt: skip
        insp.results = [
            InspectionResult(
                line_no=1, grade_id=grade.id, is_rejection=False, crates=100, kg=Decimal(1000)
            )
        ]
        db.add(insp)
        db.flush()
        batch = Batch(batch_code=f"IC{tag}-SRV-000000-0001", product_id=prod.id, grade_id=grade.id, supplier_id=sup.id, warehouse_id=wh.id,
                      po_id=po.id, po_item_id=po.items[0].id, grn_id=grn.id, grn_item_id=grn.items[0].id, inspection_id=insp.id,
                      inspection_result_id=insp.results[0].id, is_quarantine=False, initial_crates=100, initial_kg=Decimal(1000),
                      unassigned_crates=100, unassigned_kg=Decimal(1000), received_at=utcnow(), received_date=date.today(), created_by=users[0].id)  # fmt: skip
        db.add(batch)
        db.commit()
        return {"users": [u.id for u in users], "batch": batch.id, "bins": [b.id for b in bins]}


def _run(
    factory: sessionmaker[Session],
    jobs: list[tuple[uuid.UUID, uuid.UUID, int, str]],
    batch_id: uuid.UUID,
) -> list[Any]:
    barrier = threading.Barrier(len(jobs))
    results: list[Any] = []

    def work(user_id: uuid.UUID, bin_id: uuid.UUID, crates: int, kg: str) -> None:
        with factory() as db:
            user = db.get(User, user_id)
            assert user is not None
            w = WriteContext(db=db, actor=auth_service.build_actor(user, uuid.uuid4()), meta=RequestMeta(),
                             idempotency_key=uuid.uuid4(), method="POST", path="/putaways", request_hash="t")  # fmt: skip
            barrier.wait()
            try:
                lines = [PutawayLineIn(location_id=bin_id, crates=crates, kg=Decimal(kg))]
                resp = w.run(
                    201, lambda: stock.putaway_out(db, inventory.putaway(w, batch_id, lines, None))
                )
                results.append(("ok", resp.status_code))
            except DomainError as exc:
                results.append((type(exc).__name__, exc.message))

    threads = [threading.Thread(target=work, args=j) for j in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(not t.is_alive() for t in threads), "deadlock"
    return results


def test_concurrent_putaways_cannot_over_assign(factory: sessionmaker[Session]) -> None:
    s = _setup(factory)
    u, b = s["users"], s["bins"]
    results = _run(factory, [(u[0], b[0], 60, "600"), (u[1], b[1], 60, "600")], s["batch"])
    assert sorted(r[0] for r in results) == ["Unprocessable", "ok"], results
    with factory() as db:
        batch = db.get(Batch, s["batch"])
        assert batch is not None and (batch.unassigned_crates, batch.unassigned_kg) == (
            40,
            Decimal("400.000"),
        )
        located = db.scalar(
            select(func.sum(InventoryBalance.crates)).where(InventoryBalance.batch_id == s["batch"])
        )
        moves = db.scalar(
            select(func.count())
            .select_from(InventoryMovement)
            .where(InventoryMovement.batch_id == s["batch"])
        )
        assert (located, moves) == (60, 1)


def test_concurrent_putaways_into_same_bin_lose_nothing(factory: sessionmaker[Session]) -> None:
    s = _setup(factory)
    u, b = s["users"], s["bins"]
    results = _run(factory, [(u[0], b[0], 30, "300"), (u[1], b[0], 40, "400")], s["batch"])
    assert [r[0] for r in results] == ["ok", "ok"], results
    with factory() as db:
        bal = db.scalar(select(InventoryBalance).where(InventoryBalance.batch_id == s["batch"]))
        batch = db.get(Batch, s["batch"])
        assert bal is not None and batch is not None
        assert (bal.crates, bal.kg) == (70, Decimal("700.000"))
        assert (batch.unassigned_crates, batch.status) == (30, "PARTIALLY_PUT_AWAY")
        after = sorted(
            db.scalars(
                select(InventoryMovement.balance_after_crates).where(
                    InventoryMovement.batch_id == s["batch"]
                )
            )
        )
        assert after in ([30, 70], [40, 70])  # second movement saw the first's committed balance
