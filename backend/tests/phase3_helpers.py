"""Builders for Phase 3 tests: verified GRNs, grades, locations, inspections, putaway."""

from dataclasses import dataclass
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.master import ProductGrade
from app.models.warehouse import Warehouse, WarehouseLocation
from tests.conftest import write_headers
from tests.procurement_helpers import API, World, approved_po, grn_line, po_body, receive


@dataclass
class Locations:
    zone: WarehouseLocation
    rack: WarehouseLocation
    bin1: WarehouseLocation
    bin2: WarehouseLocation
    inactive_bin: WarehouseLocation
    quarantine: WarehouseLocation


def grades(db: Session) -> dict[str, ProductGrade]:
    return {g.code: g for g in db.scalars(select(ProductGrade))}


def make_locations(db: Session, wh: Warehouse) -> Locations:
    def add(
        t: str, code: str, parent: WarehouseLocation | None = None, active: bool = True
    ) -> WarehouseLocation:
        loc = WarehouseLocation(
            warehouse_id=wh.id,
            parent_id=parent.id if parent else None,
            parent_type=parent.location_type if parent else None,
            location_type=t,
            code=code,
            full_code=f"{parent.full_code}-{code}" if parent else code,
            is_active=active,
        )
        db.add(loc)
        db.flush()
        return loc

    zone = add("ZONE", "Z1")
    rack = add("RACK", "R1", zone)
    locs = Locations(
        zone,
        rack,
        add("BIN", "B1", rack),
        add("BIN", "B2", rack),
        add("BIN", "B9", rack, active=False),
        add("QUARANTINE", "QA1"),
    )
    db.commit()
    return locs


def verified_grn(
    client: TestClient,
    people: dict[str, Any],
    world: World,
    *,
    crates: int = 100,
    kg: str = "2000.000",
    product: Any = None,
) -> dict[str, Any]:
    product = product or world.orange
    line: dict[str, Any] = {"product_id": str(product.id), "ordered_kg": kg}
    if product.track_crates:
        line["ordered_crates"] = crates
    po = approved_po(client, people["manager"], people["admin"], po_body(world, [line]))
    r = receive(
        client,
        people["staff"],
        po,
        [grn_line(po, 0, crates=crates if product.track_crates else None, net=kg)],
        verifier=people["manager"],
    )
    assert r.status_code == 200, r.text
    return dict(r.json())


def result(
    grade: ProductGrade, crates: int | None, kg: str | None, reason: str | None = None
) -> dict[str, Any]:
    body: dict[str, Any] = {"grade_id": str(grade.id), "crates": crates, "kg": kg}
    if reason:
        body["rejection_reason"] = reason
    return body


def create_inspection(
    client: TestClient,
    h: dict[str, str],
    grn_item_id: str,
    results: list[dict[str, Any]],
    **extra: Any,
) -> Any:
    return client.post(
        f"{API}/quality/inspections",
        json={"grn_item_id": grn_item_id, "results": results, **extra},
        headers=write_headers(h),
    )


def complete(
    client: TestClient, h: dict[str, str], inspection_id: str, key: str | None = None
) -> Any:
    return client.post(
        f"{API}/quality/inspections/{inspection_id}/complete", headers=write_headers(h, key)
    )


def inspect_and_complete(
    client: TestClient,
    h: dict[str, str],
    grn_item_id: str,
    results: list[dict[str, Any]],
    **extra: Any,
) -> dict[str, Any]:
    r = create_inspection(client, h, grn_item_id, results, **extra)
    assert r.status_code == 201, r.text
    done = complete(client, h, r.json()["id"])
    assert done.status_code == 200, done.text
    return dict(done.json())


def putaway(
    client: TestClient,
    h: dict[str, str],
    batch_id: str,
    lines: list[tuple[Any, int, str]],
    key: str | None = None,
) -> Any:
    body = {
        "batch_id": batch_id,
        "lines": [{"location_id": str(loc.id), "crates": c, "kg": k} for loc, c, k in lines],
    }
    return client.post(f"{API}/putaways", json=body, headers=write_headers(h, key))
