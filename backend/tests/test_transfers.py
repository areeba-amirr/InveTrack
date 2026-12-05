"""Internal stock transfers: lifecycle, validation, warehouse access, ledger linkage."""

import uuid
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.audit import AuditLog
from app.models.inventory import InventoryBalance
from app.models.quality import Batch
from app.services import inventory
from tests.phase4_helpers import (
    Env,
    approved_transfer,
    bal,
    batch_total,
    build,
    get,
    ledger_matches_balances,
    movements,
    post,
    put,
    transfer_body,
    transfer_pair,
)

D = Decimal


@pytest.fixture
def e(client: TestClient, db: Session, make_user: Any, make_warehouse: Any) -> Env:
    return build(client, db, make_user, make_warehouse)


# ------------------------------------------------------------------ same warehouse


def test_bin_to_bin_transfer_lifecycle(client: TestClient, db: Session, e: Env) -> None:
    before_total = batch_total(db, e.a)
    r = post(
        client,
        e.people["staff"],
        "/transfers",
        transfer_body(e, e.locs.bin1, e.locs.bin2, 10, "200"),
    )
    assert r.status_code == 201, r.text
    t = r.json()
    assert (t["status"], t["kind"]) == ("DRAFT", "SAME_WAREHOUSE")
    assert t["transfer_number"].startswith("TR-")
    assert bal(db, e.a, e.locs.bin1) == (30, D("600.000"))  # drafts never move stock

    t = post(client, e.people["staff"], f"/transfers/{t['id']}/submit").json()
    assert t["status"] == "PENDING_APPROVAL" and "approve" not in t["actions"]
    t = post(client, e.people["manager"], f"/transfers/{t['id']}/approve").json()
    assert t["status"] == "APPROVED"
    assert bal(db, e.a, e.locs.bin1) == (30, D("600.000"))  # approval does not move stock either

    r = post(client, e.people["staff"], f"/transfers/{t['id']}/complete")
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["status"] == "COMPLETED" and t["completed_by"]["id"]
    assert bal(db, e.a, e.locs.bin1) == (20, D("400.000"))
    assert bal(db, e.a, e.locs.bin2) == (30, D("600.000"))
    assert batch_total(db, e.a) == before_total  # company stock unchanged

    out, inn = transfer_pair(db, e.a)
    assert (out.crates_delta, out.kg_delta, inn.crates_delta, inn.kg_delta) == (
        -10,
        D("-200.000"),
        10,
        D("200.000"),
    )
    assert inn.related_movement_id == out.id
    assert out.from_location_id == inn.from_location_id == e.locs.bin1.id
    assert out.to_location_id == inn.to_location_id == e.locs.bin2.id
    assert {m["movement_type"] for m in t["movements"]} == {"TRANSFER_OUT", "TRANSFER_IN"}
    assert all(m["reference_number"] == t["transfer_number"] for m in t["movements"])
    assert ledger_matches_balances(db, e.a)

    # Same batch, same grade: no new batch was created.
    assert db.scalar(select(Batch).where(Batch.id == uuid.UUID(e.a))) is not None
    assert {b.batch_id for b in db.scalars(select(InventoryBalance).where(
        InventoryBalance.location_id == e.locs.bin2.id))} == {uuid.UUID(e.a)}  # fmt: skip
    actions = [
        a.action
        for a in db.scalars(
            select(AuditLog).where(AuditLog.entity_id == t["id"]).order_by(AuditLog.occurred_at)
        )
    ]
    assert actions == ["CREATE", "SUBMIT", "APPROVE", "COMPLETE"]


def test_zone_to_zone_transfer(client: TestClient, db: Session, e: Env) -> None:
    t = approved_transfer(client, e, e.locs.bin2, e.z2bin, 20, "400")
    assert post(client, e.people["staff"], f"/transfers/{t['id']}/complete").status_code == 200
    assert bal(db, e.a, e.locs.bin2) == (0, D("0.000"))
    assert bal(db, e.a, e.z2bin) == (20, D("400.000"))


def test_quarantine_stock_moves_only_between_quarantine_locations(
    client: TestClient, db: Session, e: Env, make_warehouse: Any
) -> None:
    r = post(client, e.people["staff"], "/transfers",
             transfer_body(e, e.locs.quarantine, e.locs.bin1, 5, "100", batch_id=e.rej))  # fmt: skip
    assert r.status_code == 422 and r.json()["field"] == "dest_location_id"
    r = post(client, e.people["staff"], "/transfers",
             transfer_body(e, e.locs.bin1, e.locs.quarantine, 5, "100"))  # fmt: skip
    assert r.status_code == 422 and "bin" in r.json()["detail"]
    qa2 = e.locs2.quarantine
    t = approved_transfer(client, e, e.locs.quarantine, qa2, 5, "100", batch_id=e.rej,
                          requester="manager", approver="admin")  # fmt: skip
    assert post(client, e.people["staff"], f"/transfers/{t['id']}/dispatch").status_code == 200
    assert post(client, e.people["staff2"], f"/transfers/{t['id']}/receive").status_code == 200
    assert bal(db, e.rej, qa2) == (5, D("100.000"))
    summary = get(client, e.people["admin"], "/inventory/summary", warehouse_id=str(e.wh2.id))
    assert (summary[0]["quarantine_crates"], summary[0]["saleable_crates"]) == (5, 0)


