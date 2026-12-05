"""Picking (scan-verified), exceptions, dispatch through InventoryService, forward traceability."""

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.time import business_today
from app.models.audit import AuditLog
from app.models.inventory import InventoryMovement
from app.services import inventory
from tests.phase5_helpers import (
    Env5,
    allocated_order,
    balance,
    batch_code,
    build,
    get,
    line,
    make_batch,
    picked_and_ready,
    post,
)

D = Decimal
TODAY = business_today()


@pytest.fixture
def e(client: TestClient, db: Session, make_user: Any, make_warehouse: Any) -> Env5:
    return build(client, db, make_user, make_warehouse)


def started_task(client: TestClient, e: Env5, order_id: str) -> dict[str, Any]:
    t = post(client, e.people["manager"], f"/sales-orders/{order_id}/picking-tasks").json()
    post(
        client,
        e.people["manager"],
        f"/picking-tasks/{t['id']}/assign",
        {"user_id": str(e.users["staff"].id)},
    )
    return dict(post(client, e.people["staff"], f"/picking-tasks/{t['id']}/start").json())


def ship(
    client: TestClient, e: Env5, order_id: str, lines: list[dict[str, Any]] | None = None
) -> Any:
    body: dict[str, Any] = {"order_id": order_id, "vehicle_no": "LES-1234", "driver_name": "Akram"}
    if lines is not None:
        body["lines"] = lines
    d = post(client, e.people["staff"], "/dispatches", body)
    assert d.status_code == 201, d.text
    assert post(client, e.people["staff"], f"/dispatches/{d.json()['id']}/ready").status_code == 200
    return post(client, e.people["manager"], f"/dispatches/{d.json()['id']}/confirm")


# ------------------------------------------------------------------ picking


def test_tasks_are_generated_from_reservations_in_location_order(
    client: TestClient, db: Session, e: Env5
) -> None:
    make_batch(
        client, db, e, bin_=e.locs.bin2, crates=5, kg="100", best_before=TODAY + timedelta(days=2)
    )
    make_batch(
        client, db, e, bin_=e.locs.bin1, crates=5, kg="100", best_before=TODAY + timedelta(days=4)
    )
    o, _ = allocated_order(client, e, [line(e, 8, "160")])
    assert (
        post(client, e.people["staff"], f"/sales-orders/{o['id']}/picking-tasks").status_code == 403
    )
    r = post(client, e.people["manager"], f"/sales-orders/{o['id']}/picking-tasks")
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["picking_number"].startswith("PK-") and t["status"] == "PENDING"
    assert [pl["location"]["full_code"] for pl in t["lines"]] == ["Z1-R1-B1", "Z1-R1-B2"]
    assert sorted((pl["to_pick_crates"], pl["to_pick_kg"]) for pl in t["lines"]) == [
        (3, "60.000"),
        (5, "100.000"),
    ]
    assert get(client, e.people["manager"], f"/sales-orders/{o['id']}")["status"] == "PICKING"
    again = post(client, e.people["manager"], f"/sales-orders/{o['id']}/picking-tasks")
    assert again.status_code == 409  # every reservation is already on a task


def test_scan_must_match_and_picking_is_capped(client: TestClient, db: Session, e: Env5) -> None:
    b = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    other = make_batch(client, db, e, bin_=e.locs.bin2, crates=10, kg="200", grade="B")
    o, _ = allocated_order(client, e, [line(e, 4, "80")])
    t = started_task(client, e, o["id"])
    pl = t["lines"][0]
    base = f"/picking-tasks/{t['id']}/lines/{pl['id']}"
    assert post(client, e.people["sales"], f"{base}/scan", {"code": "x"}).status_code == 403
    pick = post(client, e.people["staff"], f"{base}/pick", {"picked_crates": 4, "picked_kg": "80"})
    assert pick.status_code == 409 and "Scan" in pick.json()["detail"]
    wrong = post(client, e.people["staff"], f"{base}/scan", {"code": batch_code(db, other)})
    assert (
        wrong.status_code == 200
        and wrong.json()["matched"] is False
        and "Wrong batch" in wrong.json()["message"]
    )
    assert (
        post(
            client, e.people["staff"], f"{base}/pick", {"picked_crates": 4, "picked_kg": "80"}
        ).status_code
        == 409
    )
    ok = post(
        client, e.people["staff"], f"{base}/scan", {"code": f"  {batch_code(db, b).lower()}\r"}
    )
    assert ok.json()["matched"] is True  # scanner noise and case are normalized
    over = post(client, e.people["staff"], f"{base}/pick", {"picked_crates": 5, "picked_kg": "80"})
    assert over.status_code == 422 and "reserved" in over.json()["detail"]
    assert (
        post(
            client, e.people["staff"], f"{base}/pick", {"picked_crates": 4, "picked_kg": "80.001"}
        ).status_code
        == 422
    )
    part = post(
        client, e.people["staff"], f"{base}/pick", {"picked_crates": 3, "picked_kg": "61.5"}
    )
    assert part.json()["lines"][0]["status"] == "PARTIALLY_PICKED"
    assert post(client, e.people["staff"], f"/picking-tasks/{t['id']}/complete").status_code == 422
    assert balance(db, b, e.locs.bin1) == (
        10,
        D("200.000"),
        4,
        D("80.000"),
    )  # picking moves no stock
    scans = [
        a.after
        for a in db.scalars(
            select(AuditLog)
            .where(AuditLog.entity_id == t["id"], AuditLog.action == "SCAN")
            .order_by(AuditLog.id)
        )
    ]
    assert [s["matched"] for s in scans if s] == [False, True]  # the wrong scan is on record


