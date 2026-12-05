"""Phase 7: offline devices, synchronization, conflicts and inventory integrity.

Every accepted offline operation must go through the existing services (same validation,
same ledger postings, same audit) exactly once; rejected / conflicting ones must change
nothing.
"""

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.time import business_today, utcnow
from app.models.audit import AuditLog
from app.models.identity import Role
from app.models.inventory import InventoryMovement
from app.models.procurement import GoodsReceipt
from app.models.quality import Batch
from app.models.sales import Dispatch
from app.models.sync import Device, SyncOperation
from tests.conftest import write_headers
from tests.phase3_helpers import result, verified_grn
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
from tests.procurement_helpers import API, approved_po, grn_line, po_body

D = Decimal


@pytest.fixture
def e(client: TestClient, db: Session, make_user: Any, make_warehouse: Any) -> Env5:
    return build(client, db, make_user, make_warehouse)


def register(client: TestClient, h: dict[str, str], name: str = "Dock tablet") -> dict[str, Any]:
    r = post(client, h, "/sync/devices", {"name": name})
    assert r.status_code == 201, r.text
    return dict(r.json())


def op(op_type: str, payload: dict[str, Any], deps: list[str] | None = None,
       id_: str | None = None) -> dict[str, Any]:  # fmt: skip
    return {
        "id": id_ or str(uuid.uuid4()),
        "op_type": op_type,
        "payload": payload,
        "depends_on": deps or [],
        "client_created_at": (utcnow() - timedelta(minutes=5)).isoformat(),
    }


def push(
    client: TestClient, h: dict[str, str], device: dict[str, Any], *ops: dict[str, Any],
    expect: int = 200,
) -> list[dict[str, Any]]:  # fmt: skip
    r = client.post(
        f"{API}/sync/push", json={"device_id": device["id"], "operations": list(ops)}, headers=h
    )
    assert r.status_code == expect, r.text
    return list(r.json()["results"]) if expect == 200 else []


def movements(db: Session, batch_id: Any = None) -> int:
    stmt = select(func.count()).select_from(InventoryMovement)
    if batch_id is not None:
        stmt = stmt.where(InventoryMovement.batch_id == uuid.UUID(str(batch_id)))
    return int(db.scalar(stmt) or 0)


def day() -> str:
    return business_today().strftime("%y%m%d")


def inspection_op(e: Env5, client: TestClient, device: dict[str, Any], seq: int = 1,
                  codes: list[str] | None = None) -> tuple[dict[str, Any], str]:  # fmt: skip
    grn = verified_grn(client, e.people, e.world, crates=50, kg="1000.000")
    code = f"{e.world.warehouse.code}-{device['code']}-{day()}-{seq:04d}"
    body = {
        "inspection": {
            "grn_item_id": grn["lines"][0]["id"],
            "results": [result(e.grades["A"], 50, "1000.000")],
            "is_final": True,
        },
        "batch_codes": codes or [code],
    }
    return op("inspection.record", body), code


# =========================================================================== devices


def test_device_registration_issues_unique_codes_and_admin_controls(
    client: TestClient, db: Session, e: Env5
) -> None:
    a = register(client, e.people["staff"])
    b = register(client, e.people["inspector"])
    assert a["code"] != b["code"] and a["code"].startswith("D") and b["code"].startswith("D")
    assert post(client, e.people["sales"], "/sync/devices", {"name": "x1"}).status_code == 403
    assert client.get(f"{API}/devices", headers=e.people["manager"]).status_code == 403
    assert len(get(client, e.people["admin"], "/devices")["items"]) >= 2
    r = client.put(f"{API}/devices/{a['id']}", json={"is_active": False, "version": 1},
                   headers=write_headers(e.people["manager"]))  # fmt: skip
    assert r.status_code == 403  # devices.manage is admin-only
    r = client.put(f"{API}/devices/{a['id']}", json={"is_active": False, "version": 1},
                   headers=write_headers(e.people["admin"]))  # fmt: skip
    assert r.status_code == 200 and r.json()["is_active"] is False
    # a deactivated device cannot synchronize
    o, _ = inspection_op(e, client, a)
    push(client, e.people["inspector"], a, o, expect=403)
    assert db.get(SyncOperation, uuid.UUID(o["id"])) is None
    assert db.scalar(select(AuditLog).where(AuditLog.entity_id == a["id"],
                                            AuditLog.action == "DEACTIVATE"))  # fmt: skip