@pytest.mark.parametrize(
    ("crates", "kg", "field"),
    [(31, "10", "crates"), (1, "600.001", "kg"), (0, "0", "crates")],
)
def test_source_must_hold_the_quantity(
    client: TestClient, e: Env, crates: int, kg: str, field: str
) -> None:
    r = post(
        client,
        e.people["staff"],
        "/transfers",
        transfer_body(e, e.locs.bin1, e.locs.bin2, crates, kg),
    )
    assert r.status_code == 422, r.text
    assert r.json()["field"] == field


def test_destination_rules(client: TestClient, e: Env) -> None:
    same = post(
        client, e.people["staff"], "/transfers", transfer_body(e, e.locs.bin1, e.locs.bin1, 1, "1")
    )
    assert same.status_code == 422 and same.json()["field"] == "dest_location_id"
    inactive = post(client, e.people["staff"], "/transfers",
                    transfer_body(e, e.locs.bin1, e.locs.inactive_bin, 1, "1"))  # fmt: skip
    assert inactive.status_code == 422 and "inactive" in inactive.json()["detail"]
    zone = post(
        client, e.people["staff"], "/transfers", transfer_body(e, e.locs.bin1, e.locs.zone, 1, "1")
    )
    assert zone.status_code == 422  # stock lives in bins only
    nobatch = post(client, e.people["staff"], "/transfers",
                   transfer_body(e, e.locs.bin1, e.locs.bin2, 1, "1", batch_id=str(uuid.uuid4())))  # fmt: skip
    assert nobatch.status_code == 422 and nobatch.json()["field"] == "batch_id"
    empty_src = post(
        client, e.people["staff"], "/transfers", transfer_body(e, e.z2bin, e.locs.bin2, 1, "1")
    )
    assert empty_src.status_code == 422 and empty_src.json()["field"] == "source_location_id"
    short = post(
        client,
        e.people["staff"],
        "/transfers",
        {**transfer_body(e, e.locs.bin1, e.locs.bin2, 1, "1"), "reason": " x "},
    )
    assert short.status_code == 422


def test_stock_is_rechecked_when_executed(client: TestClient, db: Session, e: Env) -> None:
    """Approved transfers do not reserve stock; completion re-checks it under lock."""
    t1 = approved_transfer(client, e, e.locs.bin1, e.locs.bin2, 20, "400")
    t2 = approved_transfer(client, e, e.locs.bin1, e.z2bin, 20, "400")
    assert post(client, e.people["staff"], f"/transfers/{t1['id']}/complete").status_code == 200
    r = post(client, e.people["staff"], f"/transfers/{t2['id']}/complete")
    assert r.status_code == 422 and "Insufficient" in r.json()["detail"]
    assert get(client, e.people["staff"], f"/transfers/{t2['id']}")["status"] == "APPROVED"
    assert bal(db, e.a, e.z2bin) == (0, D("0"))
    assert bal(db, e.a, e.locs.bin1) == (10, D("200.000"))
    assert ledger_matches_balances(db, e.a)


# ------------------------------------------------------------------ between warehouses