def test_only_the_assignee_or_a_supervisor_picks(
    client: TestClient, db: Session, e: Env5, make_user: Any
) -> None:
    from tests.conftest import login  # noqa: PLC0415

    make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    o, _ = allocated_order(client, e, [line(e, 1, "10")])
    t = post(client, e.people["manager"], f"/sales-orders/{o['id']}/picking-tasks").json()
    pickers = get(client, e.people["manager"], f"/picking-tasks/{t['id']}/pickers")
    assert str(e.users["staff"].id) in {p["id"] for p in pickers} and str(
        e.users["staff2"].id
    ) not in {p["id"] for p in pickers}
    bad = post(
        client,
        e.people["manager"],
        f"/picking-tasks/{t['id']}/assign",
        {"user_id": str(e.users["sales"].id)},
    )
    assert bad.status_code == 422
    post(
        client,
        e.people["manager"],
        f"/picking-tasks/{t['id']}/assign",
        {"user_id": str(e.users["staff"].id)},
    )
    other = login(client, make_user("WAREHOUSE_STAFF", warehouses=[e.world.warehouse]))
    assert post(client, other, f"/picking-tasks/{t['id']}/start").status_code == 403
    assert post(client, e.people["staff"], f"/picking-tasks/{t['id']}/start").status_code == 200


def test_shortage_exception_and_supervisor_release(
    client: TestClient, db: Session, e: Env5
) -> None:
    b = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    o, _ = allocated_order(client, e, [line(e, 6, "120")])
    t = started_task(client, e, o["id"])
    pl = t["lines"][0]
    base = f"/picking-tasks/{t['id']}/lines/{pl['id']}"
    post(client, e.people["staff"], f"{base}/scan", {"code": batch_code(db, b)})
    post(client, e.people["staff"], f"{base}/pick", {"picked_crates": 4, "picked_kg": "80"})
    r = post(client, e.people["staff"], f"{base}/exceptions",
             {"exception_type": "SHORTAGE", "crates": 2, "kg": "40", "notes": "Only 4 crates in bin"})  # fmt: skip
    assert (
        r.status_code == 200
        and r.json()["status"] == "EXCEPTION"
        and r.json()["open_exceptions"] == 1
    )
    assert post(client, e.people["staff"], f"/picking-tasks/{t['id']}/complete").status_code == 409
    exc = r.json()["exceptions"][0]
    assert post(client, e.people["staff"], f"/picking-exceptions/{exc['id']}/resolve",
                {"resolution": "RELEASE_SHORTFALL", "notes": "ok"}).status_code == 403  # fmt: skip
    res = post(client, e.people["manager"], f"/picking-exceptions/{exc['id']}/resolve",
               {"resolution": "RELEASE_SHORTFALL", "notes": "Confirmed short in bin"})  # fmt: skip
    assert res.status_code == 200 and res.json()["status"] == "RESOLVED"
    assert balance(db, b, e.locs.bin1) == (
        10,
        D("200.000"),
        4,
        D("80.000"),
    )  # 2 crates / 40 kg released
    done = post(client, e.people["staff"], f"/picking-tasks/{t['id']}/complete")
    assert done.json()["status"] == "PARTIALLY_PICKED"
    d = get(client, e.people["manager"], f"/sales-orders/{o['id']}")
    assert (
        d["lines"][0]["shortage"] == {"crates": 2, "kg": "40.000"}
        and d["lines"][0]["picked"]["crates"] == 4
    )
    assert {
        x["status"]
        for x in get(client, e.people["manager"], "/picking-exceptions", status="RESOLVED")["items"]
    } == {"RESOLVED"}


