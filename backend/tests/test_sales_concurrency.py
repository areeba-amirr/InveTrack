"""Real concurrent reservations and dispatches (separate connections and threads)."""

import threading
import time
import uuid
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.security import hash_password
from app.core.time import utcnow
from app.models.identity import Role, User
from app.models.inventory import InventoryBalance
from app.models.master import Customer
from app.models.quality import Batch
from app.models.sales import SalesOrder, SalesOrderLine, StockReservation
from app.schemas.inventory import PutawayLineIn
from app.services import allocation, inventory
from app.services import auth as auth_service
from app.services.context import RequestMeta
from app.services.errors import DomainError
from app.services.idempotency import WriteContext
from tests.test_inventory_concurrency import _setup

D = Decimal


@pytest.fixture
def factory(migrated_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=migrated_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def wide_race_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pause inside the reservation critical section so racing transactions overlap."""
    real = inventory._lock_existing_balance

    def slow(*args: Any, **kwargs: Any) -> InventoryBalance:
        bal = real(*args, **kwargs)
        time.sleep(0.3)
        return bal

    monkeypatch.setattr(inventory, "_lock_existing_balance", slow)


def _ctx(db: Session, user_id: uuid.UUID) -> WriteContext:
    user = db.get(User, user_id)
    assert user is not None
    return WriteContext(
        db=db,
        actor=auth_service.build_actor(user, uuid.uuid4()),
        meta=RequestMeta(),
        idempotency_key=uuid.uuid4(),
        method="POST",
        path="/t",
        request_hash="t",
    )


def _world(factory: sessionmaker[Session]) -> dict[str, Any]:
    """100 crates / 1000 kg in one bin and two confirmed orders for 60 crates / 600 kg each."""
    s = _setup(factory)
    with factory() as db:
        w = _ctx(db, s["users"][0])
        lines = [PutawayLineIn(location_id=s["bins"][0], crates=100, kg=D(1000))]
        w.run(201, lambda: (inventory.putaway(w, s["batch"], lines, None), None)[1])
    with factory() as db:
        role = db.scalar(select(Role).where(Role.code == "WAREHOUSE_MANAGER"))
        assert role is not None
        mgr = User(
            email=f"m-{uuid.uuid4().hex[:8]}@test.local",
            full_name="Manager",
            password_hash=hash_password("x1x1x1x1x1x1"),
            role=role,
            all_warehouses=True,
        )
        cust = Customer(code=f"C{uuid.uuid4().hex[:6].upper()}", name="Race Customer")
        db.add_all([mgr, cust])
        db.flush()
        b = db.get(Batch, s["batch"])
        assert b is not None
        orders = []
        for _ in range(2):
            o = SalesOrder(
                order_number=f"SO-C-{uuid.uuid4().hex[:8]}",
                customer_id=cust.id,
                warehouse_id=b.warehouse_id,
                order_date=date.today(),
                status="CONFIRMED",
                created_by=s["users"][0],
                confirmed_by=mgr.id,
                confirmed_at=utcnow(),
            )
            o.lines = [
                SalesOrderLine(
                    line_no=1,
                    product_id=b.product_id,
                    grade_id=b.grade_id,
                    ordered_crates=60,
                    ordered_kg=D(600),
                )
            ]
            db.add(o)
            db.flush()
            orders.append(o.id)
        db.commit()
        s.update(manager=mgr.id, orders=orders)
    return s


def _race(
    factory: sessionmaker[Session], jobs: list[tuple[uuid.UUID, Callable[[WriteContext], Any]]]
) -> list[str]:
    barrier = threading.Barrier(len(jobs))
    results: list[str] = []

    def work(user_id: uuid.UUID, fn: Callable[[WriteContext], Any]) -> None:
        with factory() as db:
            w = _ctx(db, user_id)
            barrier.wait()
            try:
                w.run(200, lambda: (fn(w), None)[1])
                results.append("ok")
            except DomainError as exc:
                results.append(type(exc).__name__)

    threads = [threading.Thread(target=work, args=j) for j in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert all(not t.is_alive() for t in threads), "deadlock"
    return results


def test_two_orders_cannot_reserve_the_same_stock(factory: sessionmaker[Session]) -> None:
    s = _world(factory)
    m = s["manager"]
    a, b = s["orders"]
    results = _race(
        factory,
        [(m, lambda w: allocation.allocate(w, a)), (m, lambda w: allocation.allocate(w, b))],
    )
    assert results == ["ok", "ok"], results
    with factory() as db:
        bal = db.scalar(select(InventoryBalance).where(InventoryBalance.batch_id == s["batch"]))
        assert bal is not None
        assert (bal.crates, bal.kg, bal.reserved_crates, bal.reserved_kg) == (
            100,
            D("1000.000"),
            100,
            D("1000.000"),
        )
        per_order = dict(
            db.execute(
                select(StockReservation.order_id, func.sum(StockReservation.reserved_crates))
                .where(StockReservation.order_id.in_([a, b]))
                .group_by(StockReservation.order_id)
            ).all()
        )
        assert sorted(per_order.values()) == [
            40,
            60,
        ]  # one got all it asked for, the other the rest
        statuses = sorted(db.scalars(select(SalesOrder.status).where(SalesOrder.id.in_([a, b]))))
        assert statuses == ["PARTIALLY_RESERVED", "RESERVED"]


def test_same_order_allocated_twice_concurrently_reserves_once(
    factory: sessionmaker[Session],
) -> None:
    s = _world(factory)
    m = s["manager"]
    a = s["orders"][0]
    results = _race(
        factory,
        [(m, lambda w: allocation.allocate(w, a)), (m, lambda w: allocation.allocate(w, a))],
    )
    assert results == ["ok", "ok"], results  # the second finds nothing left to reserve
    with factory() as db:
        total = db.scalar(
            select(func.sum(StockReservation.reserved_crates)).where(StockReservation.order_id == a)
        )
        bal = db.scalar(select(InventoryBalance).where(InventoryBalance.batch_id == s["batch"]))
        assert total == 60 and bal is not None and bal.reserved_crates == 60