def test_inter_warehouse_transfer_goes_through_transit(
    client: TestClient, db: Session, e: Env
) -> None:
    dest = e.locs2.bin1
    t = approved_transfer(
        client, e, e.locs.bin1, dest, 10, "200", requester="manager", approver="admin"
    )
    assert t["kind"] == "INTER_WAREHOUSE"
    assert get(client, e.people["staff"], f"/transfers/{t['id']}")["actions"] == ["dispatch"]
    assert get(client, e.people["staff2"], f"/transfers/{t['id']}")["actions"] == []
    # Staff of the destination warehouse cannot dispatch; they receive.
    assert post(client, e.people["staff2"], f"/transfers/{t['id']}/dispatch").status_code == 403
    assert post(client, e.people["staff"], f"/transfers/{t['id']}/complete").status_code == 409

    r = post(client, e.people["staff"], f"/transfers/{t['id']}/dispatch")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "IN_TRANSIT"
    assert bal(db, e.a, e.locs.bin1) == (20, D("400.000"))
    assert bal(db, e.a, dest) == (0, D("0"))  # in transit: in no location

    s2 = get(client, e.people["staff2"], "/inventory/summary", warehouse_id=str(e.wh2.id))
    assert (s2[0]["in_transit_crates"], s2[0]["in_transit_kg"], s2[0]["saleable_crates"]) == (
        10,
        "200.000",
        0,
    )
    dash = get(client, e.people["admin"], "/inventory/dashboard")
    assert dash["totals"]["in_transit"] == {"crates": 10, "kg": "200.000"}
    # Saleable + in transit = the stock before the transfer (nothing lost or duplicated).
    assert batch_total(db, e.a) == (40, D("800.000"))
    detail = get(client, e.people["admin"], f"/batches/{e.a}")
    assert (detail["qty"]["located_crates"], detail["qty"]["in_transit_crates"]) == (40, 10)

    assert post(client, e.people["staff"], f"/transfers/{t['id']}/receive").status_code == 403
    assert (
        post(
            client, e.people["staff2"], f"/transfers/{t['id']}/cancel", {"reason": "nope"}
        ).status_code
        == 409
    )
    r = post(client, e.people["staff2"], f"/transfers/{t['id']}/receive")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "COMPLETED"
    assert bal(db, e.a, dest) == (10, D("200.000"))
    assert batch_total(db, e.a) == (50, D("1000.000"))

    out, inn = transfer_pair(db, e.a)
    assert inn.related_movement_id == out.id
    assert (out.warehouse_id, inn.warehouse_id) == (e.world.warehouse.id, e.wh2.id)
    b2 = db.scalar(select(InventoryBalance).where(InventoryBalance.location_id == dest.id))
    assert b2 is not None and b2.warehouse_id == e.wh2.id  # balance follows the location

    # The destination warehouse now sees the batch and its own stock (not warehouse 1's).
    seen = get(client, e.people["staff2"], f"/batches/{e.a}")
    assert seen["batch_code"]
    rows = get(client, e.people["staff2"], "/inventory/balances")["items"]
    assert [(x["location"]["full_code"], x["warehouse"]["id"]) for x in rows] == [
        ("Z1-R1-B1", str(e.wh2.id))
    ]
    assert ledger_matches_balances(db, e.a)


def test_requester_needs_access_to_both_warehouses(client: TestClient, e: Env) -> None:
    r = post(
        client, e.people["staff"], "/transfers", transfer_body(e, e.locs.bin1, e.locs2.bin1, 1, "1")
    )
    assert r.status_code == 403 and "destination" in r.json()["detail"]
    r = post(
        client,
        e.people["staff2"],
        "/transfers",
        transfer_body(e, e.locs.bin1, e.locs2.bin1, 1, "1"),
    )
    assert r.status_code == 403 and "source" in r.json()["detail"]
    t = post(client, e.people["manager"], "/transfers",
             transfer_body(e, e.locs.bin1, e.locs2.bin1, 1, "1", submit=True)).json()  # fmt: skip
    # A manager of warehouse 1 only cannot approve a transfer into warehouse 2.
    assert post(client, e.people["manager1"], f"/transfers/{t['id']}/approve").status_code == 403
    # Destination-warehouse staff can see it.
    assert get(client, e.people["staff2"], f"/transfers/{t['id']}")["id"] == t["id"]


def test_transfer_visibility_is_scoped(
    client: TestClient, e: Env, make_user: Any, make_warehouse: Any
) -> None:
    from tests.conftest import login

    t = approved_transfer(client, e, e.locs.bin1, e.locs.bin2, 1, "1")
    outsider = login(client, make_user("WAREHOUSE_MANAGER", warehouses=[make_warehouse()]))
    assert client.get(f"/api/v1/transfers/{t['id']}", headers=outsider).status_code == 404
    assert get(client, outsider, "/transfers")["total"] == 0


# ------------------------------------------------------------------ lifecycle rules


def test_segregation_of_duties(client: TestClient, e: Env) -> None:
    t = post(client, e.people["manager"], "/transfers",
             transfer_body(e, e.locs.bin1, e.locs.bin2, 1, "1", submit=True)).json()  # fmt: skip
    r = post(client, e.people["manager"], f"/transfers/{t['id']}/approve")
    assert r.status_code == 403 and "you requested" in r.json()["detail"]
    assert (
        post(
            client, e.people["manager"], f"/transfers/{t['id']}/reject", {"reason": "mine"}
        ).status_code
        == 403
    )
    t2 = post(client, e.people["super"], "/transfers",
              transfer_body(e, e.locs.bin1, e.locs.bin2, 1, "1", submit=True)).json()  # fmt: skip
    assert post(client, e.people["super"], f"/transfers/{t2['id']}/approve").status_code == 200


