"""Stock adjustments and wastage: approval, application through InventoryService, audit."""

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.models.audit import AuditLog
from app.services import auth as auth_service
from app.services import inventory
from app.services.context import RequestMeta
from app.services.errors import Conflict
from app.services.idempotency import WriteContext
from tests.phase4_helpers import (
    Env,
    bal,
    build,
    get,
    ledger_matches_balances,
    movements,
    post,
)

D = Decimal


@pytest.fixture
def e(client: TestClient, db: Session, make_user: Any, make_warehouse: Any) -> Env:
    return build(client, db, make_user, make_warehouse)


def adj_body(e: Env, loc: Any, crates: int, kg: str, **kw: Any) -> dict[str, Any]:
    return {
        "batch_id": kw.pop("batch_id", e.a),
        "location_id": str(loc.id),
        "crates_delta": crates,
        "kg_delta": kg,
        "reason": kw.pop("reason", "Recounted after delivery mix-up"),
        **kw,
    }


def approved_adj(
    client: TestClient, e: Env, loc: Any, crates: int, kg: str, **kw: Any
) -> dict[str, Any]:
    r = post(
        client, e.people["staff"], "/adjustments", adj_body(e, loc, crates, kg, submit=True, **kw)
    )
    assert r.status_code == 201, r.text
    r = post(client, e.people["manager"], f"/adjustments/{r.json()['id']}/approve")
    assert r.status_code == 200, r.text
    return dict(r.json())


# ------------------------------------------------------------------ adjustments


def test_adjustment_lifecycle_records_before_and_after(
    client: TestClient, db: Session, e: Env
) -> None:
    r = post(client, e.people["staff"], "/adjustments", adj_body(e, e.locs.bin1, -2, "-41.500"))
    assert r.status_code == 201, r.text
    a = r.json()
    assert (a["status"], a["adjustment_number"][:4]) == ("DRAFT", "ADJ-")
    assert (a["current_crates"], a["current_kg"]) == (30, "600.000")
    a = post(client, e.people["staff"], f"/adjustments/{a['id']}/submit").json()
    a = post(client, e.people["manager"], f"/adjustments/{a['id']}/approve").json()
    assert a["status"] == "APPROVED" and bal(db, e.a, e.locs.bin1) == (30, D("600.000"))
    assert post(client, e.people["staff"], f"/adjustments/{a['id']}/apply").status_code == 403

    r = post(client, e.people["manager"], f"/adjustments/{a['id']}/apply")
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["status"] == "APPLIED"
    assert a["balance_before"] == {"crates": 30, "kg": "600.000"}
    assert a["balance_after"] == {"crates": 28, "kg": "558.500"}
    assert bal(db, e.a, e.locs.bin1) == (28, D("558.500"))
    (m,) = movements(db, e.a, "ADJUSTMENT_DECREASE")
    assert (m.crates_delta, m.kg_delta, m.dedupe_key) == (
        -2,
        D("-41.500"),
        f"adjustment:{a['id']}:dec",
    )
    assert a["movement_id"] == str(m.id)
    assert ledger_matches_balances(db, e.a)
    log = db.scalar(
        select(AuditLog).where(AuditLog.entity_id == a["id"], AuditLog.action == "APPLY")
    )
    assert log is not None and log.before and log.after
    assert (log.before["crates"], log.before["kg"], log.after["crates"], log.after["kg"]) == (
        30, "600.000", 28, "558.500",
    )  # fmt: skip


def test_mixed_sign_adjustment_posts_two_rows(client: TestClient, db: Session, e: Env) -> None:
    a = approved_adj(client, e, e.locs.bin2, 1, "-3.250")
    r = post(client, e.people["manager"], f"/adjustments/{a['id']}/apply")
    assert r.status_code == 200, r.text
    rows = movements(db, e.a, "ADJUSTMENT_INCREASE", "ADJUSTMENT_DECREASE")
    assert sorted((m.movement_type, m.crates_delta, m.kg_delta) for m in rows) == [
        ("ADJUSTMENT_DECREASE", 0, D("-3.250")),
        ("ADJUSTMENT_INCREASE", 1, D("0.000")),
    ]
    assert bal(db, e.a, e.locs.bin2) == (21, D("396.750"))
    assert len(r.json()["movements"]) == 2