def test_damaged_exception_repick(client: TestClient, db: Session, e: Env5) -> None:
    b = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    o, _ = allocated_order(client, e, [line(e, 2, "40")])
    t = started_task(client, e, o["id"])
    pl = t["lines"][0]
    base = f"/picking-tasks/{t['id']}/lines/{pl['id']}"
    post(client, e.people["staff"], f"{base}/scan", {"code": batch_code(db, b)})
    r = post(
        client,
        e.people["staff"],
        f"{base}/exceptions",
        {"exception_type": "DAMAGED", "crates": 1, "notes": "Crushed crate"},
    )
    exc = r.json()["exceptions"][0]
    post(
        client,
        e.people["manager"],
        f"/picking-exceptions/{exc['id']}/resolve",
        {"resolution": "REPICK", "notes": "Take another crate"},
    )
    assert (
        post(
            client, e.people["staff"], f"{base}/pick", {"picked_crates": 2, "picked_kg": "40"}
        ).status_code
        == 409
    )  # rescan needed
    post(client, e.people["staff"], f"{base}/scan", {"code": batch_code(db, b)})
    assert (
        post(
            client, e.people["staff"], f"{base}/pick", {"picked_crates": 2, "picked_kg": "40"}
        ).status_code
        == 200
    )
    assert (
        post(client, e.people["staff"], f"/picking-tasks/{t['id']}/complete").json()["status"]
        == "PICKED"
    )


# ------------------------------------------------------------------ dispatch


def test_dispatch_only_picked_quantities_and_deducts_both_units(
    client: TestClient, db: Session, e: Env5
) -> None:
    b = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    o, _ = allocated_order(client, e, [line(e, 6, "120")])
    nothing = post(client, e.people["staff"], "/dispatches", {"order_id": o["id"]})
    assert nothing.status_code == 409  # nothing picked yet
    t = picked_and_ready(client, e, o["id"], {batch_code(db, b): (6, "118.750")})
    pl = t["lines"][0]
    over = post(
        client,
        e.people["staff"],
        "/dispatches",
        {"order_id": o["id"], "lines": [{"picking_line_id": pl["id"], "crates": 7, "kg": "1"}]},
    )
    assert over.status_code == 422
    r = ship(client, e, o["id"], [{"picking_line_id": pl["id"], "crates": 4, "kg": "80"}])
    assert r.status_code == 200, r.text
    d = r.json()
    assert (
        d["status"] == "DISPATCHED"
        and d["dispatch_number"].startswith("DS-")
        and d["dispatched_by"]
    )
    # 4 crates / 80 kg left the bin. The 1.250 kg never picked was released by the supervisor,
    # so the picked rest (2 crates / 38.750 kg) is still reserved for this order.
    assert balance(db, b, e.locs.bin1) == (6, D("120.000"), 2, D("38.750"))
    (mv,) = db.scalars(
        select(InventoryMovement).where(InventoryMovement.movement_type == "DISPATCH")
    )
    assert (mv.crates_delta, mv.kg_delta, str(mv.sales_order_id), mv.reference_id) == (
        -4,
        D("-80.000"),
        o["id"],
        uuid.UUID(d["id"]),
    )
    assert d["movements"][0]["reference_number"] == d["dispatch_number"]
    assert (
        get(client, e.people["manager"], f"/sales-orders/{o['id']}")["status"]
        == "PARTIALLY_DISPATCHED"
    )
    rest = ship(client, e, o["id"])  # default: everything picked and not yet dispatched
    assert rest.status_code == 200 and (rest.json()["total_crates"], rest.json()["total_kg"]) == (
        2,
        "38.750",
    )
    order = get(client, e.people["manager"], f"/sales-orders/{o['id']}")
    assert order["status"] == "PARTIALLY_DISPATCHED"  # 118.750 of 120 kg ordered
    assert order["lines"][0]["dispatched"] == {"crates": 6, "kg": "118.750"}
    assert balance(db, b, e.locs.bin1) == (4, D("81.250"), 0, D("0.000"))
    sc = post(
        client,
        e.people["manager"],
        f"/sales-orders/{o['id']}/short-close",
        {"reason": "Customer accepts 118.75 kg"},
    )
    assert sc.json()["status"] == "DISPATCHED" and balance(db, b, e.locs.bin1) == (
        4,
        D("81.250"),
        0,
        D("0.000"),
    )


