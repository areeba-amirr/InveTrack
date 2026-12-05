"""Builders for Phase 4 tests: two warehouses with stocked bins, users per role, API helpers."""

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.warehouse import Warehouse, WarehouseLocation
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


@dataclass
class Env:
    world: World
    wh2: Warehouse
    locs: Locations  # warehouse 1: Z1-R1-B1 / B2, inactive B9, QA1
    locs2: Locations  # warehouse 2: same codes
    z2bin: WarehouseLocation  # warehouse 1: Z2-R1-B1 (another zone)
    a: str  # accepted grade-A batch: 30 crates / 600 kg in B1, 20 / 400 in B2
    rej: str  # rejected (quarantine) batch: 10 / 200 in QA1
    people: dict[str, dict[str, str]]
    users: dict[str, Any]


def _add_loc(
    db: Session, wh: Warehouse, t: str, code: str, parent: WarehouseLocation | None
) -> WarehouseLocation:
    loc = WarehouseLocation(
        warehouse_id=wh.id,
        parent_id=parent.id if parent else None,
        parent_type=parent.location_type if parent else None,
        location_type=t,
        code=code,
        full_code=f"{parent.full_code}-{code}" if parent else code,
    )
    db.add(loc)
    db.flush()
    return loc


def build(client: TestClient, db: Session, make_user: Any, make_warehouse: Any) -> Env:
    world = make_world(db)
    wh2 = make_warehouse()
    locs = make_locations(db, world.warehouse)
    locs2 = make_locations(db, wh2)
    z2 = _add_loc(db, world.warehouse, "ZONE", "Z2", None)
    z2bin = _add_loc(
        db, world.warehouse, "BIN", "B1", _add_loc(db, world.warehouse, "RACK", "R1", z2)
    )
    db.commit()
    w1, both = [world.warehouse], [world.warehouse, wh2]
    users = {
        "staff": make_user("WAREHOUSE_STAFF", warehouses=w1),
        "staff2": make_user("WAREHOUSE_STAFF", warehouses=[wh2]),
        "manager": make_user("WAREHOUSE_MANAGER", warehouses=both),
        "manager1": make_user("WAREHOUSE_MANAGER", warehouses=w1),
        "inspector": make_user("QUALITY_INSPECTOR", warehouses=w1),
        "sales": make_user("SALES_STAFF", warehouses=w1),
        "admin": make_user("ADMIN", all_warehouses=True),
        "super": make_user("SUPER_ADMIN", all_warehouses=True),
    }
    people = {k: login(client, u) for k, u in users.items()}
    g = grades(db)
    grn = verified_grn(client, people, world)
    done = inspect_and_complete(client, people["inspector"], grn["lines"][0]["id"], [
        result(g["A"], 50, "1000.000"), result(g["REJECTED"], 10, "200.000", "Split skins"),
    ])  # fmt: skip
    ids = {r["grade"]["code"]: r["batch_id"] for r in done["results"]}
    r = putaway(client, people["staff"], ids["A"], [(locs.bin1, 30, "600"), (locs.bin2, 20, "400")])
    assert r.status_code == 201, r.text
    r = putaway(client, people["staff"], ids["REJECTED"], [(locs.quarantine, 10, "200")])
    assert r.status_code == 201, r.text
    return Env(world, wh2, locs, locs2, z2bin, ids["A"], ids["REJECTED"], people, users)


def post(
    client: TestClient,
    h: dict[str, str],
    path: str,
    body: dict[str, Any] | None = None,
    key: str | None = None,
) -> Any:
    return client.post(f"{API}{path}", json=body, headers=write_headers(h, key))


def put(client: TestClient, h: dict[str, str], path: str, body: dict[str, Any]) -> Any:
    return client.put(f"{API}{path}", json=body, headers=write_headers(h))


def get(client: TestClient, h: dict[str, str], path: str, **params: Any) -> Any:
    r = client.get(f"{API}{path}", params=params, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def bal(db: Session, batch_id: str, loc: WarehouseLocation) -> tuple[int, Decimal]:
    row = db.execute(
        select(InventoryBalance.crates, InventoryBalance.kg).where(
            InventoryBalance.batch_id == uuid.UUID(batch_id),
            InventoryBalance.location_id == loc.id,
        )
    ).first()
    return (row[0], row[1]) if row else (0, Decimal("0"))


def batch_total(db: Session, batch_id: str) -> tuple[int, Decimal]:
    c, k = db.execute(
        select(func.sum(InventoryBalance.crates), func.sum(InventoryBalance.kg)).where(
            InventoryBalance.batch_id == uuid.UUID(batch_id)
        )
    ).one()
    return int(c or 0), Decimal(k or 0)


def movements(db: Session, batch_id: str, *types: str) -> list[InventoryMovement]:
    stmt = select(InventoryMovement).where(InventoryMovement.batch_id == uuid.UUID(batch_id))
    if types:
        stmt = stmt.where(InventoryMovement.movement_type.in_(types))
    return list(db.scalars(stmt.order_by(InventoryMovement.occurred_at, InventoryMovement.id)))


def transfer_pair(db: Session, batch_id: str) -> tuple[InventoryMovement, InventoryMovement]:
    """The (TRANSFER_OUT, TRANSFER_IN) rows of a batch's single transfer, by type (row order
    is not meaningful inside one test transaction, where every timestamp is equal)."""
    rows = {m.movement_type: m for m in movements(db, batch_id, "TRANSFER_OUT", "TRANSFER_IN")}
    assert set(rows) == {"TRANSFER_OUT", "TRANSFER_IN"}, rows
    return rows["TRANSFER_OUT"], rows["TRANSFER_IN"]


def ledger_matches_balances(db: Session, batch_id: str) -> bool:
    """Invariant: every balance equals the sum of its ledger rows."""
    sums = {
        loc: (int(c), Decimal(k))
        for loc, c, k in db.execute(
            select(
                InventoryMovement.location_id,
                func.sum(InventoryMovement.crates_delta),
                func.sum(InventoryMovement.kg_delta),
            )
            .where(InventoryMovement.batch_id == uuid.UUID(batch_id))
            .group_by(InventoryMovement.location_id)
        )
    }
    bals = {
        b.location_id: (b.crates, b.kg)
        for b in db.scalars(
            select(InventoryBalance).where(InventoryBalance.batch_id == uuid.UUID(batch_id))
        )
    }
    return sums == bals


def transfer_body(
    e: Env, src: WarehouseLocation, dest: WarehouseLocation, crates: int, kg: str, **kw: Any
) -> dict[str, Any]:
    return {
        "batch_id": kw.pop("batch_id", e.a),
        "source_location_id": str(src.id),
        "dest_location_id": str(dest.id),
        "crates": crates,
        "kg": kg,
        "reason": kw.pop("reason", "Consolidate bins"),
        **kw,
    }


def approved_transfer(
    client: TestClient,
    e: Env,
    src: WarehouseLocation,
    dest: WarehouseLocation,
    crates: int,
    kg: str,
    *,
    requester: str = "staff",
    approver: str = "manager",
    **kw: Any,
) -> dict[str, Any]:
    body = transfer_body(e, src, dest, crates, kg, submit=True, **kw)
    r = post(client, e.people[requester], "/transfers", body)
    assert r.status_code == 201, r.text
    r = post(client, e.people[approver], f"/transfers/{r.json()['id']}/approve")
    assert r.status_code == 200, r.text
    return dict(r.json())
