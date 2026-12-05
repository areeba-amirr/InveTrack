"""Putaway via InventoryService, the append-only ledger and stock balances."""

import re
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.quality import Batch
from app.services import audit
from tests.conftest import login, write_headers
from tests.phase3_helpers import (
    Locations,
    grades,
    inspect_and_complete,
    make_locations,
    putaway,
    result,
    verified_grn,
)
from tests.procurement_helpers import API, World, make_world


@pytest.fixture
def world(db: Session) -> World:
    return make_world(db)


@pytest.fixture
def locs(db: Session, world: World) -> Locations:
    return make_locations(db, world.warehouse)


@pytest.fixture
def people(client: TestClient, make_user: Any, world: World) -> dict[str, Any]:
    return {
        "manager": login(client, make_user("WAREHOUSE_MANAGER", warehouses=[world.warehouse])),
        "staff": login(client, make_user("WAREHOUSE_STAFF", warehouses=[world.warehouse])),
        "inspector": login(client, make_user("QUALITY_INSPECTOR", warehouses=[world.warehouse])),
        "admin": login(client, make_user("ADMIN", all_warehouses=True)),
    }


@pytest.fixture
def stock(client: TestClient, people: dict[str, Any], world: World, db: Session) -> dict[str, Any]:
    """100 crates / 2000 kg received: A 50/1000, REJECTED 10/200, and 40/800 still pending inspection."""
    g = grades(db)
    grn = verified_grn(client, people, world)
    done = inspect_and_complete(client, people["inspector"], grn["lines"][0]["id"], [
        result(g["A"], 50, "1000.000"), result(g["REJECTED"], 10, "200.000", "Split skins"),
    ])  # fmt: skip
    ids = {r["grade"]["code"]: r["batch_id"] for r in done["results"]}
    return {"grn": grn, "a": ids["A"], "rej": ids["REJECTED"]}


def summary(client: TestClient, h: dict[str, str], world: World) -> dict[str, Any]:
    rows = client.get(
        f"{API}/inventory/summary",
        params={"warehouse_id": str(world.warehouse.id), "product_id": str(world.orange.id)},
        headers=h,
    ).json()
    assert len(rows) == 1
    return dict(rows[0])


# ------------------------------------------------------------------ stock buckets


def test_nothing_is_saleable_before_putaway(
    client: TestClient, people: dict[str, Any], world: World, stock: dict[str, Any]
) -> None:
    s = summary(client, people["staff"], world)
    assert (s["saleable_crates"], s["saleable_kg"]) == (0, "0")
    assert (s["pending_putaway_crates"], s["pending_putaway_kg"]) == (50, "1000.000")
    assert (s["pending_quarantine_crates"], s["pending_quarantine_kg"]) == (10, "200.000")
    assert (s["pending_inspection_crates"], s["pending_inspection_kg"]) == (
        40,
        "800.000",
    )  # uninspected stays pending
    assert s["quarantine_crates"] == 0


def test_putaway_creates_stock_ledger_and_balance(
    client: TestClient,
    people: dict[str, Any],
    world: World,
    stock: dict[str, Any],
    locs: Locations,
    db: Session,
) -> None:
    r = putaway(client, people["staff"], stock["a"], [(locs.bin1, 50, "1000.000")])
    assert r.status_code == 201, r.text
    op = r.json()
    assert re.fullmatch(r"PA-\d{4}-\d{5}", op["putaway_number"]) and op["performed_by"]["email"]
    s = summary(client, people["staff"], world)
    assert (s["saleable_crates"], s["saleable_kg"]) == (50, "1000.000")
    assert (s["pending_putaway_crates"], s["pending_putaway_kg"]) == (0, "0")
    assert [g["grade"]["code"] for g in s["by_grade"]] == ["A"]
    b = client.get(f"{API}/batches/{stock['a']}", headers=people["staff"]).json()
    assert b["status"] == "PUT_AWAY" and (b["qty"]["located_crates"], b["qty"]["located_kg"]) == (
        50,
        "1000.000",
    )
    mv = b["movements"]
    assert (
        len(mv) == 1
        and mv[0]["movement_type"] == "PUTAWAY"
        and mv[0]["location"]["full_code"] == "Z1-R1-B1"
    )
    assert (mv[0]["crates_delta"], mv[0]["kg_delta"], mv[0]["balance_after_crates"]) == (
        50,
        "1000.000",
        50,
    )
    assert b["balances"][0]["saleable"] is True