def test_full_dispatch_completes_the_order_and_cannot_repeat(
    client: TestClient, db: Session, e: Env5
) -> None:
    make_batch(
        client, db, e, bin_=e.locs.bin1, crates=3, kg="60", best_before=TODAY + timedelta(days=1)
    )
    make_batch(
        client, db, e, bin_=e.locs.bin2, crates=10, kg="200", best_before=TODAY + timedelta(days=8)
    )
    o, _ = allocated_order(client, e, [line(e, 5, "100")])
    picked_and_ready(client, e, o["id"])
    d = post(client, e.people["staff"], "/dispatches", {"order_id": o["id"]}).json()
    assert len(d["lines"]) == 2  # two batches, batch-level traceability kept
    post(client, e.people["staff"], f"/dispatches/{d['id']}/ready")
    assert (
        post(client, e.people["staff"], f"/dispatches/{d['id']}/confirm").status_code == 403
    )  # staff cannot confirm
    key = str(uuid.uuid4())
    r1 = post(client, e.people["manager"], f"/dispatches/{d['id']}/confirm", key=key)
    r2 = post(client, e.people["manager"], f"/dispatches/{d['id']}/confirm", key=key)
    assert (r1.status_code, r2.headers.get("Idempotent-Replay")) == (200, "true")
    assert post(client, e.people["manager"], f"/dispatches/{d['id']}/confirm").status_code == 409
    assert (
        db.query(InventoryMovement).filter(InventoryMovement.movement_type == "DISPATCH").count()
        == 2
    )
    assert get(client, e.people["manager"], f"/sales-orders/{o['id']}")["status"] == "DISPATCHED"
    assert (
        post(
            client, e.people["manager"], f"/dispatches/{d['id']}/cancel", {"reason": "late"}
        ).status_code
        == 409
    )
    assert post(client, e.people["staff"], "/dispatches", {"order_id": o["id"]}).status_code == 409
    resv = get(client, e.people["manager"], "/reservations", order_id=o["id"])["items"]
    assert {r["status"] for r in resv} == {"CONSUMED"}


def test_crates_only_line_dispatches_measured_weight(
    client: TestClient, db: Session, e: Env5
) -> None:
    b = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    o, _ = allocated_order(client, e, [line(e, 3, None)])
    t = picked_and_ready(client, e, o["id"], {batch_code(db, b): (3, "61.200")})
    assert t["lines"][0]["to_pick_kg"] is None and t["lines"][0]["picked_kg"] == "61.200"
    assert ship(client, e, o["id"]).status_code == 200
    assert balance(db, b, e.locs.bin1) == (
        7,
        D("138.800"),
        0,
        D("0.000"),
    )  # kg deducted as measured
    assert get(client, e.people["manager"], f"/sales-orders/{o['id']}")["status"] == "DISPATCHED"


