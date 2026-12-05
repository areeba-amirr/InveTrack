"""Concurrent synchronization (separate connections and threads)."""

import threading
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.time import utcnow
from app.models.identity import User
from app.models.inventory import InventoryMovement
from app.models.sync import Device, SyncOperation
from app.schemas.sync import OperationIn, PushIn
from app.services import auth as auth_service
from app.services import sync
from app.services.context import RequestMeta
from tests.test_inventory_concurrency import _setup

D = Decimal


@pytest.fixture
def factory(migrated_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=migrated_engine, expire_on_commit=False)


def _device(factory: sessionmaker[Session], user_id: uuid.UUID) -> uuid.UUID:
    with factory() as db:
        n = int(db.scalar(select(func.count()).select_from(Device)) or 0)
        d = Device(
            code=f"D{90000 + n + uuid.uuid4().int % 9000}", name="Race", registered_by=user_id
        )
        db.add(d)
        db.commit()
        return d.id


def _putaway_op(s: dict[str, Any], op_id: uuid.UUID, crates: int, kg: str) -> OperationIn:
    return OperationIn(
        id=op_id,
        op_type="putaway.record",
        payload={"batch_id": str(s["batch"]),
                 "lines": [{"location_id": str(s["bins"][0]), "crates": crates, "kg": kg}]},
        client_created_at=utcnow() - timedelta(minutes=1),
    )  # fmt: skip


def _race(
    factory: sessionmaker[Session], jobs: list[tuple[uuid.UUID, uuid.UUID, OperationIn]]
) -> list[str]:
    barrier = threading.Barrier(len(jobs))
    out: list[str] = []

    def work(user_id: uuid.UUID, device_id: uuid.UUID, o: OperationIn) -> None:
        with factory() as db:
            user = db.get(User, user_id)
            assert user is not None
            actor = auth_service.build_actor(user, uuid.uuid4())
            barrier.wait()
            res = sync.push(db, actor, RequestMeta(), PushIn(device_id=device_id, operations=[o]))
            out.append(res.results[0].status)

    threads = [threading.Thread(target=work, args=j) for j in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert all(not t.is_alive() for t in threads), "deadlock"
    return out


def _moves(factory: sessionmaker[Session], batch: uuid.UUID) -> int:
    with factory() as db:
        return int(db.scalar(select(func.count()).select_from(InventoryMovement)
                             .where(InventoryMovement.batch_id == batch)) or 0)  # fmt: skip


def test_same_transaction_pushed_twice_at_once_is_applied_once(
    factory: sessionmaker[Session],
) -> None:
    s = _setup(factory)
    u = s["users"][0]
    dev = _device(factory, u)
    o = _putaway_op(s, uuid.uuid4(), 40, "400")
    results = _race(factory, [(u, dev, o), (u, dev, o)])
    assert results == ["ACCEPTED", "ACCEPTED"]
    assert _moves(factory, s["batch"]) == 1
    with factory() as db:
        row = db.get(SyncOperation, o.id)
        assert row is not None and row.status == "ACCEPTED"


def test_two_devices_cannot_put_away_the_same_quantity_twice(
    factory: sessionmaker[Session],
) -> None:
    s = _setup(factory)
    a, b = s["users"]
    jobs = [(a, _device(factory, a), _putaway_op(s, uuid.uuid4(), 100, "1000")),
            (b, _device(factory, b), _putaway_op(s, uuid.uuid4(), 100, "1000"))]  # fmt: skip
    results = _race(factory, jobs)
    assert sorted(results) == ["ACCEPTED", "CONFLICT"]
    assert _moves(factory, s["batch"]) == 1  # the batch was put away exactly once
