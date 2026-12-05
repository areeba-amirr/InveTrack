"""Purchase order creation, editing, approval, rejection, amendment and cancellation."""

import re
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.audit import AuditLog
from tests.conftest import login, write_headers
from tests.procurement_helpers import (
    API,
    World,
    act,
    approved_po,
    create_grn,
    create_po,
    get_po,
    grn_line,
    make_world,
    po_body,
)


@pytest.fixture
def world(db: Session) -> World:
    return make_world(db)


@pytest.fixture
def people(client: TestClient, make_user: Any, world: World) -> dict[str, Any]:
    return {
        "manager": login(client, make_user("WAREHOUSE_MANAGER", warehouses=[world.warehouse])),
        "staff": login(client, make_user("WAREHOUSE_STAFF", warehouses=[world.warehouse])),
        "admin": login(client, make_user("ADMIN", all_warehouses=True)),
        "admin2": login(client, make_user("ADMIN", all_warehouses=True)),
    }


def test_create_draft_po_with_independent_crates_and_kg(
    client: TestClient, world: World, people: dict[str, Any]
) -> None:
    body = po_body(world, [
        {"product_id": str(world.orange.id), "ordered_crates": 100, "ordered_kg": "2000.000", "unit_price": "85.50", "price_unit": "KG"},
        {"product_id": str(world.lemon.id), "ordered_crates": 40},
        {"product_id": str(world.bulk.id), "ordered_kg": "500.250"},
    ], notes="Season start")  # fmt: skip
    po = create_po(client, people["manager"], body)
    assert re.fullmatch(r"PO-\d{4}-\d{5}", po["po_number"])
    assert po["status"] == "DRAFT" and po["actions"][:2] == ["edit", "submit"]
    lines = po["lines"]
    assert (
        lines[1]["ordered_kg"] is None and lines[1]["ordered_crates"] == 40
    )  # kg not derived from crates
    assert lines[2]["ordered_crates"] is None and lines[2]["ordered_kg"] == "500.250"
    assert lines[0]["line_value"] == "171000.00"
    assert po["totals"] == {
        "ordered_crates": 140,
        "ordered_kg": "2500.250",
        "received_crates": 0,
        "received_kg": "0.000",
    }
    assert po["created_by"]["email"]


@pytest.mark.parametrize(
    ("patch", "fragment"),
    [
        ({"lines": []}, "at least 1"),
        ({"lines": [{"product_id": "PRODUCT"}]}, "ordered quantity"),
        (
            {"lines": [{"product_id": "PRODUCT", "ordered_kg": "10", "unit_price": "5"}]},
            "unit price",
        ),
        ({"lines": [{"product_id": "PRODUCT", "ordered_crates": 0}]}, "greater than 0"),
        ({"lines": [{"product_id": "PRODUCT", "ordered_kg": "-1"}]}, "greater than 0"),
        ({"order_date": "2026-11-10", "expected_date": "2026-11-01"}, "before the order date"),
    ],
)
def test_po_validation(
    client: TestClient, world: World, people: dict[str, Any], patch: dict[str, Any], fragment: str
) -> None:
    body = po_body(world, **{k: v for k, v in patch.items() if k != "lines"})
    if "lines" in patch:
        body["lines"] = [{**ln, "product_id": str(world.orange.id)} for ln in patch["lines"]]
    r = client.post(f"{API}/purchase-orders", json=body, headers=write_headers(people["manager"]))
    assert r.status_code == 422, r.text
    assert fragment in r.text


def test_po_business_validation(
    client: TestClient, world: World, people: dict[str, Any], db: Session
) -> None:
    h = people["manager"]
    crates_for_bulk = po_body(world, [{"product_id": str(world.bulk.id), "ordered_crates": 5}])
    r = client.post(f"{API}/purchase-orders", json=crates_for_bulk, headers=write_headers(h))
    assert r.status_code == 422 and "not tracked in crates" in r.text
    dup = po_body(
        world,
        [
            {"product_id": str(world.orange.id), "ordered_kg": "1"},
            {"product_id": str(world.orange.id), "ordered_kg": "2"},
        ],
    )
    assert (
        client.post(f"{API}/purchase-orders", json=dup, headers=write_headers(h)).status_code == 422
    )
    world.supplier.is_active = False
    db.commit()
    r = client.post(f"{API}/purchase-orders", json=po_body(world), headers=write_headers(h))
    assert r.status_code == 422 and r.json()["field"] == "supplier_id"