def test_offline_use_is_required(client: TestClient, e: Env5) -> None:
    dev = register(client, e.people["staff"])
    r = client.post(f"{API}/sync/push", json={"device_id": dev["id"], "operations": [
        op("picking.scan", {"task_id": str(uuid.uuid4()), "line_id": str(uuid.uuid4()),
                            "code": "X"})]}, headers=e.people["sales"])  # fmt: skip
    assert r.status_code == 403
    assert client.get(f"{API}/sync/pull", headers=e.people["sales"]).status_code == 403


# =========================================================================== receiving


def test_offline_receiving_becomes_a_draft_or_submitted_grn_never_verified(
    client: TestClient, db: Session, e: Env5
) -> None:
    dev = register(client, e.people["staff"])
    po = approved_po(client, e.people["manager"], e.people["admin"], po_body(e.world))
    payload = {"grn": {"po_id": po["id"], "vehicle_no": "LES-1234",
                       "lines": [grn_line(po, 0, crates=40, method="GROSS_TARE",
                                          gross="900.000", tare="74.000")]},
               "submit": True}  # fmt: skip
    o = op("grn.record", payload)
    before = movements(db)
    [r] = push(client, e.people["staff"], dev, o)
    assert r["status"] == "ACCEPTED" and r["entity_type"] == "goods_receipt", r
    assert r["result"]["status"] == "SUBMITTED"  # waits for a verifier online
    assert r["result"]["lines"][0]["net_kg"] == "826.000"  # gross − tare, server computed
    assert movements(db) == before  # receiving alone never creates stock
    # duplicate submission: stored outcome returned, nothing executed again
    [again] = push(client, e.people["staff"], dev, o)
    assert again["replayed"] is True and again["entity_id"] == r["entity_id"]
    n = db.scalar(
        select(func.count())
        .select_from(GoodsReceipt)
        .where(GoodsReceipt.po_id == uuid.UUID(po["id"]))
    )
    assert n == 1
    # the change is audited with the sync transaction as request id
    assert db.scalar(select(AuditLog).where(AuditLog.entity_id == r["entity_id"],
                                            AuditLog.request_id == f"sync:{o['id']}"))  # fmt: skip


# =========================================================================== inspection & putaway


def test_offline_inspection_creates_device_coded_batches_that_are_not_saleable(
    client: TestClient, db: Session, e: Env5
) -> None:
    dev = register(client, e.people["inspector"])
    o, code = inspection_op(e, client, dev, seq=7)
    [r] = push(client, e.people["inspector"], dev, o)
    assert r["status"] == "ACCEPTED", r
    b = db.scalar(select(Batch).where(Batch.batch_code == code))
    assert b is not None and b.created_offline and str(b.origin_device_id) == dev["id"]
    assert b.status == "PENDING_PUTAWAY" and b.unassigned_crates == 50
    assert movements(db, b.id) == 0  # no stock until putaway
    db.expire_all()
    assert db.get(Device, uuid.UUID(dev["id"])).last_batch_seq == 7  # type: ignore[union-attr]
    summary = get(client, e.people["manager"], "/inventory/summary",
                  warehouse_id=str(e.world.warehouse.id))  # fmt: skip
    assert summary and all(row["saleable_crates"] == 0 for row in summary)
    assert sum(row["pending_putaway_crates"] for row in summary) == 50