def test_split_across_bins_and_partial_putaway(
    client: TestClient, people: dict[str, Any], world: World, stock: dict[str, Any], locs: Locations
) -> None:
    h = people["staff"]
    r = putaway(client, h, stock["a"], [(locs.bin1, 30, "610.500"), (locs.bin2, 10, "190.000")])
    assert r.status_code == 201, r.text
    b = client.get(f"{API}/batches/{stock['a']}", headers=h).json()
    assert b["status"] == "PARTIALLY_PUT_AWAY"
    assert (b["qty"]["unassigned_crates"], b["qty"]["unassigned_kg"]) == (
        10,
        "199.500",
    )  # crates and kg independent
    assert sorted((x["location"]["full_code"], x["crates"]) for x in b["balances"]) == [
        ("Z1-R1-B1", 30),
        ("Z1-R1-B2", 10),
    ]
    s = summary(client, h, world)
    assert (s["saleable_crates"], s["pending_putaway_crates"]) == (
        40,
        10,
    )  # unassigned is not saleable
    # The rest into a bin already holding this batch adds to the same balance row.
    assert putaway(client, h, stock["a"], [(locs.bin1, 10, "199.500")]).status_code == 201
    b = client.get(f"{API}/batches/{stock['a']}", headers=h).json()
    assert b["status"] == "PUT_AWAY" and len(b["balances"]) == 2 and len(b["movements"]) == 3
    assert {x["location"]["full_code"]: x["kg"] for x in b["balances"]}["Z1-R1-B1"] == "810.000"
    assert (
        putaway(client, h, stock["a"], [(locs.bin2, 1, "1")]).status_code == 409
    )  # fully put away


@pytest.mark.parametrize(
    ("lines", "fragment"),
    [
        ([("bin1", 51, "100")], "only 50 remain"),  # crates over
        ([("bin1", 10, "1000.001")], "kg remain unassigned"),  # kg over, crates fine
        ([("bin1", 30, "500"), ("bin2", 21, "100")], "only 50 remain"),  # split total over
        ([("bin1", 0, "0")], "greater than zero"),
        ([("bin1", 5, "10"), ("bin1", 5, "10")], "only once"),
    ],
)
def test_over_assignment_and_bad_lines_rejected(
    client: TestClient,
    people: dict[str, Any],
    stock: dict[str, Any],
    locs: Locations,
    lines: list[Any],
    fragment: str,
    db: Session,
) -> None:
    r = putaway(
        client, people["staff"], stock["a"], [(getattr(locs, n), c, k) for n, c, k in lines]
    )
    assert r.status_code == 422 and fragment in r.text, r.text
    assert (
        db.scalar(
            select(func.count())
            .select_from(InventoryMovement)
            .where(InventoryMovement.batch_id == uuid.UUID(stock["a"]))
        )
        == 0
    )


def test_invalid_and_inactive_locations_rejected(
    client: TestClient,
    people: dict[str, Any],
    stock: dict[str, Any],
    locs: Locations,
    make_warehouse: Any,
    db: Session,
) -> None:
    h = people["staff"]
    assert (
        "must be put away into a bin" in putaway(client, h, stock["a"], [(locs.rack, 1, "1")]).text
    )
    assert (
        "must be put away into a bin" in putaway(client, h, stock["a"], [(locs.zone, 1, "1")]).text
    )
    assert "inactive" in putaway(client, h, stock["a"], [(locs.inactive_bin, 1, "1")]).text
    other = make_locations(db, make_warehouse())
    assert (
        "not found in this batch's warehouse"
        in putaway(client, h, stock["a"], [(other.bin1, 1, "1")]).text
    )
    locs.rack.is_active = False  # a bin under an inactive rack is unusable too
    db.commit()
    assert "inactive" in putaway(client, h, stock["a"], [(locs.bin1, 1, "1")]).text


