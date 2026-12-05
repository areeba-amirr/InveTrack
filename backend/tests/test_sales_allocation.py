"""Sales orders, availability, FEFO/FIFO allocation and reservations."""

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.time import business_today
from tests.phase5_helpers import (
    Env5,
    allocated_order,
    balance,
    build,
    confirmed_order,
    get,
    line,
    make_batch,
    order_body,
    post,
)

D = Decimal
TODAY = business_today()


@pytest.fixture
def e(client: TestClient, db: Session, make_user: Any, make_warehouse: Any) -> Env5:
    return build(client, db, make_user, make_warehouse)


def pieces(res: dict[str, Any], line_no: int = 1) -> list[tuple[str, int, str]]:
    ln = next(x for x in res["lines"] if x["line_no"] == line_no)
    return [(p["batch"]["batch_code"], p["crates"], p["kg"]) for p in ln["pieces"]]


# ------------------------------------------------------------------ orders


def test_create_edit_submit_draft_with_several_products(
    client: TestClient, db: Session, e: Env5
) -> None:
    b = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    before = balance(db, b, e.locs.bin1)
    body = order_body(e, [line(e, 5, "100"), line(e, 2, None, grade=None, product=e.world.lemon),
                          line(e, None, "50", grade=None, product=e.world.bulk)])  # fmt: skip
    r = post(client, e.people["sales"], "/sales-orders", body)
    assert r.status_code == 201, r.text
    o = r.json()
    assert (o["status"], o["order_number"][:3], len(o["lines"])) == ("DRAFT", "SO-", 3)
    assert o["delivery_address"] == "12 Mall Road, Lahore"  # defaulted from the customer
    assert o["lines"][0]["ordered"] == {"crates": 5, "kg": "100.000"}
    assert o["lines"][2]["ordered"] == {"crates": None, "kg": "50.000"}
    assert balance(db, b, e.locs.bin1) == before  # an order never changes stock

    upd = {
        **order_body(e, [line(e, 6, "120")]),
        "version": o["version"],
        "delivery_address": "Gate 2",
    }
    r = client.put(
        f"/api/v1/sales-orders/{o['id']}",
        json=upd,
        headers={**e.people["sales"], "Idempotency-Key": str(uuid.uuid4())},
    )
    assert (
        r.status_code == 200
        and len(r.json()["lines"]) == 1
        and r.json()["delivery_address"] == "Gate 2"
    )
    s = post(client, e.people["sales"], f"/sales-orders/{o['id']}/submit")
    assert s.json()["status"] == "SUBMITTED"
    again = client.put(
        f"/api/v1/sales-orders/{o['id']}",
        json={**upd, "version": None},
        headers={**e.people["sales"], "Idempotency-Key": str(uuid.uuid4())},
    )
    assert again.status_code == 409  # only drafts are editable


@pytest.mark.parametrize(
    "bad",
    [
        {"ordered_crates": 0},
        {"ordered_crates": -1},
        {"ordered_kg": "-5"},
        {"ordered_kg": "0"},
        {"ordered_kg": "1.2345"},
        {},  # neither unit
    ],
)
def test_invalid_quantities_rejected(client: TestClient, e: Env5, bad: dict[str, Any]) -> None:
    ln = {"product_id": str(e.world.orange.id), **bad}
    assert post(client, e.people["sales"], "/sales-orders", order_body(e, [ln])).status_code == 422


def test_reference_validation(client: TestClient, e: Env5) -> None:
    crates_for_bulk = order_body(e, [line(e, 3, None, grade=None, product=e.world.bulk)])
    assert post(client, e.people["sales"], "/sales-orders", crates_for_bulk).status_code == 422
    rejected = order_body(e, [line(e, 3, "10", grade="REJECTED")])
    r = post(client, e.people["sales"], "/sales-orders", rejected)
    assert r.status_code == 422 and "rejected" in r.json()["detail"].lower()
    bad_customer = {**order_body(e, [line(e, 1)]), "customer_id": str(uuid.uuid4())}
    assert post(client, e.people["sales"], "/sales-orders", bad_customer).status_code == 422
    other_wh = order_body(e, [line(e, 1)], warehouse_id=e.wh2.id)
    assert post(client, e.people["sales"], "/sales-orders", other_wh).status_code == 403
    late = order_body(
        e,
        [line(e, 1)],
        order_date=str(TODAY),
        requested_delivery_date=str(TODAY - timedelta(days=1)),
    )
    assert post(client, e.people["sales"], "/sales-orders", late).status_code == 422