def test_batch_code_from_another_device_is_rejected_and_a_collision_is_a_conflict(
    client: TestClient, db: Session, e: Env5
) -> None:
    dev = register(client, e.people["inspector"])
    other = register(client, e.people["staff"])
    wrong = f"{e.world.warehouse.code}-{other['code']}-{day()}-0001"
    o, _ = inspection_op(e, client, dev, codes=[wrong])
    [r] = push(client, e.people["inspector"], dev, o)
    assert (r["status"], r["error_code"]) == ("REJECTED", "invalid_batch_code"), r

    first, code = inspection_op(e, client, dev, seq=3)
    assert push(client, e.people["inspector"], dev, first)[0]["status"] == "ACCEPTED"
    dup, _ = inspection_op(e, client, dev, codes=[code])  # misconfigured counter reuses 0003
    [c] = push(client, e.people["inspector"], dev, dup)
    assert (c["status"], c["conflict_type"]) == ("CONFLICT", "BATCH_CODE_COLLISION"), c
    assert code in c["message"]
    assert db.scalar(select(func.count()).select_from(Batch).where(Batch.batch_code == code)) == 1
    row = db.get(SyncOperation, uuid.UUID(dup["id"]))
    assert row is not None and row.review_status == "OPEN"
    assert row.payload["batch_codes"] == [code]  # the original identifier is preserved


def test_dependent_putaway_by_offline_batch_code_and_dependency_handling(
    client: TestClient, db: Session, e: Env5
) -> None:
    dev = register(client, e.people["admin"])
    insp, code = inspection_op(e, client, dev, seq=11)
    put = op(
        "putaway.record",
        {
            "batch_code": code,
            "lines": [{"location_id": str(e.locs.bin1.id), "crates": 50, "kg": "1000.000"}],
        },
        deps=[insp["id"]],
    )
    # child first, parent not yet known to the server -> BLOCKED (not final)
    [blocked] = push(client, e.people["admin"], dev, put)
    assert blocked["status"] == "BLOCKED" and "not been synchronized" in blocked["message"]
    res = push(client, e.people["admin"], dev, insp, put)
    assert [x["status"] for x in res] == ["ACCEPTED", "ACCEPTED"], res
    db.expire_all()
    row = db.get(SyncOperation, uuid.UUID(put["id"]))
    assert row is not None and row.attempts == 2
    b = db.scalar(select(Batch).where(Batch.batch_code == code))
    assert b is not None and balance(db, str(b.id), e.locs.bin1)[:2] == (50, D("1000.000"))
    n = movements(db, b.id)
    assert n == 1
    # re-sending the whole batch changes nothing
    again = push(client, e.people["admin"], dev, insp, put)
    assert all(x["replayed"] for x in again) and movements(db, b.id) == n

    # a dependency that was rejected blocks its children, with the reason
    bad, _ = inspection_op(e, client, dev, codes=["NOPE-0001"])
    child = op(
        "putaway.record",
        {
            "batch_code": "NOPE-0001",
            "lines": [{"location_id": str(e.locs.bin1.id), "crates": 1, "kg": "1"}],
        },
        deps=[bad["id"]],
    )
    r1, r2 = push(client, e.people["admin"], dev, bad, child)
    assert r1["status"] == "REJECTED" and r2["status"] == "BLOCKED" and "REJECTED" in r2["message"]


def test_stale_putaway_and_invalid_location_are_conflicts_that_change_nothing(
    client: TestClient, db: Session, e: Env5
) -> None:
    dev = register(client, e.people["staff"])
    bid = make_batch(client, db, e, bin_=e.locs.bin1, crates=20, kg="400", put_away=(10, "200"))
    # offline the device saw 10 crates unassigned; meanwhile 6 were put away online
    offline = op(
        "putaway.record",
        {
            "batch_id": bid,
            "lines": [{"location_id": str(e.locs.bin2.id), "crates": 10, "kg": "200"}],
        },
    )
    assert (
        post(
            client,
            e.people["manager"],
            "/putaways",
            {
                "batch_id": bid,
                "lines": [{"location_id": str(e.locs.bin1.id), "crates": 6, "kg": "120"}],
            },
        ).status_code
        == 201
    )
    before = movements(db, bid)
    [r] = push(client, e.people["staff"], dev, offline)
    assert (r["status"], r["conflict_type"]) == ("CONFLICT", "INSUFFICIENT_STOCK"), r
    assert movements(db, bid) == before
    assert balance(db, bid, e.locs.bin2)[:2] == (0, D("0"))
    loc = op(
        "putaway.record",
        {
            "batch_id": bid,
            "lines": [{"location_id": str(e.locs.inactive_bin.id), "crates": 1, "kg": "20"}],
        },
    )
    [r] = push(client, e.people["staff"], dev, loc)
    assert (r["status"], r["conflict_type"]) == ("CONFLICT", "LOCATION_INVALID"), r
    assert movements(db, bid) == before