def test_failed_dispatch_leaves_no_partial_deduction(
    client: TestClient, db: Session, e: Env5, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = make_batch(
        client, db, e, bin_=e.locs.bin1, crates=3, kg="60", best_before=TODAY + timedelta(days=1)
    )
    b = make_batch(
        client, db, e, bin_=e.locs.bin2, crates=10, kg="200", best_before=TODAY + timedelta(days=8)
    )
    o, _ = allocated_order(client, e, [line(e, 5, "100")])
    picked_and_ready(client, e, o["id"])
    d = post(client, e.people["staff"], "/dispatches", {"order_id": o["id"]}).json()
    post(client, e.people["staff"], f"/dispatches/{d['id']}/ready")
    real = inventory.dispatch
    calls = {"n": 0}

    def flaky(*args: Any, **kw: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("simulated failure on the second line")
        return real(*args, **kw)

    monkeypatch.setattr(inventory, "dispatch", flaky)
    assert post(client, e.people["manager"], f"/dispatches/{d['id']}/confirm").status_code == 500
    monkeypatch.undo()
    db.expire_all()
    assert (
        db.query(InventoryMovement).filter(InventoryMovement.movement_type == "DISPATCH").count()
        == 0
    )
    assert balance(db, a, e.locs.bin1) == (3, D("60.000"), 3, D("60.000"))
    assert balance(db, b, e.locs.bin2) == (10, D("200.000"), 2, D("40.000"))
    assert get(client, e.people["manager"], f"/dispatches/{d['id']}")["status"] == "READY"
    assert post(client, e.people["manager"], f"/dispatches/{d['id']}/confirm").status_code == 200


def test_cancel_order_after_picking_releases_everything(
    client: TestClient, db: Session, e: Env5
) -> None:
    b = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    o, _ = allocated_order(client, e, [line(e, 4, "80")])
    picked_and_ready(client, e, o["id"])
    d = post(client, e.people["staff"], "/dispatches", {"order_id": o["id"]}).json()
    r = post(
        client,
        e.people["manager"],
        f"/sales-orders/{o['id']}/cancel",
        {"reason": "Truck unavailable"},
    )
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
    assert get(client, e.people["manager"], f"/dispatches/{d['id']}")["status"] == "CANCELLED"
    assert balance(db, b, e.locs.bin1) == (10, D("200.000"), 0, D("0.000"))
    assert (
        db.query(InventoryMovement).filter(InventoryMovement.movement_type == "DISPATCH").count()
        == 0
    )


def test_dispatch_audit(client: TestClient, db: Session, e: Env5) -> None:
    make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    o, _ = allocated_order(client, e, [line(e, 2, "40")])
    picked_and_ready(client, e, o["id"])
    d = ship(client, e, o["id"]).json()
    acts = {a.action for a in db.scalars(select(AuditLog).where(AuditLog.entity_id == d["id"]))}
    assert {"CREATE", "SUBMIT", "DISPATCH"} <= acts
    order_acts = {
        a.action for a in db.scalars(select(AuditLog).where(AuditLog.entity_id == o["id"]))
    }
    assert {"CREATE", "SUBMIT", "APPROVE", "ALLOCATE"} <= order_acts


# ------------------------------------------------------------------ traceability


def test_forward_traceability(client: TestClient, db: Session, e: Env5) -> None:
    b = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    o, _ = allocated_order(client, e, [line(e, 6, "120")])
    t = picked_and_ready(client, e, o["id"])
    pl = t["lines"][0]["id"]
    ship(client, e, o["id"], [{"picking_line_id": pl, "crates": 2, "kg": "40"}])
    draft = post(
        client, e.people["staff"], "/dispatches", {"order_id": o["id"]}
    ).json()  # not confirmed
    rows = get(client, e.people["sales"], "/traceability", batch_id=b)
    assert rows["total"] == 1  # the unconfirmed draft is not a delivery
    post(client, e.people["staff"], f"/dispatches/{draft['id']}/ready")
    post(client, e.people["manager"], f"/dispatches/{draft['id']}/confirm")
    rows = get(client, e.people["sales"], "/traceability", batch_id=b)["items"]
    assert len(rows) == 2 and sum(r["crates"] for r in rows) == 6
    r0 = rows[0]
    assert r0["customer"]["id"] == str(e.customer.id) and r0["order_number"] == o["order_number"]
    assert r0["supplier"]["id"] == str(e.world.supplier.id) and r0["grn_number"].startswith(
        "GRN-T-"
    )
    by_customer = get(client, e.people["sales"], "/traceability", q=e.customer.name[:6])
    assert by_customer["total"] == 2
    tr = get(client, e.people["inspector"], f"/traceability/batches/{b}")
    assert (
        tr["source"]["supplier"]["id"] == str(e.world.supplier.id)
        and tr["source"]["initial_crates"] == 10
    )
    assert (tr["dispatched_crates"], tr["dispatched_kg"]) == (6, "120.000")
    assert {m["movement_type"] for m in tr["movements"]} == {"PUTAWAY", "DISPATCH"}
    assert sum(x["crates"] for x in tr["on_hand"]) == 4
    assert client.get("/api/v1/traceability", headers=e.people["super"]).status_code == 200
    nothing = make_batch(client, db, e, bin_=e.locs.bin2, crates=1, kg="5")
    assert get(client, e.people["sales"], f"/traceability/batches/{nothing}")["dispatches"] == []


def test_accept_as_is_keeps_unpicked_reservation_until_short_close(
    client: TestClient, db: Session, e: Env5
) -> None:
    b = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    o, _ = allocated_order(client, e, [line(e, 5, "100")])
    picked_and_ready(
        client, e, o["id"], {batch_code(db, b): (5, "98.400")}, short_resolution="ACCEPT_AS_IS"
    )
    assert balance(db, b, e.locs.bin1)[2:] == (5, D("100.000"))  # nothing released by ACCEPT_AS_IS
    assert ship(client, e, o["id"]).status_code == 200
    assert balance(db, b, e.locs.bin1) == (5, D("101.600"), 0, D("1.600"))
    post(
        client,
        e.people["manager"],
        f"/sales-orders/{o['id']}/short-close",
        {"reason": "Weight variance accepted"},
    )
    assert balance(db, b, e.locs.bin1)[2:] == (0, D("0.000"))