@pytest.mark.parametrize(
    ("crates", "kg", "field"),
    [(-31, "0", "crates_delta"), (0, "-600.001", "kg_delta"), (0, "0", "crates_delta")],
)
def test_adjustment_cannot_make_stock_negative_or_do_nothing(
    client: TestClient, e: Env, crates: int, kg: str, field: str
) -> None:
    r = post(client, e.people["staff"], "/adjustments", adj_body(e, e.locs.bin1, crates, kg))
    assert r.status_code == 422 and r.json()["field"] == field


def test_adjustment_validation(client: TestClient, e: Env) -> None:
    assert (
        post(
            client, e.people["staff"], "/adjustments", adj_body(e, e.locs.bin1, 1, "0", reason="  ")
        ).status_code
        == 422
    )
    wrong = post(client, e.people["staff"], "/adjustments", adj_body(e, e.locs.quarantine, 1, "0"))
    assert wrong.status_code == 422 and wrong.json()["field"] == "location_id"
    other_wh = post(client, e.people["staff"], "/adjustments", adj_body(e, e.locs2.bin1, 1, "1"))
    assert other_wh.status_code == 403
    assert (
        post(
            client, e.people["sales"], "/adjustments", adj_body(e, e.locs.bin1, 1, "1")
        ).status_code
        == 403
    )
    # Found stock in a bin that never held the batch: allowed, but the bin must be usable.
    inactive = post(
        client, e.people["staff"], "/adjustments", adj_body(e, e.locs.inactive_bin, 1, "1")
    )
    assert inactive.status_code == 422
    assert (
        post(client, e.people["staff"], "/adjustments", adj_body(e, e.z2bin, 1, "1")).status_code
        == 201
    )


def test_apply_rechecks_stock(client: TestClient, db: Session, e: Env) -> None:
    a1 = approved_adj(client, e, e.locs.bin2, -15, "-300")
    a2 = approved_adj(client, e, e.locs.bin2, -15, "-300")
    assert post(client, e.people["manager"], f"/adjustments/{a1['id']}/apply").status_code == 200
    r = post(client, e.people["manager"], f"/adjustments/{a2['id']}/apply")
    assert r.status_code == 422 and "Insufficient" in r.json()["detail"]
    assert get(client, e.people["manager"], f"/adjustments/{a2['id']}")["status"] == "APPROVED"
    assert bal(db, e.a, e.locs.bin2) == (5, D("100.000"))


def test_adjustment_applies_once(client: TestClient, db: Session, e: Env) -> None:
    a = approved_adj(client, e, e.locs.bin1, 2, "10")
    key = str(uuid.uuid4())
    r1 = post(client, e.people["manager"], f"/adjustments/{a['id']}/apply", key=key)
    r2 = post(client, e.people["manager"], f"/adjustments/{a['id']}/apply", key=key)
    assert (r1.status_code, r2.status_code, r2.headers.get("Idempotent-Replay")) == (
        200,
        200,
        "true",
    )
    assert post(client, e.people["manager"], f"/adjustments/{a['id']}/apply").status_code == 409
    assert len(movements(db, e.a, "ADJUSTMENT_INCREASE")) == 1
    assert bal(db, e.a, e.locs.bin1) == (32, D("610.000"))


def test_ledger_refuses_a_second_posting_of_the_same_document(db: Session, e: Env) -> None:
    """Even calling InventoryService directly twice cannot post the same adjustment twice."""
    actor = auth_service.build_actor(e.users["manager"], uuid.uuid4())
    w = WriteContext(db=db, actor=actor, meta=RequestMeta(), idempotency_key=uuid.uuid4(),
                     method="POST", path="/t", request_hash="t")  # fmt: skip
    doc = uuid.uuid4()
    args: dict[str, Any] = {
        "kind": "ADJUSTMENT", "adjustment_id": doc, "batch_id": uuid.UUID(e.a),
        "location_id": e.locs.bin1.id, "crates_delta": 1, "kg_delta": D("1"), "notes": None,
    }  # fmt: skip
    inventory.apply_correction(w, **args)
    with pytest.raises(Conflict):
        inventory.apply_correction(w, **args)


