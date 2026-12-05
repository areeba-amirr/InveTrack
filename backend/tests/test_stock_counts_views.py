"""Physical stock counts, reconciliation, and the inventory dashboard / stock views."""

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.time import business_today
from app.models.stock_ops import StockAdjustment
from tests.conftest import login
from tests.phase4_helpers import (
    Env,
    bal,
    build,
    get,
    ledger_matches_balances,
    movements,
    post,
    put,
)

D = Decimal


@pytest.fixture
def e(client: TestClient, db: Session, make_user: Any, make_warehouse: Any) -> Env:
    return build(client, db, make_user, make_warehouse)


def open_count(
    client: TestClient, e: Env, location: Any = None, who: str = "staff"
) -> dict[str, Any]:
    body: dict[str, Any] = {"warehouse_id": str(e.world.warehouse.id)}
    if location is not None:
        body["location_id"] = str(location.id)
    r = post(client, e.people[who], "/stock-counts", body)
    assert r.status_code == 201, r.text
    return dict(r.json())


def enter(
    client: TestClient, e: Env, count: dict[str, Any], values: dict[str, tuple[int, str]]
) -> dict[str, Any]:
    """values: location full_code -> (physical crates, physical kg)."""
    lines = [
        {"line_id": ln["id"], "physical_crates": values[ln["location"]["full_code"]][0],
         "physical_kg": values[ln["location"]["full_code"]][1]}
        for ln in count["lines"] if ln["location"]["full_code"] in values
    ]  # fmt: skip
    r = put(client, e.people["staff"], f"/stock-counts/{count['id']}/lines", {"lines": lines})
    assert r.status_code == 200, r.text
    return dict(r.json())


# ------------------------------------------------------------------ counts


def test_count_snapshots_scope(client: TestClient, e: Env) -> None:
    whole = open_count(client, e)
    assert whole["count_number"].startswith("SC-") and whole["status"] == "OPEN"
    assert sorted((ln["location"]["full_code"], ln["system_crates"], ln["system_kg"]) for ln in whole["lines"]) == [
        ("QA1", 10, "200.000"), ("Z1-R1-B1", 30, "600.000"), ("Z1-R1-B2", 20, "400.000"),
    ]  # fmt: skip
    rack = open_count(client, e, e.locs.rack)
    assert {ln["location"]["full_code"] for ln in rack["lines"]} == {"Z1-R1-B1", "Z1-R1-B2"}
    one = open_count(client, e, e.locs.bin2)
    assert [ln["location"]["full_code"] for ln in one["lines"]] == ["Z1-R1-B2"]
    empty = post(client, e.people["staff"], "/stock-counts",
                 {"warehouse_id": str(e.world.warehouse.id), "location_id": str(e.z2bin.id)})  # fmt: skip
    assert empty.status_code == 422
    other = post(client, e.people["staff"], "/stock-counts", {"warehouse_id": str(e.wh2.id)})
    assert other.status_code == 403
    assert (
        post(
            client, e.people["sales"], "/stock-counts", {"warehouse_id": str(e.world.warehouse.id)}
        ).status_code
        == 403
    )


def test_counting_never_changes_stock_and_shows_variance(
    client: TestClient, db: Session, e: Env
) -> None:
    c = open_count(client, e, e.locs.rack)
    c = enter(client, e, c, {"Z1-R1-B1": (29, "585.500"), "Z1-R1-B2": (20, "400.000")})
    by = {ln["location"]["full_code"]: ln for ln in c["lines"]}
    assert (by["Z1-R1-B1"]["variance_crates"], by["Z1-R1-B1"]["variance_kg"]) == (-1, "-14.500")
    assert (by["Z1-R1-B2"]["variance_crates"], by["Z1-R1-B2"]["variance_kg"]) == (0, "0.000")
    assert (c["totals"]["counted"], c["totals"]["with_variance"]) == (2, 1)
    assert (c["totals"]["system_crates"], c["totals"]["physical_crates"]) == (50, 49)
    assert bal(db, e.a, e.locs.bin1) == (30, D("600.000"))
    assert movements(db, e.a, "RECONCILIATION_INCREASE", "RECONCILIATION_DECREASE") == []


def test_submit_requires_every_line(client: TestClient, e: Env) -> None:
    c = open_count(client, e, e.locs.rack)
    enter(client, e, c, {"Z1-R1-B1": (30, "600")})
    r = post(client, e.people["staff"], f"/stock-counts/{c['id']}/submit")
    assert r.status_code == 422 and "missing" in r.json()["detail"]


