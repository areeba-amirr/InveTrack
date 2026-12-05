"""Quality inspection: source rules, quantity validation, partial/final, grades, duplicates."""

import re
import uuid
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.audit import AuditLog
from app.models.quality import Batch
from tests.conftest import login, write_headers
from tests.phase3_helpers import (
    complete,
    create_inspection,
    grades,
    inspect_and_complete,
    result,
    verified_grn,
)
from tests.procurement_helpers import (
    API,
    World,
    approved_po,
    create_grn,
    grn_act,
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
        "inspector": login(client, make_user("QUALITY_INSPECTOR", warehouses=[world.warehouse])),
        "admin": login(client, make_user("ADMIN", all_warehouses=True)),
    }


@pytest.fixture
def g(db: Session) -> dict[str, Any]:
    return grades(db)


@pytest.fixture
def grn(client: TestClient, people: dict[str, Any], world: World) -> dict[str, Any]:
    return verified_grn(client, people, world)  # 100 crates / 2000.000 kg of oranges


def item_id(grn: dict[str, Any]) -> str:
    return str(grn["lines"][0]["id"])


def test_inspection_against_verified_grn(
    client: TestClient, people: dict[str, Any], grn: dict[str, Any], g: dict[str, Any]
) -> None:
    r = create_inspection(
        client,
        people["inspector"],
        item_id(grn),
        [result(g["A"], 40, "810.250")],
        observations="Firm, good colour",
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert re.fullmatch(r"QC-\d{4}-\d{5}", body["inspection_number"]) and body["status"] == "DRAFT"
    assert (
        body["grn"]["grn_number"] == grn["grn_number"]
        and body["supplier"]["id"] == grn["supplier"]["id"]
    )
    assert body["inspector"]["email"] and body["actions"] == ["edit", "complete", "cancel"]
    # A draft classifies nothing yet: the whole line is still pending.
    assert (body["line"]["remaining_crates"], body["line"]["remaining_kg"]) == (100, "2000.000")


def test_unverified_grn_cannot_be_inspected(
    client: TestClient, people: dict[str, Any], world: World, g: dict[str, Any]
) -> None:
    po = approved_po(client, people["manager"], people["admin"], po_body(world))
    draft = create_grn(client, people["staff"], po, [grn_line(po, 0, crates=10, net="200")]).json()
    grn_act(client, people["staff"], draft["id"], "submit")  # SUBMITTED, not verified
    r = create_inspection(
        client, people["inspector"], draft["lines"][0]["id"], [result(g["A"], 10, "200")]
    )
    assert r.status_code == 409 and "verified" in r.text


def test_permissions(
    client: TestClient, people: dict[str, Any], grn: dict[str, Any], g: dict[str, Any], as_role: Any
) -> None:
    assert (
        create_inspection(
            client, people["staff"], item_id(grn), [result(g["A"], 1, "1")]
        ).status_code
        == 403
    )
    assert client.get(f"{API}/quality/pending", headers=as_role("SALES_STAFF")).status_code == 403
    assert client.get(f"{API}/quality/pending", headers=people["manager"]).status_code == 200


@pytest.mark.parametrize(
    ("results", "fragment"),
    [
        (
            [("A", 60, "1000"), ("B", 41, "900")],
            "crates (101) would exceed",
        ),  # crates over, kg fine
        (
            [("A", 60, "1500"), ("B", 40, "500.001")],
            "kg (2000.001) would exceed",
        ),  # kg over, crates fine
    ],
)
def test_accepted_plus_rejected_cannot_exceed_received(
    client: TestClient,
    people: dict[str, Any],
    grn: dict[str, Any],
    g: dict[str, Any],
    results: list[Any],
    fragment: str,
) -> None:
    r = create_inspection(
        client, people["inspector"], item_id(grn), [result(g[c], n, k) for c, n, k in results]
    )
    assert r.status_code == 422 and fragment in r.text


def test_rejection_needs_reason_and_duplicate_grades_rejected(
    client: TestClient, people: dict[str, Any], grn: dict[str, Any], g: dict[str, Any]
) -> None:
    r = create_inspection(
        client, people["inspector"], item_id(grn), [result(g["REJECTED"], 5, "90")]
    )
    assert r.status_code == 422 and "rejection reason" in r.text
    r = create_inspection(
        client,
        people["inspector"],
        item_id(grn),
        [result(g["A"], 5, "90"), result(g["A"], 5, "90")],
    )
    assert r.status_code == 422 and "appears twice" in r.text
    r = create_inspection(client, people["inspector"], item_id(grn), [result(g["A"], 5, None)])
    assert r.status_code == 422 and "weight in kg" in r.text


def test_multiple_grades_create_separate_batches(
    client: TestClient, people: dict[str, Any], grn: dict[str, Any], g: dict[str, Any], db: Session
) -> None:
    done = inspect_and_complete(client, people["inspector"], item_id(grn), [
        result(g["A"], 50, "1012.400"), result(g["B"], 30, "598.100"), result(g["REJECTED"], 20, "389.500", "Mould on 20 crates"),
    ], is_final=True)  # fmt: skip
    assert (
        done["status"] == "COMPLETED"
        and done["unaccounted_crates"] == 0
        and done["unaccounted_kg"] == "0.000"
    )
    assert done["totals"] == {
        "accepted_crates": 80,
        "accepted_kg": "1610.500",
        "rejected_crates": 20,
        "rejected_kg": "389.500",
    }
    codes = [r["batch_code"] for r in done["results"]]
    assert all(codes) and len(set(codes)) == 3
    batches = {
        b.grade.code: b
        for b in db.scalars(select(Batch).where(Batch.inspection_id == uuid.UUID(done["id"])))
    }
    assert set(batches) == {"A", "B", "REJECTED"}
    assert batches["REJECTED"].is_quarantine and not batches["A"].is_quarantine
    a = batches["A"]
    assert (a.initial_crates, a.initial_kg) == (50, Decimal("1012.400"))
    assert (a.unassigned_crates, a.unassigned_kg) == (
        50,
        Decimal("1012.400"),
    )  # nothing put away yet
    assert all(b.status == "PENDING_PUTAWAY" for b in batches.values())


def test_partial_inspection_keeps_rest_pending(
    client: TestClient, people: dict[str, Any], grn: dict[str, Any], g: dict[str, Any]
) -> None:
    h = people["inspector"]
    first = inspect_and_complete(client, h, item_id(grn), [result(g["A"], 40, "800.000")])
    assert (first["line"]["remaining_crates"], first["line"]["remaining_kg"]) == (60, "1200.000")
    pending = client.get(
        f"{API}/quality/pending", params={"q": grn["grn_number"]}, headers=h
    ).json()["items"]
    assert (
        len(pending) == 1
        and pending[0]["qty"]["remaining_crates"] == 60
        and pending[0]["inspections"] == 1
    )
    # Second inspection cannot classify more than what remains.
    over = create_inspection(client, h, item_id(grn), [result(g["B"], 61, "100")])
    assert over.status_code == 422
    second = inspect_and_complete(
        client, h, item_id(grn), [result(g["B"], 60, "1200.000")], is_final=True
    )
    assert second["line"]["remaining_crates"] == 0
    assert (
        client.get(f"{API}/quality/pending", params={"q": grn["grn_number"]}, headers=h).json()[
            "total"
        ]
        == 0
    )
    closed = create_inspection(client, h, item_id(grn), [result(g["C"], 1, "1")])
    assert closed.status_code == 409 and "fully inspected" in closed.text


def test_final_inspection_records_variance_explicitly(
    client: TestClient, people: dict[str, Any], grn: dict[str, Any], g: dict[str, Any]
) -> None:
    h = people["inspector"]
    r = create_inspection(client, h, item_id(grn), [result(g["A"], 98, "1985.200")], is_final=True)
    no_reason = complete(client, h, r.json()["id"])
    assert no_reason.status_code == 422 and no_reason.json()["field"] == "variance_reason"
    assert "2 crates / 14.800 kg unclassified" in no_reason.text
    upd = client.put(
        f"{API}/quality/inspections/{r.json()['id']}",
        json={"results": [result(g["A"], 98, "1985.200")], "is_final": True, "variance_reason": "2 crates crushed in unloading; scale variance", "version": r.json()["version"]},
        headers=write_headers(h),
    )  # fmt: skip
    assert upd.status_code == 200, upd.text
    done = complete(client, h, r.json()["id"]).json()
    assert (done["unaccounted_crates"], done["unaccounted_kg"]) == (2, "14.800")
    assert done["variance_reason"].startswith("2 crates crushed")


def test_duplicate_completion_creates_no_duplicate_batches(
    client: TestClient, people: dict[str, Any], grn: dict[str, Any], g: dict[str, Any], db: Session
) -> None:
    h = people["inspector"]
    r = create_inspection(client, h, item_id(grn), [result(g["A"], 10, "200")]).json()
    key = str(uuid.uuid4())
    first = complete(client, h, r["id"], key)
    replay = complete(client, h, r["id"], key)
    again = complete(client, h, r["id"])
    assert (
        first.status_code == replay.status_code == 200
        and replay.headers.get("Idempotent-Replay") == "true"
    )
    assert again.status_code == 409 and "already been completed" in again.text
    assert (
        db.scalar(
            select(func.count()).select_from(Batch).where(Batch.inspection_id == uuid.UUID(r["id"]))
        )
        == 1
    )


def test_completed_inspection_is_immutable_and_drafts_cancellable(
    client: TestClient, people: dict[str, Any], grn: dict[str, Any], g: dict[str, Any]
) -> None:
    h = people["inspector"]
    done = inspect_and_complete(client, h, item_id(grn), [result(g["A"], 10, "200")])
    edit = client.put(
        f"{API}/quality/inspections/{done['id']}",
        json={"results": [result(g["A"], 11, "220")], "version": done["version"]},
        headers=write_headers(h),
    )
    assert edit.status_code == 409
    draft = create_inspection(client, h, item_id(grn), [result(g["B"], 5, "100")]).json()
    c = client.post(
        f"{API}/quality/inspections/{draft['id']}/cancel",
        json={"reason": "Entered wrong grade"},
        headers=write_headers(h),
    )
    assert c.status_code == 200 and c.json()["status"] == "CANCELLED"
    assert complete(client, h, draft["id"]).status_code == 409


def test_deactivated_grade_blocks_completion(
    client: TestClient, people: dict[str, Any], grn: dict[str, Any], g: dict[str, Any], db: Session
) -> None:
    r = create_inspection(
        client, people["inspector"], item_id(grn), [result(g["C"], 10, "200")]
    ).json()
    g["C"].is_active = False
    db.commit()
    done = complete(client, people["inspector"], r["id"])
    assert done.status_code == 422 and "inactive" in done.text
    assert (
        db.scalar(
            select(func.count()).select_from(Batch).where(Batch.inspection_id == uuid.UUID(r["id"]))
        )
        == 0
    )


def test_kg_only_product(
    client: TestClient, people: dict[str, Any], world: World, g: dict[str, Any]
) -> None:
    grn = verified_grn(client, people, world, product=world.bulk, kg="500.000")
    bad = create_inspection(client, people["inspector"], item_id(grn), [result(g["A"], 3, "100")])
    assert bad.status_code == 422 and "not tracked in crates" in bad.text
    ok = inspect_and_complete(
        client,
        people["inspector"],
        item_id(grn),
        [result(g["A"], None, "480.000"), result(g["REJECTED"], None, "20.000", "Bruised")],
        is_final=True,
    )
    assert ok["unaccounted_crates"] is None and ok["unaccounted_kg"] == "0.000"


def test_grn_reversal_blocked_once_inspection_started(
    client: TestClient, people: dict[str, Any], grn: dict[str, Any], g: dict[str, Any]
) -> None:
    create_inspection(client, people["inspector"], item_id(grn), [result(g["A"], 10, "200")])
    r = grn_act(client, people["manager"], grn["id"], "reverse", reason="Typo in crates")
    assert r.status_code == 409 and "Quality inspection has started" in r.text


def test_inspection_lifecycle_audited(
    client: TestClient, people: dict[str, Any], grn: dict[str, Any], g: dict[str, Any], db: Session
) -> None:
    done = inspect_and_complete(
        client, people["inspector"], item_id(grn), [result(g["A"], 10, "200")]
    )
    actions = [
        a.action
        for a in db.scalars(
            select(AuditLog).where(AuditLog.entity_id == done["id"]).order_by(AuditLog.id)
        )
    ]
    assert actions == ["CREATE", "COMPLETE"]
    batch_id = done["results"][0]["batch_id"]
    assert db.scalar(select(AuditLog.action).where(AuditLog.entity_id == batch_id)) == "CREATE"