def test_permissions_to_create(
    client: TestClient, world: World, people: dict[str, Any], as_role: Any
) -> None:
    assert (
        client.post(
            f"{API}/purchase-orders", json=po_body(world), headers=write_headers(people["staff"])
        ).status_code
        == 403
    )
    assert client.get(f"{API}/purchase-orders", headers=as_role("SALES_STAFF")).status_code == 403
    assert client.get(f"{API}/purchase-orders").status_code == 401


def test_edit_only_while_draft_with_version_check(
    client: TestClient, world: World, people: dict[str, Any]
) -> None:
    h = people["manager"]
    po = create_po(client, h, po_body(world))
    body = {
        **po_body(
            world,
            [{"product_id": str(world.orange.id), "ordered_crates": 120, "ordered_kg": "2400"}],
        ),
        "version": po["version"],
    }
    r = client.put(f"{API}/purchase-orders/{po['id']}", json=body, headers=write_headers(h))
    assert r.status_code == 200 and r.json()["lines"][0]["ordered_crates"] == 120
    stale = client.put(f"{API}/purchase-orders/{po['id']}", json=body, headers=write_headers(h))
    assert stale.status_code == 409
    act(client, h, po["id"], "submit")
    locked = client.put(
        f"{API}/purchase-orders/{po['id']}",
        json={**body, "version": r.json()["version"] + 1},
        headers=write_headers(h),
    )
    assert locked.status_code == 409 and "pending approval" in locked.text


def test_approval_permissions_and_segregation_of_duties(
    client: TestClient, world: World, people: dict[str, Any], as_role: Any
) -> None:
    po = create_po(client, people["manager"], po_body(world))
    assert (
        act(client, people["manager"], po["id"], "approve").status_code == 403
    )  # not submitted, and no permission
    assert act(client, people["manager"], po["id"], "submit").json()["status"] == "PENDING_APPROVAL"
    assert (
        act(client, people["manager"], po["id"], "approve").status_code == 403
    )  # manager lacks approve
    own = create_po(client, people["admin"], po_body(world))
    act(client, people["admin"], own["id"], "submit")
    r = act(client, people["admin"], own["id"], "approve")
    assert r.status_code == 403 and "you created" in r.text  # no self-approval
    approved = act(client, people["admin"], po["id"], "approve").json()
    assert approved["status"] == "APPROVED" and approved["approved_by"] and approved["approved_at"]
    assert "receive" in approved["actions"] and "approve" not in approved["actions"]
    # Super Admin may approve their own PO.
    sa = as_role("SUPER_ADMIN")
    po_sa = create_po(client, sa, po_body(world))
    act(client, sa, po_sa["id"], "submit")
    assert act(client, sa, po_sa["id"], "approve").status_code == 200


def test_reject_returns_to_draft_with_reason(
    client: TestClient, world: World, people: dict[str, Any]
) -> None:
    po = create_po(client, people["manager"], po_body(world))
    act(client, people["manager"], po["id"], "submit")
    assert act(client, people["admin"], po["id"], "reject").status_code == 422  # reason required
    r = act(client, people["admin"], po["id"], "reject", reason="Price too high, renegotiate")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "DRAFT" and body["rejection_reason"] == "Price too high, renegotiate"
    assert "edit" in get_po(client, people["manager"], po["id"])["actions"]


def test_reopen_is_the_controlled_amendment_path(
    client: TestClient, world: World, people: dict[str, Any]
) -> None:
    po = approved_po(client, people["manager"], people["admin"], po_body(world))
    edit = {**po_body(world), "version": po["version"]}
    assert (
        client.put(
            f"{API}/purchase-orders/{po['id']}", json=edit, headers=write_headers(people["manager"])
        ).status_code
        == 409
    )
    assert (
        act(client, people["manager"], po["id"], "reopen", reason="Quantity change").status_code
        == 403
    )
    r = act(client, people["admin"], po["id"], "reopen", reason="Supplier changed quantity")
    assert (
        r.status_code == 200 and r.json()["status"] == "DRAFT" and r.json()["approved_by"] is None
    )
    # After any receiving, amendment is no longer possible.
    po2 = approved_po(client, people["manager"], people["admin"], po_body(world))
    assert (
        create_grn(client, people["staff"], po2, [grn_line(po2, crates=10, net="200")]).status_code
        == 201
    )
    assert act(client, people["admin"], po2["id"], "reopen", reason="Too late").status_code == 409