def test_confirmation_rules(client: TestClient, e: Env5) -> None:
    o = post(
        client, e.people["sales"], "/sales-orders", order_body(e, [line(e, 1, "10")], submit=True)
    ).json()
    assert (
        post(client, e.people["sales"], f"/sales-orders/{o['id']}/confirm").status_code == 403
    )  # no permission
    assert post(client, e.people["staff"], f"/sales-orders/{o['id']}/confirm").status_code == 403
    mine = post(
        client, e.people["manager"], "/sales-orders", order_body(e, [line(e, 1)], submit=True)
    ).json()
    r = post(client, e.people["manager"], f"/sales-orders/{mine['id']}/confirm")
    assert r.status_code == 403 and "you created" in r.json()["detail"]
    ok = post(client, e.people["manager"], f"/sales-orders/{o['id']}/confirm")
    assert (
        ok.status_code == 200 and ok.json()["status"] == "CONFIRMED" and ok.json()["confirmed_by"]
    )
    assert (
        post(client, e.people["manager"], f"/sales-orders/{o['id']}/confirm").status_code == 409
    )  # duplicate
    draft = post(client, e.people["sales"], "/sales-orders", order_body(e, [line(e, 1)])).json()
    assert (
        post(client, e.people["manager"], f"/sales-orders/{draft['id']}/confirm").status_code == 409
    )  # not submitted


def test_cancelled_orders_cannot_proceed(client: TestClient, db: Session, e: Env5) -> None:
    b = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    o = confirmed_order(client, e, [line(e, 4, "80")])
    post(client, e.people["manager"], f"/sales-orders/{o['id']}/allocate")
    assert balance(db, b, e.locs.bin1)[2:] == (4, D("80.000"))
    assert (
        post(
            client, e.people["sales"], f"/sales-orders/{o['id']}/cancel", {"reason": "Changed mind"}
        ).status_code
        == 403
    )
    r = post(
        client,
        e.people["manager"],
        f"/sales-orders/{o['id']}/cancel",
        {"reason": "Customer changed mind"},
    )
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
    assert all(x["status"] == "CANCELLED" for x in r.json()["reservations"])
    assert balance(db, b, e.locs.bin1) == (
        10,
        D("200.000"),
        0,
        D("0.000"),
    )  # released, nothing physical changed
    for action in ("allocate", "confirm", "picking-tasks"):
        assert (
            post(client, e.people["manager"], f"/sales-orders/{o['id']}/{action}").status_code
            == 409
        )


# ------------------------------------------------------------------ availability