def test_permission_removed_before_sync_is_rejected(
    client: TestClient, db: Session, e: Env5
) -> None:
    dev = register(client, e.people["staff"])
    bid = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200", put_away=(5, "100"))
    o = op(
        "putaway.record",
        {
            "batch_id": bid,
            "lines": [{"location_id": str(e.locs.bin1.id), "crates": 5, "kg": "100"}],
        },
    )
    staff = e.users["staff"]
    staff.role = db.scalar(select(Role).where(Role.code == "QUALITY_INSPECTOR"))  # no putaway
    db.commit()
    [r] = push(client, e.people["staff"], dev, o)
    assert (r["status"], r["error_code"]) == ("REJECTED", "permission_denied"), r
    assert balance(db, bid, e.locs.bin1)[:2] == (5, D("100"))


def test_duplicate_ids_and_invalid_payloads(client: TestClient, db: Session, e: Env5) -> None:
    dev = register(client, e.people["manager"])
    bid = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200", put_away=(5, "100"))
    o = op(
        "putaway.record",
        {"batch_id": bid, "lines": [{"location_id": str(e.locs.bin1.id), "crates": 1, "kg": "20"}]},
    )
    assert push(client, e.people["manager"], dev, o)[0]["status"] == "ACCEPTED"
    # same id, different content
    changed = {**o, "payload": {**o["payload"], "notes": "edited"}}
    [r] = push(client, e.people["manager"], dev, changed)
    assert (r["status"], r["error_code"]) == ("REJECTED", "duplicate_id")
    # same id, another user
    [r] = push(client, e.people["admin"], dev, o)
    assert (r["status"], r["error_code"]) == ("REJECTED", "duplicate_id")
    # an id already used by an online request
    key = str(uuid.uuid4())
    assert (
        post(
            client,
            e.people["manager"],
            "/putaways",
            {
                "batch_id": bid,
                "lines": [{"location_id": str(e.locs.bin1.id), "crates": 1, "kg": "20"}],
            },
            key=key,
        ).status_code
        == 201
    )
    [r] = push(client, e.people["manager"], dev, {**o, "id": key})
    assert r["error_code"] == "duplicate_id"
    # malformed payload
    [r] = push(client, e.people["manager"], dev, op("putaway.record", {"lines": "x"}))
    assert (r["status"], r["error_code"]) == ("REJECTED", "invalid")
    assert balance(db, bid, e.locs.bin1)[:2] == (7, D("140"))  # 5 + 1 (sync) + 1 (online)


# =========================================================================== picking & dispatch


def _task(client: TestClient, db: Session, e: Env5) -> tuple[dict[str, Any], dict[str, Any], str]:
    bid = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    o, _ = allocated_order(client, e, [line(e, 4, "80")])
    t = post(client, e.people["manager"], f"/sales-orders/{o['id']}/picking-tasks").json()
    post(client, e.people["manager"], f"/picking-tasks/{t['id']}/assign",
         {"user_id": str(e.users["staff"].id)})  # fmt: skip
    assert post(client, e.people["staff"], f"/picking-tasks/{t['id']}/start").status_code == 200
    return o, t, bid


