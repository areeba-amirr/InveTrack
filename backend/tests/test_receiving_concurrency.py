"""Real concurrency: two verifiers on separate connections, committing for real.

These tests do NOT use the rolled-back `db` fixture: they need genuinely concurrent
transactions to prove the row locks work. Data is created with unique codes in the test
database (which is rebuilt at the start of every test session).
"""

import threading
import uuid
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.permissions import P
from app.core.security import hash_password
from app.models.identity import Permission, Role, User
from app.models.master import Product, Supplier
from app.models.procurement import GoodsReceipt, GoodsReceiptItem, PurchaseOrder, PurchaseOrderItem
from app.models.warehouse import Warehouse
from app.services import auth as auth_service
from app.services import receiving
from app.services.context import RequestMeta
from app.services.errors import DomainError
from app.services.idempotency import WriteContext


@pytest.fixture
def factory(migrated_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=migrated_engine, expire_on_commit=False)


def _setup(factory: sessionmaker[Session], grn_crates: list[int]) -> dict[str, Any]:
    """Approved PO for 100 crates / 1000 kg plus one SUBMITTED GRN per entry in grn_crates.
    The verifier role can verify but NOT authorize over-receipts."""
    tag = uuid.uuid4().hex[:6].upper()
    with factory() as db:
        perms = list(
            db.scalars(
                select(Permission).where(Permission.code.in_([P.GRN_READ, P.GRN_VERIFY, P.PO_READ]))
            )
        )
        role = Role(code=f"CONC_{tag}", name="Concurrency verifier", permissions=perms)
        wh = Warehouse(code=f"C{tag}", name="Concurrency WH")
        users = [
            User(email=f"v{i}-{tag.lower()}@test.local", full_name=f"Verifier {i}", password_hash=hash_password("x1x1x1x1x1x1"),
                 role=role, all_warehouses=True)
            for i in range(2)
        ]  # fmt: skip
        supplier = Supplier(code=f"CS{tag}", name="Concurrency supplier")
        product = Product(sku=f"CP{tag}", name="Orange", track_crates=True, track_weight=True)
        db.add_all([role, wh, supplier, product, *users])
        db.flush()
        po = PurchaseOrder(
            po_number=f"PO-T-{tag}", supplier_id=supplier.id, warehouse_id=wh.id, order_date=date(2026, 1, 1),
            status="APPROVED", created_by=users[0].id, approved_by=users[1].id, approved_at=date(2026, 1, 1),
        )  # fmt: skip
        po.items = [
            PurchaseOrderItem(
                line_no=1, product_id=product.id, ordered_crates=100, ordered_kg=Decimal("1000")
            )
        ]
        db.add(po)
        db.flush()
        grns = []
        for n, crates in enumerate(grn_crates, start=1):
            g = GoodsReceipt(
                grn_number=f"GRN-T-{tag}-{n}", po_id=po.id, supplier_id=supplier.id, warehouse_id=wh.id,
                received_at=po.created_at, received_by=users[0].id, created_by=users[0].id, status="SUBMITTED",
            )  # fmt: skip
            g.items = [GoodsReceiptItem(line_no=1, po_id=po.id, po_item_id=po.items[0].id, product_id=product.id,
                                        received_crates=crates, weight_method="NET", net_kg=Decimal(crates * 10))]  # fmt: skip
            db.add(g)
            grns.append(g)
        db.commit()
        return {
            "user_ids": [u.id for u in users],
            "po_id": po.id,
            "item_id": po.items[0].id,
            "grn_ids": [g.id for g in grns],
        }


def _verify_in_thread(
    factory: sessionmaker[Session],
    user_id: uuid.UUID,
    grn_id: uuid.UUID,
    barrier: threading.Barrier,
    results: list[Any],
) -> Callable[[], None]:
    def run() -> None:
        with factory() as db:
            user = db.get(User, user_id)
            assert user is not None
            actor = auth_service.build_actor(user, uuid.uuid4())
            w = WriteContext(db=db, actor=actor, meta=RequestMeta(), idempotency_key=uuid.uuid4(),
                             method="POST", path=f"/goods-receipts/{grn_id}/verify", request_hash="t")  # fmt: skip
            barrier.wait()  # start both verifications at the same instant
            try:
                resp = w.run(200, lambda: receiving.verify_grn(w, grn_id, None))
                results.append(("ok", resp.status_code))
            except DomainError as exc:
                results.append((type(exc).__name__, exc.message))

    return run


def _run_concurrently(
    factory: sessionmaker[Session], pairs: list[tuple[uuid.UUID, uuid.UUID]]
) -> list[Any]:
    barrier = threading.Barrier(len(pairs))
    results: list[Any] = []
    threads = [
        threading.Thread(target=_verify_in_thread(factory, u, g, barrier, results))
        for u, g in pairs
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(not t.is_alive() for t in threads), "verification deadlocked"
    return results


def test_two_verifiers_cannot_both_consume_the_same_remaining_quantity(
    factory: sessionmaker[Session],
) -> None:
    """Remaining = 100 crates. Two GRNs of 60 each are verified at the same moment. Without
    locking both would see 100 remaining and both succeed (120 received). With locking the
    second sees only 40 remaining, which is an over-receipt the verifiers may not approve."""
    s = _setup(factory, [60, 60])
    results = _run_concurrently(factory, list(zip(s["user_ids"], s["grn_ids"], strict=True)))
    outcomes = sorted(r[0] for r in results)
    assert outcomes == ["Forbidden", "ok"], results
    with factory() as db:
        item = db.get(PurchaseOrderItem, s["item_id"])
        assert item is not None and (item.received_crates, item.received_kg) == (
            60,
            Decimal("600.000"),
        )
        statuses = sorted(db.get(GoodsReceipt, g).status for g in s["grn_ids"])  # type: ignore[union-attr]
        assert statuses == ["SUBMITTED", "VERIFIED"]


def test_same_grn_verified_twice_concurrently_counts_once(factory: sessionmaker[Session]) -> None:
    s = _setup(factory, [30])
    grn = s["grn_ids"][0]
    results = _run_concurrently(factory, [(s["user_ids"][0], grn), (s["user_ids"][1], grn)])
    assert sorted(r[0] for r in results) == ["Conflict", "ok"], results
    with factory() as db:
        item = db.get(PurchaseOrderItem, s["item_id"])
        assert item is not None and item.received_crates == 30


def test_concurrent_verifications_within_remaining_both_succeed(
    factory: sessionmaker[Session],
) -> None:
    s = _setup(factory, [40, 50])
    results = _run_concurrently(factory, list(zip(s["user_ids"], s["grn_ids"], strict=True)))
    assert [r[0] for r in results] == ["ok", "ok"], results
    with factory() as db:
        item = db.get(PurchaseOrderItem, s["item_id"])
        po = db.get(PurchaseOrder, s["po_id"])
        assert item is not None and po is not None
        assert item.received_crates == 90 and po.status == "PARTIALLY_RECEIVED"