def test_availability_buckets(client: TestClient, db: Session, e: Env5) -> None:
    ok = make_batch(
        client, db, e, bin_=e.locs.bin1, crates=10, kg="200", best_before=TODAY + timedelta(days=9)
    )
    make_batch(
        client, db, e, bin_=e.locs.bin2, crates=4, kg="80", best_before=TODAY - timedelta(days=1)
    )  # expired
    make_batch(client, db, e, bin_=e.locs.quarantine, crates=3, kg="60", quarantine=True)
    make_batch(
        client, db, e, bin_=e.locs.bin2, crates=7, kg="140", put_away=(0, "0")
    )  # pending putaway
    make_batch(
        client, db, e, bin_=e.locs2.bin1, crates=50, kg="999", warehouse=e.wh2
    )  # other warehouse
    make_batch(client, db, e, bin_=e.locs.bin2, crates=6, kg="120", grade="B")
    allocated_order(client, e, [line(e, 2, "40")])
    a = get(client, e.people["sales"], "/stock/availability", product_id=str(e.world.orange.id),
            warehouse_id=str(e.world.warehouse.id), grade_id=str(e.grades["A"].id))  # fmt: skip
    t = a["totals"]
    assert (t["physical_crates"], t["reserved_crates"], t["available_crates"]) == (14, 2, 8)
    assert (t["physical_kg"], t["reserved_kg"], t["available_kg"]) == (
        "280.000",
        "40.000",
        "160.000",
    )
    assert (t["expired_crates"], t["quarantine_crates"], t["pending_putaway_crates"]) == (4, 3, 7)
    rows = {r["batch"]["id"]: r for r in a["rows"]}
    assert rows[ok]["rank"] == 1 and rows[ok]["available_crates"] == 8
    expired = [r for r in a["rows"] if not r["eligible"]]
    assert len(expired) == 1 and "Best-before" in expired[0]["excluded_reason"]
    assert all(r["batch"]["grade"]["code"] == "A" for r in a["rows"])  # grade filter
    assert client.get("/api/v1/stock/availability", params={"product_id": str(e.world.orange.id), "warehouse_id": str(e.wh2.id)},
                      headers=e.people["sales"]).status_code == 403  # fmt: skip


# ------------------------------------------------------------------ FEFO / FIFO


def test_fefo_earliest_best_before_first_and_fifo_fallback(
    client: TestClient, db: Session, e: Env5
) -> None:
    late = make_batch(
        client, db, e, bin_=e.locs.bin1, crates=5, kg="100", best_before=TODAY + timedelta(days=20)
    )
    soon = make_batch(
        client, db, e, bin_=e.locs.bin2, crates=5, kg="100", best_before=TODAY + timedelta(days=3)
    )
    est = make_batch(
        client, db, e, bin_=e.locs.bin2, crates=5, kg="100", estimated=TODAY + timedelta(days=10)
    )
    old_nodate = make_batch(
        client, db, e, bin_=e.locs.bin1, crates=5, kg="100", received_days_ago=30
    )
    new_nodate = make_batch(
        client, db, e, bin_=e.locs.bin1, crates=5, kg="100", received_days_ago=1
    )
    _, res = allocated_order(client, e, [line(e, 23, "460")])
    ids = [p["batch"]["id"] for p in res["lines"][0]["pieces"]]
    assert ids == [soon, est, late, old_nodate, new_nodate]
    bases = [p["allocation_basis"] for p in res["lines"][0]["pieces"]]
    assert bases == [
        "BEST_BEFORE",
        "ESTIMATED_EXPIRY",
        "BEST_BEFORE",
        "RECEIVED_DATE",
        "RECEIVED_DATE",
    ]
    assert res["lines"][0]["pieces"][-1]["crates"] == 3  # only what was still wanted
    assert res["fully_allocated"] and res["order_status"] == "RESERVED"


def test_passed_estimate_is_allocatable_but_flagged(
    client: TestClient, db: Session, e: Env5
) -> None:
    b = make_batch(
        client, db, e, bin_=e.locs.bin1, crates=5, kg="100", estimated=TODAY - timedelta(days=2)
    )
    _, res = allocated_order(client, e, [line(e, 1, "20")])
    p = res["lines"][0]["pieces"][0]
    assert (p["batch"]["id"], p["allocation_basis"], p["estimate_passed"]) == (
        b,
        "ESTIMATED_EXPIRY",
        True,
    )


def test_expired_stock_is_never_allocated(client: TestClient, db: Session, e: Env5) -> None:
    make_batch(
        client, db, e, bin_=e.locs.bin1, crates=5, kg="100", best_before=TODAY - timedelta(days=1)
    )
    o, res = allocated_order(client, e, [line(e, 1, "10")])
    assert res["lines"][0]["pieces"] == [] and res["lines"][0]["shortage"] == {
        "crates": 1,
        "kg": "10.000",
    }
    assert "No eligible" in res["lines"][0]["message"]
    assert get(client, e.people["manager"], f"/sales-orders/{o['id']}")["status"] == "CONFIRMED"