def test_cancellation_rules(client: TestClient, world: World, people: dict[str, Any]) -> None:
    draft = create_po(client, people["manager"], po_body(world))
    assert (
        act(client, people["manager"], draft["id"], "cancel").status_code == 422
    )  # reason required
    r = act(client, people["manager"], draft["id"], "cancel", reason="Duplicate order")
    assert (
        r.status_code == 200
        and r.json()["status"] == "CANCELLED"
        and r.json()["cancel_reason"] == "Duplicate order"
    )
    assert act(client, people["manager"], draft["id"], "submit").status_code == 409

    po = approved_po(client, people["manager"], people["admin"], po_body(world))
    assert (
        act(client, people["manager"], po["id"], "cancel", reason="No longer needed").status_code
        == 403
    )
    assert (
        act(client, people["staff"], po["id"], "cancel", reason="No longer needed").status_code
        == 403
    )
    assert (
        act(client, people["admin"], po["id"], "cancel", reason="No longer needed").json()["status"]
        == "CANCELLED"
    )
    # Cancelled POs cannot receive goods.
    r = create_grn(client, people["staff"], po, [grn_line(po, crates=10, net="200")])
    assert r.status_code == 409 and "approved purchase order" in r.text


def test_cannot_cancel_po_with_open_receipts(
    client: TestClient, world: World, people: dict[str, Any]
) -> None:
    po = approved_po(client, people["manager"], people["admin"], po_body(world))
    assert (
        create_grn(client, people["staff"], po, [grn_line(po, crates=10, net="200")]).status_code
        == 201
    )
    r = act(client, people["admin"], po["id"], "cancel", reason="Stop")
    assert r.status_code == 409 and "still open" in r.text


def test_po_list_search_filter_sort_and_scope(
    client: TestClient, world: World, people: dict[str, Any], make_user: Any, make_warehouse: Any
) -> None:
    a = create_po(client, people["manager"], po_body(world))
    b = approved_po(client, people["manager"], people["admin"], po_body(world))
    h = people["manager"]
    listing = client.get(
        f"{API}/purchase-orders", params={"q": world.supplier.name, "sort": "po_number"}, headers=h
    ).json()
    numbers = [i["po_number"] for i in listing["items"]]
    assert numbers == sorted(numbers) and {a["po_number"], b["po_number"]} <= set(numbers)
    approved = client.get(
        f"{API}/purchase-orders",
        params={"status": "APPROVED", "supplier_id": str(world.supplier.id)},
        headers=h,
    ).json()
    assert [i["id"] for i in approved["items"]] == [b["id"]]
    # Another warehouse's manager sees nothing of this PO.
    other = login(client, make_user("WAREHOUSE_MANAGER", warehouses=[make_warehouse()]))
    assert client.get(f"{API}/purchase-orders/{a['id']}", headers=other).status_code == 404
    assert (
        client.get(
            f"{API}/purchase-orders", params={"q": world.supplier.name}, headers=other
        ).json()["total"]
        == 0
    )
    # Cannot create a PO for a warehouse you cannot access.
    r = client.post(f"{API}/purchase-orders", json=po_body(world), headers=write_headers(other))
    assert r.status_code == 422 and r.json()["field"] == "warehouse_id"


def test_po_lifecycle_is_audited(
    client: TestClient, world: World, people: dict[str, Any], db: Session
) -> None:
    po = create_po(client, people["manager"], po_body(world))
    act(client, people["manager"], po["id"], "submit")
    act(client, people["admin"], po["id"], "reject", reason="Fix price")
    act(client, people["manager"], po["id"], "submit")
    act(client, people["admin"], po["id"], "approve")
    act(client, people["admin"], po["id"], "cancel", reason="Season over")
    actions = [
        log.action
        for log in db.scalars(
            select(AuditLog).where(AuditLog.entity_id == po["id"]).order_by(AuditLog.id)
        )
    ]
    assert actions == ["CREATE", "SUBMIT", "REJECT", "SUBMIT", "APPROVE", "CANCEL"]
