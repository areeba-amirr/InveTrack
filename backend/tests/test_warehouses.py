"""Warehouse access restrictions and the Zone -> Rack -> Bin hierarchy."""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.warehouse import WarehouseLocation
from tests.conftest import login, write_headers

API = "/api/v1"


def _loc(
    client: TestClient, h: dict[str, str], wh: Any, type_: str, code: str, parent: str | None = None
) -> Any:
    body = {"warehouse_id": str(wh.id), "location_type": type_, "code": code}
    if parent:
        body["parent_id"] = parent
    return client.post(f"{API}/locations", json=body, headers=write_headers(h))


# ------------------------------------------------------------------ access restrictions


def test_users_only_see_assigned_warehouses(
    client: TestClient, make_user: Any, make_warehouse: Any
) -> None:
    wh1, wh2 = make_warehouse("KHI1"), make_warehouse("LHE1")
    manager = login(client, make_user("WAREHOUSE_MANAGER", warehouses=[wh1]))
    listing = client.get(f"{API}/warehouses", params={"page_size": 500}, headers=manager).json()
    codes = {w["code"] for w in listing["items"]}
    assert "KHI1" in codes and "LHE1" not in codes
    assert client.get(f"{API}/warehouses/{wh1.id}", headers=manager).status_code == 200
    assert (
        client.get(f"{API}/warehouses/{wh2.id}", headers=manager).status_code == 404
    )  # existence hidden


def test_all_warehouses_flag_grants_every_warehouse(
    client: TestClient, make_user: Any, make_warehouse: Any
) -> None:
    wh = make_warehouse("ISB1")
    staff = login(client, make_user("WAREHOUSE_STAFF", all_warehouses=True))
    assert client.get(f"{API}/warehouses/{wh.id}", headers=staff).status_code == 200


def test_cannot_manage_locations_in_unassigned_warehouse(
    client: TestClient, make_user: Any, make_warehouse: Any
) -> None:
    wh1, wh2 = make_warehouse(), make_warehouse()
    manager = login(client, make_user("WAREHOUSE_MANAGER", warehouses=[wh1]))
    assert _loc(client, manager, wh1, "ZONE", "Z01").status_code == 201
    assert _loc(client, manager, wh2, "ZONE", "Z01").status_code == 404
    listing = client.get(f"{API}/locations", params={"warehouse_id": str(wh2.id)}, headers=manager)
    assert listing.status_code == 404


def test_locations_list_is_scoped(
    client: TestClient, as_role: Any, make_user: Any, make_warehouse: Any
) -> None:
    wh1, wh2 = make_warehouse(), make_warehouse()
    admin = as_role("SUPER_ADMIN")
    z1 = _loc(client, admin, wh1, "ZONE", "Z01").json()
    z2 = _loc(client, admin, wh2, "ZONE", "Z02").json()
    staff = login(client, make_user("WAREHOUSE_STAFF", warehouses=[wh1]))
    ids = {
        i["id"]
        for i in client.get(f"{API}/locations", params={"page_size": 500}, headers=staff).json()[
            "items"
        ]
    }
    assert z1["id"] in ids and z2["id"] not in ids
    assert client.get(f"{API}/locations/{z2['id']}", headers=staff).status_code == 404
    # Staff can read but not manage locations.
    assert _loc(client, staff, wh1, "ZONE", "Z03").status_code == 403


def test_warehouse_creation_rules(client: TestClient, make_user: Any, make_warehouse: Any) -> None:
    manager = login(client, make_user("WAREHOUSE_MANAGER", warehouses=[make_warehouse()]))
    body = {"code": "NEW1", "name": "New"}
    assert (
        client.post(f"{API}/warehouses", json=body, headers=write_headers(manager)).status_code
        == 403
    )
    scoped_admin = login(client, make_user("ADMIN", all_warehouses=False))
    assert (
        client.post(f"{API}/warehouses", json=body, headers=write_headers(scoped_admin)).status_code
        == 403
    )
    global_admin = login(client, make_user("ADMIN", all_warehouses=True))
    r = client.post(f"{API}/warehouses", json=body, headers=write_headers(global_admin))
    assert r.status_code == 201 and r.json()["code"] == "NEW1"


# ------------------------------------------------------------------ hierarchy


def test_build_hierarchy_and_full_codes(
    client: TestClient, as_role: Any, make_warehouse: Any
) -> None:
    wh = make_warehouse()
    h = as_role("SUPER_ADMIN")
    zone = _loc(client, h, wh, "ZONE", "z01").json()
    rack = _loc(client, h, wh, "RACK", "R03", zone["id"]).json()
    bin_ = _loc(client, h, wh, "BIN", "B02", rack["id"])
    assert bin_.status_code == 201
    assert zone["full_code"] == "Z01" and rack["full_code"] == "Z01-R03"
    assert bin_.json()["full_code"] == "Z01-R03-B02"
    children = client.get(f"{API}/locations", params={"parent_id": zone["id"]}, headers=h).json()
    assert [c["id"] for c in children["items"]] == [rack["id"]]
    assert client.get(f"{API}/locations/{zone['id']}", headers=h).json()["child_count"] == 1