def test_partial_allocation_reports_shortage_and_keeps_ordered_qty(
    client: TestClient, db: Session, e: Env5
) -> None:
    make_batch(client, db, e, bin_=e.locs.bin1, crates=3, kg="60")
    o, res = allocated_order(client, e, [line(e, 10, "200")])
    ln = res["lines"][0]
    assert (ln["allocated"], ln["shortage"]) == (
        {"crates": 3, "kg": "60.000"},
        {"crates": 7, "kg": "140.000"},
    )
    d = get(client, e.people["manager"], f"/sales-orders/{o['id']}")
    assert d["status"] == "PARTIALLY_RESERVED"
    assert d["lines"][0]["ordered"] == {"crates": 10, "kg": "200.000"}  # never silently reduced
    # More stock arrives: a second allocation tops up only the shortfall.
    make_batch(client, db, e, bin_=e.locs.bin2, crates=20, kg="400")
    again = post(client, e.people["manager"], f"/sales-orders/{o['id']}/allocate").json()
    assert (
        again["lines"][0]["allocated"] == {"crates": 7, "kg": "140.000"}
        and again["order_status"] == "RESERVED"
    )
    third = post(client, e.people["manager"], f"/sales-orders/{o['id']}/allocate")
    assert (
        third.status_code == 200 and third.json()["lines"][0]["pieces"] == []
    )  # nothing duplicated


def test_grade_and_warehouse_restrictions(client: TestClient, db: Session, e: Env5) -> None:
    make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200", grade="B")
    make_batch(client, db, e, bin_=e.locs2.bin1, crates=10, kg="200", warehouse=e.wh2)
    _, res = allocated_order(client, e, [line(e, 2, "40", grade="A")])
    assert (
        res["lines"][0]["pieces"] == []
    )  # B in this warehouse and A in the other are both excluded
    _, any_grade = allocated_order(client, e, [line(e, 2, "40", grade=None)])
    assert [p["batch"]["grade"]["code"] for p in any_grade["lines"][0]["pieces"]] == ["B"]


def test_units_are_reserved_independently(client: TestClient, db: Session, e: Env5) -> None:
    a = make_batch(
        client, db, e, bin_=e.locs.bin1, crates=5, kg="200", best_before=TODAY + timedelta(days=2)
    )
    b = make_batch(
        client, db, e, bin_=e.locs.bin2, crates=20, kg="50", best_before=TODAY + timedelta(days=5)
    )
    _, res = allocated_order(client, e, [line(e, 10, "220")])
    assert pieces(res) == [(res["lines"][0]["pieces"][0]["batch"]["batch_code"], 5, "200.000"),
                           (res["lines"][0]["pieces"][1]["batch"]["batch_code"], 5, "20.000")]  # fmt: skip
    _, crates_only = allocated_order(client, e, [line(e, 3, None)])
    assert D(crates_only["lines"][0]["pieces"][0]["kg"]) == 0
    assert balance(db, a, e.locs.bin1) == (5, D("200.000"), 5, D("200.000"))
    assert balance(db, b, e.locs.bin2) == (20, D("50.000"), 8, D("20.000"))


# ------------------------------------------------------------------ reservations


def test_reservation_never_changes_physical_stock_and_blocks_double_booking(
    client: TestClient, db: Session, e: Env5
) -> None:
    b = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    _, r1 = allocated_order(client, e, [line(e, 7, "140")])
    assert balance(db, b, e.locs.bin1) == (10, D("200.000"), 7, D("140.000"))
    _, r2 = allocated_order(client, e, [line(e, 7, "140")])
    assert r2["lines"][0]["allocated"] == {"crates": 3, "kg": "60.000"}  # only what was still free
    assert balance(db, b, e.locs.bin1) == (10, D("200.000"), 10, D("200.000"))
    from app.models.inventory import InventoryMovement  # noqa: PLC0415

    assert (
        db.query(InventoryMovement).filter(InventoryMovement.batch_id == uuid.UUID(b)).count() == 1
    )  # putaway only