def test_adjustment_segregation_reject_and_cancel(client: TestClient, db: Session, e: Env) -> None:
    mine = post(
        client, e.people["manager"], "/adjustments", adj_body(e, e.locs.bin1, 1, "1", submit=True)
    ).json()
    assert (
        post(client, e.people["manager"], f"/adjustments/{mine['id']}/approve").status_code == 403
    )
    assert "approve" not in mine["actions"]
    r = post(
        client, e.people["admin"], f"/adjustments/{mine['id']}/reject", {"reason": "No evidence"}
    )
    assert r.json()["status"] == "REJECTED"
    assert post(client, e.people["admin"], f"/adjustments/{mine['id']}/approve").status_code == 409
    a = approved_adj(client, e, e.locs.bin1, 1, "1")
    assert (
        post(
            client, e.people["staff"], f"/adjustments/{a['id']}/cancel", {"reason": "Found it"}
        ).json()["status"]
        == "CANCELLED"
    )
    assert post(client, e.people["manager"], f"/adjustments/{a['id']}/apply").status_code == 409
    assert movements(db, e.a, "ADJUSTMENT_INCREASE", "ADJUSTMENT_DECREASE") == []


def test_quarantine_stock_can_be_adjusted(client: TestClient, db: Session, e: Env) -> None:
    a = approved_adj(client, e, e.locs.quarantine, -1, "-20", batch_id=e.rej)
    assert post(client, e.people["manager"], f"/adjustments/{a['id']}/apply").status_code == 200
    assert bal(db, e.rej, e.locs.quarantine) == (9, D("180.000"))


# ------------------------------------------------------------------ wastage


def waste_body(e: Env, loc: Any, crates: int, kg: str, **kw: Any) -> dict[str, Any]:
    return {
        "batch_id": kw.pop("batch_id", e.a),
        "location_id": str(loc.id),
        "crates": crates,
        "kg": kg,
        "reason": kw.pop("reason", "SPOILAGE"),
        "description": kw.pop("description", "Mould on top layer"),
        **kw,
    }


def test_wastage_lifecycle(client: TestClient, db: Session, e: Env) -> None:
    r = post(
        client,
        e.people["inspector"],
        "/wastage",
        waste_body(e, e.locs.bin1, 3, "55.250", submit=True),
    )
    assert r.status_code == 201, r.text
    w = r.json()
    assert (w["status"], w["wastage_number"][:3]) == ("PENDING_APPROVAL", "WS-")
    assert post(client, e.people["inspector"], f"/wastage/{w['id']}/approve").status_code == 403
    w = post(client, e.people["manager"], f"/wastage/{w['id']}/approve").json()
    assert w["status"] == "APPROVED" and bal(db, e.a, e.locs.bin1) == (30, D("600.000"))
    assert post(client, e.people["staff"], f"/wastage/{w['id']}/apply").status_code == 403
    r = post(client, e.people["manager"], f"/wastage/{w['id']}/apply")
    assert r.status_code == 200, r.text
    w = r.json()
    assert w["status"] == "APPLIED"
    assert (w["balance_before"], w["balance_after"]) == (
        {"crates": 30, "kg": "600.000"}, {"crates": 27, "kg": "544.750"},
    )  # fmt: skip
    (m,) = movements(db, e.a, "WASTAGE")
    assert (m.crates_delta, m.kg_delta, m.dedupe_key) == (-3, D("-55.250"), f"wastage:{w['id']}")
    assert w["movements"][0]["reference_number"] == w["wastage_number"]
    assert ledger_matches_balances(db, e.a)
    dash = get(
        client, e.people["manager"], "/inventory/dashboard", warehouse_id=str(e.world.warehouse.id)
    )
    assert dash["wastage_applied_30d"] == {"crates": 3, "kg": "55.250"}
    assert dash["totals"]["saleable"] == {"crates": 47, "kg": "944.750"}
    assert post(client, e.people["manager"], f"/wastage/{w['id']}/apply").status_code == 409
    assert len(movements(db, e.a, "WASTAGE")) == 1