@pytest.mark.parametrize(
    ("type_", "parent_kind", "expected"),
    [
        ("RACK", None, 422),  # rack needs a zone
        ("BIN", None, 422),  # bin needs a rack
        ("ZONE", "zone", 422),  # zone has no parent
        ("BIN", "zone", 422),  # bin directly in zone
        ("RACK", "rack", 422),  # rack in rack
        ("RACK", "zone", 201),
    ],
)
def test_invalid_parent_child_combinations_rejected(
    client: TestClient,
    as_role: Any,
    make_warehouse: Any,
    type_: str,
    parent_kind: str | None,
    expected: int,
) -> None:
    wh = make_warehouse()
    h = as_role("SUPER_ADMIN")
    zone = _loc(client, h, wh, "ZONE", "Z01").json()
    rack = _loc(client, h, wh, "RACK", "R01", zone["id"]).json()
    parent = {"zone": zone["id"], "rack": rack["id"], None: None}[parent_kind]
    assert _loc(client, h, wh, type_, "X9", parent).status_code == expected


def test_parent_must_be_in_same_warehouse(
    client: TestClient, as_role: Any, make_warehouse: Any
) -> None:
    wh1, wh2 = make_warehouse(), make_warehouse()
    h = as_role("SUPER_ADMIN")
    zone_other = _loc(client, h, wh2, "ZONE", "Z01").json()
    assert _loc(client, h, wh1, "RACK", "R01", zone_other["id"]).status_code == 422


def test_location_codes_unique_per_parent(
    client: TestClient, as_role: Any, make_warehouse: Any
) -> None:
    wh = make_warehouse()
    h = as_role("SUPER_ADMIN")
    z1 = _loc(client, h, wh, "ZONE", "Z01").json()
    z2 = _loc(client, h, wh, "ZONE", "Z02").json()
    assert _loc(client, h, wh, "RACK", "R01", z1["id"]).status_code == 201
    dup = _loc(client, h, wh, "RACK", "r01", z1["id"])
    assert dup.status_code == 409 and dup.json()["field"] == "code"
    assert (
        _loc(client, h, wh, "RACK", "R01", z2["id"]).status_code == 201
    )  # same code, other parent
    assert _loc(client, h, wh, "ZONE", "Z01").status_code == 409
    assert _loc(client, h, make_warehouse(), "ZONE", "Z01").status_code == 201  # other warehouse
    assert _loc(client, h, wh, "ZONE", "Z-1").status_code == 422  # hyphen reserved as separator


def test_database_enforces_hierarchy_even_without_the_api(db: Session, make_warehouse: Any) -> None:
    wh1, wh2 = make_warehouse(), make_warehouse()
    zone = WarehouseLocation(warehouse_id=wh1.id, location_type="ZONE", code="Z1", full_code="Z1")
    db.add(zone)
    db.flush()
    bad_rows = [
        # bin directly under a zone
        dict(warehouse_id=wh1.id, parent_id=zone.id, parent_type="ZONE", location_type="BIN", code="B1", full_code="Z1-B1"),
        # rack claiming a parent of the wrong declared type
        dict(warehouse_id=wh1.id, parent_id=zone.id, parent_type="RACK", location_type="BIN", code="B2", full_code="Z1-B2"),
        # rack whose parent lives in another warehouse
        dict(warehouse_id=wh2.id, parent_id=zone.id, parent_type="ZONE", location_type="RACK", code="R1", full_code="Z1-R1"),
    ]  # fmt: skip
    for row in bad_rows:
        nested = db.begin_nested()
        db.add(WarehouseLocation(id=uuid.uuid4(), **row))
        with pytest.raises(IntegrityError):
            db.flush()
        nested.rollback()


def test_deactivation_rules(client: TestClient, as_role: Any, make_warehouse: Any) -> None:
    wh = make_warehouse()
    h = as_role("SUPER_ADMIN")
    zone = _loc(client, h, wh, "ZONE", "Z01").json()
    rack = _loc(client, h, wh, "RACK", "R01", zone["id"]).json()
    blocked = client.patch(
        f"{API}/locations/{zone['id']}", json={"is_active": False}, headers=write_headers(h)
    )
    assert blocked.status_code == 422
    assert (
        client.patch(
            f"{API}/locations/{rack['id']}", json={"is_active": False}, headers=write_headers(h)
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"{API}/locations/{zone['id']}", json={"is_active": False}, headers=write_headers(h)
        ).status_code
        == 200
    )
    # Cannot reactivate a child under an inactive parent, or add under it.
    assert (
        client.patch(
            f"{API}/locations/{rack['id']}", json={"is_active": True}, headers=write_headers(h)
        ).status_code
        == 422
    )
    assert _loc(client, h, wh, "RACK", "R02", zone["id"]).status_code == 422
    # Inactive warehouse accepts no new locations.
    client.patch(f"{API}/warehouses/{wh.id}", json={"is_active": False}, headers=write_headers(h))
    assert _loc(client, h, wh, "ZONE", "Z09").status_code == 422