def test_approval_generates_and_applies_reconciliation(
    client: TestClient, db: Session, e: Env
) -> None:
    c = open_count(client, e)
    c = enter(
        client, e, c, {"Z1-R1-B1": (29, "585.500"), "Z1-R1-B2": (21, "400"), "QA1": (10, "200")}
    )
    c = post(client, e.people["staff"], f"/stock-counts/{c['id']}/submit").json()
    assert c["status"] == "SUBMITTED"
    assert put(client, e.people["staff"], f"/stock-counts/{c['id']}/lines",
               {"lines": [{"line_id": c["lines"][0]["id"], "physical_crates": 1, "physical_kg": "1"}]}).status_code == 409  # fmt: skip
    # The counter cannot approve their own count.
    staff_mgr = post(client, e.people["staff"], f"/stock-counts/{c['id']}/approve", {})
    assert staff_mgr.status_code == 403
    r = post(
        client, e.people["manager"], f"/stock-counts/{c['id']}/approve", {"review_notes": "Checked"}
    )
    assert r.status_code == 200, r.text
    c = r.json()
    assert c["status"] == "APPROVED"
    by = {ln["location"]["full_code"]: ln for ln in c["lines"]}
    assert by["QA1"]["adjustment_id"] is None  # no variance, no adjustment
    assert by["Z1-R1-B1"]["adjustment_status"] == by["Z1-R1-B2"]["adjustment_status"] == "APPLIED"
    assert bal(db, e.a, e.locs.bin1) == (29, D("585.500"))
    assert bal(db, e.a, e.locs.bin2) == (21, D("400.000"))
    rec = movements(db, e.a, "RECONCILIATION_INCREASE", "RECONCILIATION_DECREASE")
    assert sorted((m.movement_type, m.crates_delta, m.kg_delta) for m in rec) == [
        ("RECONCILIATION_DECREASE", -1, D("-14.500")), ("RECONCILIATION_INCREASE", 1, D("0.000")),
    ]  # fmt: skip
    adj = get(client, e.people["manager"], f"/adjustments/{by['Z1-R1-B1']['adjustment_id']}")
    assert (adj["adjustment_type"], adj["stock_count_number"]) == (
        "PHYSICAL_COUNT",
        c["count_number"],
    )
    assert adj["expected"] == {"crates": 30, "kg": "600.000"}
    assert ledger_matches_balances(db, e.a)
    # Can never be reconciled twice.
    assert (
        post(client, e.people["manager"], f"/stock-counts/{c['id']}/approve", {}).status_code == 409
    )
    assert post(client, e.people["manager"], f"/adjustments/{adj['id']}/apply").status_code == 409
    assert len(movements(db, e.a, "RECONCILIATION_INCREASE", "RECONCILIATION_DECREASE")) == 2


def test_one_adjustment_per_count_line_in_the_database(
    client: TestClient, db: Session, e: Env
) -> None:
    c = open_count(client, e, e.locs.bin1)
    c = enter(client, e, c, {"Z1-R1-B1": (29, "600")})
    post(client, e.people["staff"], f"/stock-counts/{c['id']}/submit")
    post(client, e.people["manager"], f"/stock-counts/{c['id']}/approve", {"apply": False})
    first = db.scalar(
        select(StockAdjustment).where(
            StockAdjustment.stock_count_line_id == uuid.UUID(c["lines"][0]["id"])
        )
    )
    assert first is not None and first.status == "APPROVED"
    nested = db.begin_nested()
    dup = StockAdjustment(
        adjustment_number=f"ADJ-T-{uuid.uuid4().hex[:6]}", batch_id=first.batch_id, warehouse_id=first.warehouse_id,
        location_id=first.location_id, adjustment_type="PHYSICAL_COUNT", crates_delta=-1, kg_delta=D(0),
        reason="dup", status="APPROVED", stock_count_line_id=first.stock_count_line_id,
        requested_by=first.requested_by, approved_by=first.approved_by,
    )  # fmt: skip
    db.add(dup)
    with pytest.raises(IntegrityError):
        db.flush()
    nested.rollback()