def test_permissions(client: TestClient, e: Env) -> None:
    body = transfer_body(e, e.locs.bin1, e.locs.bin2, 1, "1", submit=True)
    assert post(client, e.people["sales"], "/transfers", body).status_code == 403
    assert post(client, e.people["inspector"], "/transfers", body).status_code == 403
    t = post(client, e.people["staff"], "/transfers", body).json()
    assert post(client, e.people["staff"], f"/transfers/{t['id']}/approve").status_code == 403
    assert (
        post(
            client, e.people["sales"], f"/transfers/{t['id']}/cancel", {"reason": "Not mine"}
        ).status_code
        == 403
    )
    # Everyone with inventory.read may look.
    assert get(client, e.people["sales"], f"/transfers/{t['id']}")["actions"] == []


def test_reject_is_final_and_cancel_moves_nothing(client: TestClient, db: Session, e: Env) -> None:
    t = post(client, e.people["staff"], "/transfers",
             transfer_body(e, e.locs.bin1, e.locs.bin2, 1, "1", submit=True)).json()  # fmt: skip
    assert (
        post(
            client, e.people["manager"], f"/transfers/{t['id']}/reject", {"reason": "x"}
        ).status_code
        == 422
    )
    r = post(client, e.people["manager"], f"/transfers/{t['id']}/reject", {"reason": "Wrong bin"})
    assert r.json()["status"] == "REJECTED" and r.json()["rejection_reason"] == "Wrong bin"
    assert post(client, e.people["manager"], f"/transfers/{t['id']}/approve").status_code == 409
    assert (
        post(
            client, e.people["staff"], f"/transfers/{t['id']}/cancel", {"reason": "late"}
        ).status_code
        == 409
    )

    a = approved_transfer(client, e, e.locs.bin1, e.locs.bin2, 5, "100")
    r = post(client, e.people["staff"], f"/transfers/{a['id']}/cancel", {"reason": "Not needed"})
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
    assert post(client, e.people["staff"], f"/transfers/{a['id']}/complete").status_code == 409
    assert movements(db, e.a, "TRANSFER_OUT", "TRANSFER_IN") == []


def test_draft_edit_and_version(client: TestClient, e: Env) -> None:
    t = post(
        client, e.people["staff"], "/transfers", transfer_body(e, e.locs.bin1, e.locs.bin2, 1, "1")
    ).json()
    body = {**transfer_body(e, e.locs.bin1, e.z2bin, 2, "40"), "version": t["version"]}
    r = put(client, e.people["staff"], f"/transfers/{t['id']}", body)
    assert r.status_code == 200 and r.json()["dest_location"]["full_code"] == "Z2-R1-B1"
    assert put(client, e.people["staff"], f"/transfers/{t['id']}", body).status_code == 409  # stale
    other = put(client, e.people["manager"], f"/transfers/{t['id']}", {**body, "version": None})
    assert other.status_code == 403


def test_complete_is_idempotent_and_never_posts_twice(
    client: TestClient, db: Session, e: Env
) -> None:
    t = approved_transfer(client, e, e.locs.bin1, e.locs.bin2, 5, "100")
    key = str(uuid.uuid4())
    r1 = post(client, e.people["staff"], f"/transfers/{t['id']}/complete", key=key)
    r2 = post(client, e.people["staff"], f"/transfers/{t['id']}/complete", key=key)
    assert (r1.status_code, r2.status_code) == (200, 200)
    assert r2.headers.get("Idempotent-Replay") == "true"
    assert post(client, e.people["staff"], f"/transfers/{t['id']}/complete").status_code == 409
    assert len(movements(db, e.a, "TRANSFER_OUT", "TRANSFER_IN")) == 2
    assert bal(db, e.a, e.locs.bin2) == (25, D("500.000"))


def test_failure_after_out_posting_rolls_everything_back(
    client: TestClient, db: Session, e: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = approved_transfer(client, e, e.locs.bin1, e.locs.bin2, 5, "100")

    def boom(*a: Any, **k: Any) -> Any:
        raise RuntimeError("simulated crash between OUT and IN")

    monkeypatch.setattr(inventory, "transfer_in", boom)
    r = post(client, e.people["staff"], f"/transfers/{t['id']}/complete")
    assert r.status_code == 500  # unexpected error: the whole request transaction rolls back
    monkeypatch.undo()
    db.expire_all()
    assert movements(db, e.a, "TRANSFER_OUT", "TRANSFER_IN") == []
    assert bal(db, e.a, e.locs.bin1) == (30, D("600.000"))
    assert get(client, e.people["staff"], f"/transfers/{t['id']}")["status"] == "APPROVED"
    assert post(client, e.people["staff"], f"/transfers/{t['id']}/complete").status_code == 200