def test_warehouse_and_permission_enforcement(
    client: TestClient,
    people: dict[str, Any],
    stock: dict[str, Any],
    locs: Locations,
    make_user: Any,
    make_warehouse: Any,
) -> None:
    outsider = login(client, make_user("WAREHOUSE_STAFF", warehouses=[make_warehouse()]))
    assert putaway(client, outsider, stock["a"], [(locs.bin1, 1, "1")]).status_code == 404
    assert (
        putaway(client, people["inspector"], stock["a"], [(locs.bin1, 1, "1")]).status_code == 403
    )
    assert client.get(f"{API}/inventory/balances", headers=outsider).json()["total"] == 0


def test_rejected_stock_goes_only_to_quarantine(
    client: TestClient, people: dict[str, Any], world: World, stock: dict[str, Any], locs: Locations
) -> None:
    h = people["staff"]
    to_bin = putaway(client, h, stock["rej"], [(locs.bin1, 10, "200")])
    assert to_bin.status_code == 422 and "quarantine location" in to_bin.text
    accepted_to_q = putaway(client, h, stock["a"], [(locs.quarantine, 1, "1")])
    assert accepted_to_q.status_code == 422 and "into a bin" in accepted_to_q.text
    ok = putaway(client, h, stock["rej"], [(locs.quarantine, 10, "200.000")])
    assert ok.status_code == 201
    s = summary(client, h, world)
    assert (s["quarantine_crates"], s["quarantine_kg"]) == (10, "200.000")
    assert (s["saleable_crates"], s["pending_quarantine_crates"]) == (0, 0)
    q = client.get(f"{API}/inventory/balances", params={"quarantine": True}, headers=h).json()[
        "items"
    ]
    assert (
        len(q) == 1
        and q[0]["saleable"] is False
        and q[0]["location"]["location_type"] == "QUARANTINE"
    )
    mv = client.get(
        f"{API}/inventory/movements", params={"batch_id": stock["rej"]}, headers=h
    ).json()["items"]
    assert [m["movement_type"] for m in mv] == ["QUARANTINE_PLACEMENT"]


def test_database_forbids_rejected_stock_in_bins(
    db: Session, stock: dict[str, Any], locs: Locations, world: World
) -> None:
    """Even bypassing the service, a quarantine batch cannot get a BIN balance row."""
    nested = db.begin_nested()
    db.add(InventoryBalance(batch_id=uuid.UUID(stock["rej"]), is_quarantine=True, warehouse_id=world.warehouse.id,
                            location_id=locs.bin1.id, location_type="BIN", product_id=world.orange.id, crates=1, kg=Decimal(1)))  # fmt: skip
    with pytest.raises(IntegrityError):
        db.flush()
    nested.rollback()
    nested = db.begin_nested()  # lying about the flag is caught by the composite FK to batches
    db.add(InventoryBalance(batch_id=uuid.UUID(stock["rej"]), is_quarantine=False, warehouse_id=world.warehouse.id,
                            location_id=locs.bin1.id, location_type="BIN", product_id=world.orange.id, crates=1, kg=Decimal(1)))  # fmt: skip
    with pytest.raises(IntegrityError):
        db.flush()
    nested.rollback()


# ------------------------------------------------------------------ ledger integrity


