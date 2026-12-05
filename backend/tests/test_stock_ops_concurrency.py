"""Real concurrency for Phase 4 (separate connections and threads, committed transactions)."""

import threading
import time
import uuid
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.security import hash_password
from app.core.time import utcnow
from app.models.identity import Role, User
from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.stock_ops import StockAdjustment, StockTransfer, WastageRecord
from app.schemas.inventory import PutawayLineIn
from app.services import adjustments, inventory, transfers, wastage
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
    """Pause after each balance read so the racing transactions overlap in time.

    Mutation check (Phase 4): with the FOR UPDATE locks removed, only the opposite-direction
    test fails; in the same-source races PostgreSQL still makes the loser wait (the balance
    get-or-create upsert), so those tests prove correct outcomes, not the lock itself."""
    real = inventory._locked_balance

    def slow(*args: Any, **kwargs: Any) -> InventoryBalance:
        bal = real(*args, **kwargs)
        time.sleep(0.3)
        return bal

    monkeypatch.setattr(inventory, "_locked_balance", slow)


def _ctx(db: Session, user_id: uuid.UUID) -> WriteContext:
    user = db.get(User, user_id)
    assert user is not None
    return WriteContext(db=db, actor=auth_service.build_actor(user, uuid.uuid4()), meta=RequestMeta(),
                        idempotency_key=uuid.uuid4(), method="POST", path="/t", request_hash="t")  # fmt: skip


def _stocked(factory: sessionmaker[Session]) -> dict[str, Any]:
    """100 crates / 1000 kg in bin 1, a manager, and an empty bin 2."""
    s = _setup(factory)
    with factory() as db:
        role = db.scalar(select(Role).where(Role.code == "WAREHOUSE_MANAGER"))
        assert role is not None
        mgr = User(email=f"m-{uuid.uuid4().hex[:8]}@test.local", full_name="Manager",
                   password_hash=hash_password("x1x1x1x1x1x1"), role=role, all_warehouses=True)  # fmt: skip
        db.add(mgr)
        db.commit()
        s["manager"] = mgr.id
        w = _ctx(db, s["users"][0])
        lines = [PutawayLineIn(location_id=s["bins"][0], crates=100, kg=D(1000))]
        w.run(201, lambda: (inventory.putaway(w, s["batch"], lines, None), None)[1])
    with factory() as db:
        bal = db.scalar(select(InventoryBalance).where(InventoryBalance.batch_id == s["batch"]))
        assert bal is not None and (bal.crates, bal.kg) == (100, D("1000.000"))
        s["warehouse"] = bal.warehouse_id
    return s


def _approved_transfer(db: Session, s: dict[str, Any], crates: int, kg: str) -> uuid.UUID:
    t = StockTransfer(transfer_number=f"TR-C-{uuid.uuid4().hex[:8]}", batch_id=s["batch"],
                      source_warehouse_id=s["warehouse"], source_location_id=s["bins"][0],
                      dest_warehouse_id=s["warehouse"], dest_location_id=s["bins"][1],
                      crates=crates, kg=D(kg), reason="race", status="APPROVED",
                      requested_by=s["users"][0], approved_by=s["manager"], approved_at=utcnow())  # fmt: skip
    db.add(t)
    db.flush()
    return t.id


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
        t.join(timeout=30)
    assert all(not t.is_alive() for t in threads), "deadlock"
    return results


def _check(
    factory: sessionmaker[Session], batch_id: uuid.UUID
) -> dict[uuid.UUID, tuple[int, Decimal]]:
    with factory() as db:
        bals = {b.location_id: (b.crates, b.kg) for b in db.scalars(
            select(InventoryBalance).where(InventoryBalance.batch_id == batch_id))}  # fmt: skip
        sums = {
            loc: (int(c), D(k))
            for loc, c, k in db.execute(
                select(InventoryMovement.location_id, func.sum(InventoryMovement.crates_delta),
                       func.sum(InventoryMovement.kg_delta))
                .where(InventoryMovement.batch_id == batch_id).group_by(InventoryMovement.location_id)
            )
        }  # fmt: skip
        assert bals == sums, "ledger and balances diverged"
        assert all(c >= 0 and k >= 0 for c, k in bals.values())
        return bals