def test_stock_changed_since_count_blocks_reconciliation(
    client: TestClient, db: Session, e: Env
) -> None:
    c = open_count(client, e, e.locs.bin1)
    c = enter(client, e, c, {"Z1-R1-B1": (28, "560")})
    post(client, e.people["staff"], f"/stock-counts/{c['id']}/submit")
    # Meanwhile 1 crate is wasted and applied.
    w = post(client, e.people["staff"], "/wastage", {
        "batch_id": e.a, "location_id": str(e.locs.bin1.id), "crates": 1, "kg": "20",
        "reason": "PHYSICAL_DAMAGE", "description": "Dropped crate", "submit": True,
    }).json()  # fmt: skip
    post(client, e.people["manager"], f"/wastage/{w['id']}/approve")
    assert post(client, e.people["manager"], f"/wastage/{w['id']}/apply").status_code == 200

    r = post(client, e.people["manager"], f"/stock-counts/{c['id']}/approve", {})
    assert r.status_code == 409 and "changed since it was counted" in r.json()["detail"]
    # All or nothing: count still SUBMITTED, no adjustment created, stock unchanged.
    assert get(client, e.people["manager"], f"/stock-counts/{c['id']}")["status"] == "SUBMITTED"
    assert get(client, e.people["manager"], "/adjustments", from_count=True)["total"] == 0
    assert bal(db, e.a, e.locs.bin1) == (29, D("580.000"))

    # Return, refresh the snapshot, recount, resubmit, approve.
    assert (
        post(
            client,
            e.people["manager"],
            f"/stock-counts/{c['id']}/return",
            {"reason": "Stock moved"},
        ).json()["status"]
        == "OPEN"
    )
    c = post(client, e.people["staff"], f"/stock-counts/{c['id']}/refresh").json()
    assert (c["lines"][0]["system_crates"], c["lines"][0]["system_kg"]) == (29, "580.000")
    enter(client, e, c, {"Z1-R1-B1": (28, "560")})
    post(client, e.people["staff"], f"/stock-counts/{c['id']}/submit")
    assert (
        post(client, e.people["manager"], f"/stock-counts/{c['id']}/approve", {}).status_code == 200
    )
    assert bal(db, e.a, e.locs.bin1) == (28, D("560.000"))


def test_approve_without_apply_leaves_adjustments_to_apply(client: TestClient, e: Env) -> None:
    c = open_count(client, e, e.locs.bin2)
    c = enter(client, e, c, {"Z1-R1-B2": (19, "380")})
    post(client, e.people["staff"], f"/stock-counts/{c['id']}/submit")
    c = post(
        client, e.people["manager"], f"/stock-counts/{c['id']}/approve", {"apply": False}
    ).json()
    adj_id = c["lines"][0]["adjustment_id"]
    assert c["lines"][0]["adjustment_status"] == "APPROVED"
    r = post(client, e.people["manager"], f"/adjustments/{adj_id}/apply")
    assert (
        r.status_code == 200
        and r.json()["movements"][0]["movement_type"] == "RECONCILIATION_DECREASE"
    )


def test_count_cancel(client: TestClient, e: Env) -> None:
    c = open_count(client, e, e.locs.bin2)
    r = post(
        client, e.people["staff"], f"/stock-counts/{c['id']}/cancel", {"reason": "Wrong scope"}
    )
    assert r.json()["status"] == "CANCELLED"
    assert post(client, e.people["staff"], f"/stock-counts/{c['id']}/submit").status_code == 409


# ------------------------------------------------------------------ dashboard & views


def test_dashboard_buckets_do_not_double_count(client: TestClient, e: Env) -> None:
    d = get(client, e.people["manager1"], "/inventory/dashboard")
    t = d["totals"]
    assert t["saleable"] == {"crates": 50, "kg": "1000.000"}
    assert t["quarantine"] == {"crates": 10, "kg": "200.000"}
    assert t["in_transit"] == {"crates": 0, "kg": "0"}
    assert t["pending_putaway"] == {"crates": 0, "kg": "0"}
    assert t["pending_inspection"] == {
        "crates": 40,
        "kg": "800.000",
    }  # 100 received - 60 classified
    assert (t["batches_in_stock"], t["locations_in_use"]) == (2, 3)
    grades = {
        r["sub_label"]: (r["label"], r["saleable_crates"], r["quarantine_crates"])
        for r in d["by_grade"]
    }
    assert grades == {"A": ("Grade A", 50, 0), "REJECTED": ("Rejected", 0, 10)}
    zones = {
        (r["label"], r["sub_label"]): r["saleable_crates"] + r["quarantine_crates"]
        for r in d["by_zone"]
    }
    assert zones == {("Z1", e.world.warehouse.code): 50, ("QA1", e.world.warehouse.code): 10}
    assert sum(r["saleable_crates"] for r in d["by_warehouse"]) == t["saleable"]["crates"]
    assert sum(r["saleable_crates"] for r in d["by_product"]) == t["saleable"]["crates"]
    recent = d["recent_movements"]
    assert len(recent) == 3 and {m["movement_type"] for m in recent} == {
        "PUTAWAY",
        "QUARANTINE_PLACEMENT",
    }