def test_ledger_is_append_only(
    client: TestClient, people: dict[str, Any], stock: dict[str, Any], locs: Locations, db: Session
) -> None:
    putaway(client, people["staff"], stock["a"], [(locs.bin1, 5, "100")])
    for sql in (
        "UPDATE invtrack.inventory_movements SET crates_delta = 999",
        "DELETE FROM invtrack.inventory_movements",
        "TRUNCATE invtrack.inventory_movements CASCADE",
    ):
        nested = db.begin_nested()
        with pytest.raises(DBAPIError, match="append-only"):
            db.execute(text(sql))
        nested.rollback()


def test_balances_equal_sum_of_movements(
    client: TestClient, people: dict[str, Any], stock: dict[str, Any], locs: Locations, db: Session
) -> None:
    h = people["staff"]
    putaway(client, h, stock["a"], [(locs.bin1, 20, "400.125"), (locs.bin2, 5, "99.875")])
    putaway(client, h, stock["a"], [(locs.bin1, 25, "500.000")])
    putaway(client, h, stock["rej"], [(locs.quarantine, 10, "200.000")])
    rows = db.execute(text(
        "SELECT b.batch_id, b.location_id, b.crates, b.kg, COALESCE(SUM(m.crates_delta),0), COALESCE(SUM(m.kg_delta),0) "
        "FROM invtrack.inventory_balances b LEFT JOIN invtrack.inventory_movements m "
        "ON m.batch_id = b.batch_id AND m.location_id = b.location_id "
        "WHERE b.batch_id IN (:a, :r) GROUP BY b.batch_id, b.location_id, b.crates, b.kg"
    ), {"a": stock["a"], "r": stock["rej"]}).all()  # fmt: skip
    assert len(rows) == 3
    for _, _, crates, kg, sum_c, sum_k in rows:
        assert (crates, kg) == (sum_c, sum_k)
    # Located + unassigned always equals what was accepted.
    batch = db.get(Batch, uuid.UUID(stock["a"]))
    assert batch is not None
    db.refresh(batch)
    located = db.execute(
        select(func.sum(InventoryBalance.crates), func.sum(InventoryBalance.kg)).where(
            InventoryBalance.batch_id == batch.id
        )
    ).one()
    assert (located[0] + batch.unassigned_crates, located[1] + batch.unassigned_kg) == (
        batch.initial_crates,
        batch.initial_kg,
    )


