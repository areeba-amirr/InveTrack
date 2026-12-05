"""Database-level guarantees added to the ledger in Phase 4."""

import uuid
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from tests.phase4_helpers import Env, build, movements

D = Decimal


@pytest.fixture
def e(client: TestClient, db: Session, make_user: Any, make_warehouse: Any) -> Env:
    return build(client, db, make_user, make_warehouse)


INSERT = text(
    "INSERT INTO invtrack.inventory_movements (id, movement_type, batch_id, product_id, warehouse_id,"
    " location_id, crates_delta, kg_delta, balance_after_crates, balance_after_kg, reference_type,"
    " reference_id, dedupe_key, actor_id, idempotency_key) VALUES (gen_random_uuid(), :t, :b, :p, :w,"
    " :l, :c, :k, 0, 0, 'test', gen_random_uuid(), :d, :a, gen_random_uuid())"
)


def _params(e: Env, db: Session, **kw: Any) -> dict[str, Any]:
    m = movements(db, e.a)[0]
    return {"t": "WASTAGE", "b": m.batch_id, "p": m.product_id, "w": m.warehouse_id, "l": m.location_id,
            "c": -1, "k": D(0), "d": f"test:{uuid.uuid4()}", "a": m.actor_id} | kw  # fmt: skip


@pytest.mark.parametrize(
    "override",
    [
        {"t": "TRANSFER_OUT", "c": 1},  # an OUT can never add stock
        {"t": "WASTAGE", "c": 0, "k": D("1")},  # wastage can never add stock
        {"t": "ADJUSTMENT_INCREASE", "c": -1},
        {"t": "RECONCILIATION_INCREASE", "k": D("-1"), "c": 0},
        {"t": "MANUAL_EDIT"},  # unknown movement type
        {"t": "TRANSFER_IN", "c": 0, "k": D(0)},  # changes nothing
    ],
)
def test_ledger_rejects_invalid_rows(db: Session, e: Env, override: dict[str, Any]) -> None:
    nested = db.begin_nested()
    with pytest.raises(IntegrityError):
        db.execute(INSERT, _params(e, db, **override))
    nested.rollback()


def test_dedupe_key_is_unique(db: Session, e: Env) -> None:
    existing = movements(db, e.a)[0]
    nested = db.begin_nested()
    with pytest.raises(IntegrityError):
        db.execute(INSERT, _params(e, db, d=existing.dedupe_key))
    nested.rollback()


def test_putaway_rows_carry_their_line_as_dedupe_key(db: Session, e: Env) -> None:
    for m in movements(db, e.a, "PUTAWAY"):
        assert m.dedupe_key == f"putaway_line:{m.putaway_line_id}"


def test_ledger_is_still_append_only(db: Session, e: Env) -> None:
    for sql in (
        "UPDATE invtrack.inventory_movements SET dedupe_key = 'x' WHERE batch_id = :b",
        "DELETE FROM invtrack.inventory_movements WHERE batch_id = :b",
    ):
        nested = db.begin_nested()
        with pytest.raises(DBAPIError, match="append-only"):
            db.execute(text(sql), {"b": uuid.UUID(e.a)})
        nested.rollback()