def test_dashboard_is_warehouse_scoped(client: TestClient, e: Env) -> None:
    d = get(client, e.people["staff2"], "/inventory/dashboard")
    assert d["totals"]["saleable"] == {"crates": 0, "kg": "0"} and d["recent_movements"] == []
    r = client.get(
        "/api/v1/inventory/dashboard",
        params={"warehouse_id": str(e.world.warehouse.id)},
        headers=e.people["staff2"],
    )
    assert r.status_code == 403


def test_balance_filters(client: TestClient, e: Env, db: Session) -> None:
    h = e.people["manager1"]
    assert (
        get(client, h, "/inventory/balances", location_id=str(e.locs.zone.id))["total"] == 2
    )  # zone → bins below
    assert get(client, h, "/inventory/balances", location_id=str(e.locs.bin1.id))["total"] == 1
    assert (
        get(client, h, "/inventory/balances", quarantine=True)["items"][0]["location"]["full_code"]
        == "QA1"
    )
    grade_a = get(client, h, f"/batches/{e.a}")["grade"]["id"]
    assert get(client, h, "/inventory/balances", grade_id=grade_a)["total"] == 2
    rows = get(client, h, "/inventory/balances", sort="-crates")["items"]
    assert [r["crates"] for r in rows] == [30, 20, 10]


def test_movement_filters(client: TestClient, e: Env) -> None:
    h = e.people["manager1"]
    all_rows = get(client, h, "/inventory/movements")["items"]
    assert len(all_rows) == 3
    assert all(r["reference_number"] and r["reference_number"].startswith("PA-") for r in all_rows)
    q = get(client, h, "/inventory/movements", movement_type=["QUARANTINE_PLACEMENT"])
    assert q["total"] == 1
    assert get(client, h, "/inventory/movements", location_id=str(e.locs.rack.id))["total"] == 2
    today = business_today()
    assert (
        get(client, h, "/inventory/movements", date_from=str(today), date_to=str(today))["total"]
        == 3
    )
    assert (
        get(client, h, "/inventory/movements", date_to=str(today - timedelta(days=1)))["total"] == 0
    )
    bad = client.get(
        "/api/v1/inventory/movements",
        params={"date_from": str(today), "date_to": str(today - timedelta(days=2))},
        headers=h,
    )
    assert bad.status_code == 422
    assert (
        client.get(
            "/api/v1/inventory/movements", params={"movement_type": "EDIT"}, headers=h
        ).status_code
        == 422
    )


def test_location_stock_rolls_up(client: TestClient, e: Env) -> None:
    rows = get(
        client, e.people["manager1"], "/inventory/locations", warehouse_id=str(e.world.warehouse.id)
    )
    by = {r["location"]["full_code"]: (r["crates"], r["kg"], r["batches"]) for r in rows}
    assert by["Z1"] == by["Z1-R1"] == (50, "1000.000", 1)
    assert by["Z1-R1-B1"] == (30, "600.000", 1)
    assert by["QA1"] == (10, "200.000", 1)
    assert "Z2" not in by  # empty locations hidden by default
    with_empty = get(client, e.people["manager1"], "/inventory/locations",
                     warehouse_id=str(e.world.warehouse.id), include_empty=True)  # fmt: skip
    assert {r["location"]["full_code"] for r in with_empty} >= {"Z2", "Z2-R1", "Z2-R1-B1"}
    r = client.get(
        "/api/v1/inventory/locations",
        params={"warehouse_id": str(e.world.warehouse.id)},
        headers=e.people["staff2"],
    )
    assert r.status_code == 403


def test_sales_can_view_but_not_act(client: TestClient, e: Env, make_user: Any) -> None:
    h = e.people["sales"]
    assert get(client, h, "/inventory/dashboard")["totals"]["saleable"]["crates"] == 50
    for path in ("/transfers", "/adjustments", "/wastage", "/stock-counts"):
        assert get(client, h, path)["total"] == 0
    nobody = login(client, make_user("SALES_STAFF"))
    assert get(client, nobody, "/inventory/dashboard")["totals"]["saleable"]["crates"] == 0