def test_failed_putaway_rolls_back_completely(
    client: TestClient,
    people: dict[str, Any],
    stock: dict[str, Any],
    locs: Locations,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If anything fails after the ledger row is written, neither movement nor balance remains."""

    def boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("simulated failure after ledger write")

    monkeypatch.setattr(audit, "record", boom)  # the module InventoryService calls
    r = putaway(
        client, people["staff"], stock["a"], [(locs.bin1, 10, "200"), (locs.bin2, 5, "100")]
    )
    assert r.status_code == 500
    monkeypatch.undo()
    batch_id = uuid.UUID(stock["a"])
    assert (
        db.scalar(
            select(func.count())
            .select_from(InventoryMovement)
            .where(InventoryMovement.batch_id == batch_id)
        )
        == 0
    )
    assert (
        db.scalar(
            select(func.count())
            .select_from(InventoryBalance)
            .where(InventoryBalance.batch_id == batch_id)
        )
        == 0
    )
    batch = db.get(Batch, batch_id)
    assert batch is not None
    db.refresh(batch)
    assert (batch.unassigned_crates, batch.status) == (50, "PENDING_PUTAWAY")


def test_duplicate_request_creates_no_duplicate_movement(
    client: TestClient, people: dict[str, Any], stock: dict[str, Any], locs: Locations, db: Session
) -> None:
    key = str(uuid.uuid4())
    first = putaway(client, people["staff"], stock["a"], [(locs.bin1, 10, "200")], key=key)
    retry = putaway(client, people["staff"], stock["a"], [(locs.bin1, 10, "200")], key=key)
    assert (
        first.status_code == retry.status_code == 201
        and retry.headers.get("Idempotent-Replay") == "true"
    )
    assert retry.json()["id"] == first.json()["id"]
    assert (
        db.scalar(
            select(func.count())
            .select_from(InventoryMovement)
            .where(InventoryMovement.batch_id == uuid.UUID(stock["a"]))
        )
        == 1
    )


def test_database_prevents_duplicate_and_negative_stock(
    client: TestClient, people: dict[str, Any], stock: dict[str, Any], locs: Locations, db: Session
) -> None:
    putaway(client, people["staff"], stock["a"], [(locs.bin1, 10, "200")])
    mv = db.scalar(
        select(InventoryMovement).where(InventoryMovement.batch_id == uuid.UUID(stock["a"]))
    )
    assert mv is not None
    nested = db.begin_nested()
    db.add(InventoryMovement(**{c: getattr(mv, c) for c in (
        "movement_type", "batch_id", "product_id", "warehouse_id", "location_id", "crates_delta", "kg_delta",
        "balance_after_crates", "balance_after_kg", "reference_type", "reference_id", "putaway_line_id",
        "actor_id", "idempotency_key")}))  # fmt: skip
    with pytest.raises(IntegrityError):  # same putaway line cannot post twice
        db.flush()
    nested.rollback()
    for sql in ("UPDATE invtrack.inventory_balances SET crates = -1 WHERE batch_id = :b",
                "UPDATE invtrack.inventory_balances SET kg = -0.001 WHERE batch_id = :b",
                "UPDATE invtrack.batches SET unassigned_crates = -1 WHERE id = :b"):  # fmt: skip
        nested = db.begin_nested()
        with pytest.raises(IntegrityError):
            db.execute(text(sql), {"b": stock["a"]})
        nested.rollback()


def test_stocked_location_cannot_be_deactivated(
    client: TestClient, people: dict[str, Any], stock: dict[str, Any], locs: Locations, as_role: Any
) -> None:
    putaway(client, people["staff"], stock["a"], [(locs.bin1, 10, "200")])
    sa = as_role("SUPER_ADMIN")
    r = client.patch(
        f"{API}/locations/{locs.bin1.id}", json={"is_active": False}, headers=write_headers(sa)
    )
    assert r.status_code == 422 and "still holds stock" in r.text
    assert (
        client.patch(
            f"{API}/locations/{locs.bin2.id}", json={"is_active": False}, headers=write_headers(sa)
        ).status_code
        == 200
    )


def test_quarantine_location_type_via_api(client: TestClient, world: World, as_role: Any) -> None:
    sa = as_role("SUPER_ADMIN")
    ok = client.post(
        f"{API}/locations",
        json={"warehouse_id": str(world.warehouse.id), "location_type": "QUARANTINE", "code": "QX"},
        headers=write_headers(sa),
    )
    assert ok.status_code == 201 and ok.json()["full_code"] == "QX"
    nested = client.post(
        f"{API}/locations",
        json={
            "warehouse_id": str(world.warehouse.id),
            "location_type": "BIN",
            "code": "B1",
            "parent_id": ok.json()["id"],
        },
        headers=write_headers(sa),
    )
    assert nested.status_code == 422  # quarantine areas have no children


def test_only_inventory_service_writes_stock() -> None:
    """Architecture rule: movements, balances and batch pending quantities are written only by
    app/services/inventory.py (batches are created with their initial pending quantity in
    app/services/quality.py; nothing else may change it)."""
    app_dir = Path(__file__).resolve().parents[1] / "app"
    # Constructing rows, INSERT/UPDATE/DELETE statements, or changing pending quantities.
    writers = re.compile(
        r"(InventoryMovement|InventoryBalance)\("
        r"|(insert|update|delete)\((InventoryMovement|InventoryBalance|Batch)"
        r"|\.unassigned_(crates|kg)\s*[-+]="
    )
    offenders = []
    for path in app_dir.rglob("*.py"):
        rel = path.relative_to(app_dir).as_posix()
        if rel in ("services/inventory.py", "models/inventory.py"):
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if writers.search(line):
                offenders.append(f"{rel}:{n}: {line.strip()}")
    assert offenders == [], offenders