def test_concurrent_transfers_cannot_overdraw_the_source(factory: sessionmaker[Session]) -> None:
    s = _stocked(factory)
    with factory() as db:
        t1, t2 = _approved_transfer(db, s, 60, "600"), _approved_transfer(db, s, 60, "600")
        db.commit()
    u = s["users"]
    results = _race(factory, [(u[0], lambda w: transfers.complete(w, t1)),
                              (u[1], lambda w: transfers.complete(w, t2))])  # fmt: skip
    assert sorted(results) == ["Unprocessable", "ok"], results
    bals = _check(factory, s["batch"])
    assert bals[s["bins"][0]] == (40, D("400.000")) and bals[s["bins"][1]] == (60, D("600.000"))
    with factory() as db:
        statuses = sorted(
            db.scalars(select(StockTransfer.status).where(StockTransfer.id.in_([t1, t2])))
        )
        assert statuses == ["APPROVED", "COMPLETED"]


def test_opposite_transfers_do_not_deadlock(factory: sessionmaker[Session]) -> None:
    """B1→B2 and B2→B1 at once: locks are taken in location order, so both succeed."""
    s = _stocked(factory)
    with factory() as db:
        seed = _approved_transfer(db, s, 50, "500")
        db.commit()
    with factory() as db:
        w = _ctx(db, s["users"][0])
        w.run(200, lambda: (transfers.complete(w, seed), None)[1])
    with factory() as db:
        fwd = _approved_transfer(db, s, 10, "100")
        back = StockTransfer(transfer_number=f"TR-C-{uuid.uuid4().hex[:8]}", batch_id=s["batch"],
                             source_warehouse_id=s["warehouse"], source_location_id=s["bins"][1],
                             dest_warehouse_id=s["warehouse"], dest_location_id=s["bins"][0],
                             crates=20, kg=D(200), reason="race back", status="APPROVED",
                             requested_by=s["users"][0], approved_by=s["manager"], approved_at=utcnow())  # fmt: skip
        db.add(back)
        db.commit()
        back_id = back.id
    u = s["users"]
    results = _race(factory, [(u[0], lambda w: transfers.complete(w, fwd)),
                              (u[1], lambda w: transfers.complete(w, back_id))])  # fmt: skip
    assert results == ["ok", "ok"], results
    bals = _check(factory, s["batch"])
    assert bals[s["bins"][0]] == (60, D("600.000")) and bals[s["bins"][1]] == (40, D("400.000"))


def test_same_adjustment_applied_concurrently_posts_once(factory: sessionmaker[Session]) -> None:
    s = _stocked(factory)
    with factory() as db:
        a = StockAdjustment(adjustment_number=f"ADJ-C-{uuid.uuid4().hex[:8]}", batch_id=s["batch"],
                            warehouse_id=s["warehouse"], location_id=s["bins"][0], adjustment_type="OTHER",
                            crates_delta=-5, kg_delta=D(-50), reason="race", status="APPROVED",
                            requested_by=s["users"][0], approved_by=s["manager"], approved_at=utcnow())  # fmt: skip
        db.add(a)
        db.commit()
        aid = a.id
    m = s["manager"]
    results = _race(
        factory,
        [(m, lambda w: adjustments.apply(w, aid)), (m, lambda w: adjustments.apply(w, aid))],
    )
    assert sorted(results) == ["Conflict", "ok"], results
    bals = _check(factory, s["batch"])
    assert bals[s["bins"][0]] == (95, D("950.000"))


def test_wastage_and_transfer_race_for_the_same_stock(factory: sessionmaker[Session]) -> None:
    s = _stocked(factory)
    with factory() as db:
        t = _approved_transfer(db, s, 70, "700")
        r = WastageRecord(wastage_number=f"WS-C-{uuid.uuid4().hex[:8]}", batch_id=s["batch"],
                          warehouse_id=s["warehouse"], location_id=s["bins"][0], crates=70, kg=D(700),
                          reason="SPOILAGE", description="race", occurred_at=utcnow(), status="APPROVED",
                          reported_by=s["users"][0], approved_by=s["manager"], approved_at=utcnow())  # fmt: skip
        db.add(r)
        db.commit()
        rid = r.id
    results = _race(factory, [(s["users"][0], lambda w: transfers.complete(w, t)),
                              (s["manager"], lambda w: wastage.apply(w, rid))])  # fmt: skip
    assert sorted(results) == ["Unprocessable", "ok"], results
    bals = _check(factory, s["batch"])
    assert bals[s["bins"][0]] == (30, D("300.000"))