def test_reserved_stock_is_protected_from_phase4_operations(
    client: TestClient, db: Session, e: Env5
) -> None:
    b = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    allocated_order(client, e, [line(e, 8, "160")])
    waste = {"batch_id": b, "location_id": str(e.locs.bin1.id), "crates": 3, "kg": "60", "reason": "SPOILAGE",
             "description": "Mould found", "submit": True}  # fmt: skip
    r = post(client, e.people["staff"], "/wastage", waste)
    assert r.status_code == 422 and "reserved" in r.json()["detail"]
    tr = {"batch_id": b, "source_location_id": str(e.locs.bin1.id), "dest_location_id": str(e.locs.bin2.id),
          "crates": 3, "kg": "60", "reason": "Move"}  # fmt: skip
    assert post(client, e.people["staff"], "/transfers", tr).status_code == 422
    adj = {
        "batch_id": b,
        "location_id": str(e.locs.bin1.id),
        "crates_delta": -3,
        "kg_delta": "0",
        "reason": "Recount",
    }
    assert post(client, e.people["staff"], "/adjustments", adj).status_code == 422
    small = post(client, e.people["staff"], "/wastage", {**waste, "crates": 2, "kg": "40"})
    assert small.status_code == 201  # unreserved stock can still be used


def test_database_refuses_over_reservation(db: Session, client: TestClient, e: Env5) -> None:
    b = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    for sql in ("UPDATE invtrack.inventory_balances SET reserved_crates = 11 WHERE batch_id = :b",
                "UPDATE invtrack.inventory_balances SET reserved_kg = 200.001 WHERE batch_id = :b",
                "UPDATE invtrack.inventory_balances SET reserved_crates = -1 WHERE batch_id = :b"):  # fmt: skip
        nested = db.begin_nested()
        with pytest.raises(IntegrityError):
            db.execute(text(sql), {"b": uuid.UUID(b)})
        nested.rollback()


def test_release_reservation(client: TestClient, db: Session, e: Env5) -> None:
    b = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    o, res = allocated_order(client, e, [line(e, 4, "80")])
    rid = res["lines"][0]["pieces"][0]["reservation_id"]
    assert (
        post(
            client, e.people["sales"], f"/reservations/{rid}/release", {"reason": "Not needed"}
        ).status_code
        == 403
    )
    r = post(
        client,
        e.people["manager"],
        f"/reservations/{rid}/release",
        {"reason": "Customer reduced order"},
    )
    assert (
        r.status_code == 200
        and r.json()["status"] == "RELEASED"
        and r.json()["remaining_crates"] == 0
    )
    assert balance(db, b, e.locs.bin1)[2:] == (0, D("0.000"))
    assert get(client, e.people["manager"], f"/sales-orders/{o['id']}")["status"] == "CONFIRMED"
    assert (
        post(
            client, e.people["manager"], f"/reservations/{rid}/release", {"reason": "again"}
        ).status_code
        == 409
    )


def test_allocate_is_idempotent_per_key(client: TestClient, db: Session, e: Env5) -> None:
    b = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    o = confirmed_order(client, e, [line(e, 4, "80")])
    key = str(uuid.uuid4())
    r1 = post(client, e.people["manager"], f"/sales-orders/{o['id']}/allocate", key=key)
    r2 = post(client, e.people["manager"], f"/sales-orders/{o['id']}/allocate", key=key)
    assert (r1.status_code, r2.headers.get("Idempotent-Replay")) == (200, "true")
    assert balance(db, b, e.locs.bin1)[2:] == (4, D("80.000"))


def test_preview_reserves_nothing(client: TestClient, db: Session, e: Env5) -> None:
    b = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    o = confirmed_order(client, e, [line(e, 4, "80")])
    p = get(client, e.people["sales"], f"/sales-orders/{o['id']}/allocation-preview")
    assert p["mode"] == "preview" and p["lines"][0]["allocated"] == {"crates": 4, "kg": "80.000"}
    assert balance(db, b, e.locs.bin1)[2:] == (0, D("0.000"))