def test_wastage_validation(client: TestClient, e: Env) -> None:
    too_much = post(client, e.people["staff"], "/wastage", waste_body(e, e.locs.bin1, 31, "1"))
    assert too_much.status_code == 422 and too_much.json()["field"] == "crates"
    assert (
        post(
            client,
            e.people["staff"],
            "/wastage",
            waste_body(e, e.locs.bin1, 1, "1", reason="THEFT"),
        ).status_code
        == 422
    )
    assert (
        post(client, e.people["staff"], "/wastage", waste_body(e, e.locs.bin1, 0, "0")).status_code
        == 422
    )
    assert (
        post(
            client,
            e.people["staff"],
            "/wastage",
            waste_body(e, e.locs.bin1, 1, "1", description=""),
        ).status_code
        == 422
    )
    future = (utcnow() + timedelta(days=1)).isoformat()
    r = post(
        client,
        e.people["staff"],
        "/wastage",
        waste_body(e, e.locs.bin1, 1, "1", occurred_at=future),
    )
    assert r.status_code == 422 and r.json()["field"] == "occurred_at"
    assert (
        post(client, e.people["sales"], "/wastage", waste_body(e, e.locs.bin1, 1, "1")).status_code
        == 403
    )
    assert (
        post(client, e.people["staff"], "/wastage", waste_body(e, e.z2bin, 1, "1")).status_code
        == 422
    )
    for reason in (
        "SPOILAGE",
        "PHYSICAL_DAMAGE",
        "HANDLING_LOSS",
        "QUALITY_DETERIORATION",
        "OTHER",
    ):
        assert (
            post(
                client,
                e.people["staff"],
                "/wastage",
                waste_body(e, e.locs.bin1, 1, "1", reason=reason),
            ).status_code
            == 201
        )


def test_wastage_of_quarantine_stock_and_insufficient_at_apply(
    client: TestClient, db: Session, e: Env
) -> None:
    ids = []
    for _ in range(2):
        w = post(client, e.people["staff"], "/wastage",
                 waste_body(e, e.locs.quarantine, 6, "120", batch_id=e.rej, submit=True)).json()  # fmt: skip
        ids.append(post(client, e.people["manager"], f"/wastage/{w['id']}/approve").json()["id"])
    assert post(client, e.people["manager"], f"/wastage/{ids[0]}/apply").status_code == 200
    r = post(client, e.people["manager"], f"/wastage/{ids[1]}/apply")
    assert r.status_code == 422 and "Insufficient" in r.json()["detail"]
    assert bal(db, e.rej, e.locs.quarantine) == (4, D("80.000"))


def test_wastage_reject_and_cancel_never_touch_stock(
    client: TestClient, db: Session, e: Env
) -> None:
    w = post(
        client, e.people["staff"], "/wastage", waste_body(e, e.locs.bin1, 1, "1", submit=True)
    ).json()
    r = post(client, e.people["manager"], f"/wastage/{w['id']}/reject", {"reason": "Fruit is fine"})
    assert r.json()["status"] == "REJECTED"
    assert post(client, e.people["manager"], f"/wastage/{w['id']}/apply").status_code == 409
    d = post(client, e.people["staff"], "/wastage", waste_body(e, e.locs.bin1, 1, "1")).json()
    assert (
        post(
            client, e.people["staff"], f"/wastage/{d['id']}/cancel", {"reason": "Duplicate"}
        ).json()["status"]
        == "CANCELLED"
    )
    assert movements(db, e.a, "WASTAGE") == []
    assert bal(db, e.a, e.locs.bin1) == (30, D("600.000"))