def test_offline_scan_and_pick_are_validated_against_the_reservation(
    client: TestClient, db: Session, e: Env5
) -> None:
    dev = register(client, e.people["staff"])
    _, t, bid = _task(client, db, e)
    pl = t["lines"][0]
    ids = {"task_id": t["id"], "line_id": pl["id"]}
    scan = op("picking.scan", {**ids, "code": batch_code(db, bid)})
    over = op("picking.pick", {**ids, "picked_crates": 5, "picked_kg": "100"}, deps=[scan["id"]])
    ok = op("picking.pick", {**ids, "picked_crates": 4, "picked_kg": "80"}, deps=[scan["id"]])
    s, o1, o2 = push(client, e.people["staff"], dev, scan, over, ok)
    assert s["status"] == "ACCEPTED" and s["result"]["matched"] is True
    assert o1["status"] == "CONFLICT" and o1["conflict_type"] in (
        "RESERVATION_CHANGED",
        "INSUFFICIENT_STOCK",
    ), o1
    assert o2["status"] == "ACCEPTED" and o2["result"]["lines"][0]["status"] == "PICKED"
    assert balance(db, bid, e.locs.bin1) == (
        10,
        D("200.000"),
        4,
        D("80.000"),
    )  # picking moves nothing
    wrong = op("picking.scan", {**ids, "code": "WRONG-CODE"})
    [w] = push(client, e.people["staff"], dev, wrong)
    assert w["status"] == "ACCEPTED" and w["result"]["matched"] is False  # recorded, not trusted


def test_offline_dispatch_confirmed_once_through_dispatch_service(
    client: TestClient, db: Session, e: Env5
) -> None:
    dev = register(client, e.people["manager"])
    bid = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    o, _ = allocated_order(client, e, [line(e, 4, "80")])
    picked_and_ready(client, e, o["id"])
    d = op("dispatch.record", {"dispatch": {"order_id": o["id"], "vehicle_no": "LEA-77"}})
    before = movements(db, bid)
    [r] = push(client, e.people["manager"], dev, d)
    assert r["status"] == "ACCEPTED" and r["result"]["status"] == "DISPATCHED", r
    assert balance(db, bid, e.locs.bin1) == (6, D("120.000"), 0, D("0.000"))
    assert movements(db, bid) == before + 1
    [again] = push(client, e.people["manager"], dev, d)
    assert again["replayed"] and movements(db, bid) == before + 1
    assert balance(db, bid, e.locs.bin1)[:2] == (6, D("120.000"))


def test_conflicting_offline_dispatch_is_rejected_for_review_and_deducts_nothing(
    client: TestClient, db: Session, e: Env5
) -> None:
    dev = register(client, e.people["manager"])
    bid = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    o, _ = allocated_order(client, e, [line(e, 4, "80")])
    picked_and_ready(client, e, o["id"])
    offline = op("dispatch.record", {"dispatch": {"order_id": o["id"]}})
    # meanwhile the same picked stock is dispatched online
    ds = post(client, e.people["manager"], "/dispatches", {"order_id": o["id"]}).json()
    post(client, e.people["manager"], f"/dispatches/{ds['id']}/ready")
    assert post(client, e.people["manager"], f"/dispatches/{ds['id']}/confirm").status_code == 200
    after_online = (movements(db, bid), balance(db, bid, e.locs.bin1))
    n_dispatches = db.scalar(select(func.count()).select_from(Dispatch).where(
        Dispatch.order_id == uuid.UUID(o["id"])))  # fmt: skip
    [r] = push(client, e.people["manager"], dev, offline)
    assert (r["status"], r["conflict_type"]) == ("CONFLICT", "DISPATCH_REJECTED"), r
    assert (movements(db, bid), balance(db, bid, e.locs.bin1)) == after_online  # nothing deducted
    assert balance(db, bid, e.locs.bin1)[0] >= 0
    assert db.scalar(select(func.count()).select_from(Dispatch).where(
        Dispatch.order_id == uuid.UUID(o["id"]))) == n_dispatches  # no half-made dispatch  # fmt: skip
    # a picker without dispatch.confirm cannot push a dispatch through either
    staff_dev = register(client, e.people["staff"])
    [s] = push(
        client,
        e.people["staff"],
        staff_dev,
        op("dispatch.record", {"dispatch": {"order_id": o["id"]}}),
    )
    assert s["status"] == "CONFLICT" and "permission" in s["message"]

    # supervisor review: listed, resolvable once, never replayed
    conflicts = get(client, e.people["manager"], "/sync/conflicts")["items"]
    item = next(c for c in conflicts if c["id"] == offline["id"])
    assert item["actions"] == ["resolve", "dismiss"]
    assert client.get(f"{API}/sync/conflicts", headers=e.people["staff"]).status_code == 403
    body = {"decision": "RESOLVED", "notes": "Order already left on DS online", "version": 1}
    assert post(client, e.people["staff"], f"/sync/conflicts/{offline['id']}/resolve",
                body).status_code == 403  # fmt: skip
    rr = post(client, e.people["manager"], f"/sync/conflicts/{offline['id']}/resolve", body)
    assert rr.status_code == 200 and rr.json()["review_status"] == "RESOLVED"
    assert post(client, e.people["manager"], f"/sync/conflicts/{offline['id']}/resolve",
                {**body, "version": 2}).status_code == 409  # fmt: skip
    assert movements(db, bid) == after_online[0]
    [again] = push(client, e.people["manager"], dev, offline)
    assert again["replayed"] and again["status"] == "CONFLICT"  # never auto-replayed


# =========================================================================== pull, status, history


def test_pull_is_scoped_and_contains_offline_work(client: TestClient, db: Session, e: Env5) -> None:
    _, t, bid = _task(client, db, e)
    make_batch(client, db, e, bin_=e.locs2.bin1, crates=3, kg="60", warehouse=e.wh2)
    staff = get(client, e.people["staff"], "/sync/pull")
    whs = {w["id"] for w in staff["warehouses"]}
    assert whs == {str(e.world.warehouse.id)}
    assert {b["warehouse_id"] for b in staff["batches"]} <= whs
    assert any(x["batch_id"] == bid and x["reserved_crates"] == 4 for x in staff["balances"])
    assert [x["id"] for x in staff["picking_tasks"]] == [t["id"]]
    assert staff["picking_tasks"][0]["lines"]  # detail included for offline scanning
    assert staff["dispatchable"] == []  # staff cannot confirm dispatches
    insp = get(client, e.people["inspector"], "/sync/pull")
    assert insp["picking_tasks"] == [] and insp["purchase_orders"] == []
    assert staff["server_time"]


def test_status_and_history_visibility(client: TestClient, db: Session, e: Env5) -> None:
    dev = register(client, e.people["staff"])
    bid = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200", put_away=(5, "100"))
    ok = op(
        "putaway.record",
        {"batch_id": bid, "lines": [{"location_id": str(e.locs.bin1.id), "crates": 1, "kg": "20"}]},
    )
    bad = op(
        "putaway.record",
        {
            "batch_id": bid,
            "lines": [{"location_id": str(e.locs.inactive_bin.id), "crates": 1, "kg": "20"}],
        },
    )
    push(client, e.people["staff"], dev, ok, bad)
    st = get(client, e.people["staff"], "/sync/status", device_id=dev["id"])
    assert st["counts"] == {"ACCEPTED": 1, "CONFLICT": 1} and st["device"]["last_sync_at"]
    mine = get(client, e.people["staff"], "/sync/history")["items"]
    assert {m["id"] for m in mine} == {ok["id"], bad["id"]}
    assert get(client, e.people["staff2"], "/sync/history")["items"] == []  # someone else's
    mgr = get(client, e.people["manager"], "/sync/history", status=["CONFLICT"])["items"]
    assert bad["id"] in {m["id"] for m in mgr}
    one = get(client, e.people["manager"], f"/sync/history/{bad['id']}")
    assert one["payload"]["lines"][0]["location_id"] == str(e.locs.inactive_bin.id)
