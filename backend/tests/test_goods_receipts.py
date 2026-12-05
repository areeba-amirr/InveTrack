"""Goods receiving: quantities, weights, variances, over-receipt, lifecycle, boundary."""

import re
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.time import utcnow
from app.models.audit import AuditLog
from app.models.identity import Permission, Role
from app.models.procurement import GoodsReceipt, GoodsReceiptItem, PurchaseOrderItem
from tests.conftest import login, write_headers
from tests.procurement_helpers import (
    API,
    World,
    approved_po,
    create_grn,
    get_po,
    grn_act,
    grn_line,
    make_world,
    po_body,
    receive,
)


@pytest.fixture
def world(db: Session) -> World:
    return make_world(db)


@pytest.fixture
def verifier_only_role(db: Session) -> Role:
    """A custom role that may verify GRNs but NOT authorize over-receipts."""
    codes = [P.PO_READ, P.GRN_READ, P.GRN_VERIFY]
    role = Role(code=f"VERIFIER_{uuid.uuid4().hex[:6].upper()}", name="Verifier only")
    role.permissions = list(
        db.scalars(select(Permission).where(Permission.code.in_([c.value for c in codes])))
    )
    db.add(role)
    db.commit()
    return role


@pytest.fixture
def people(
    client: TestClient, make_user: Any, world: World, verifier_only_role: Role, db: Session
) -> dict[str, Any]:
    verifier = make_user("WAREHOUSE_STAFF", warehouses=[world.warehouse])
    verifier.role = verifier_only_role
    db.commit()
    return {
        "manager": login(client, make_user("WAREHOUSE_MANAGER", warehouses=[world.warehouse])),
        "staff": login(client, make_user("WAREHOUSE_STAFF", warehouses=[world.warehouse])),
        "verifier": login(client, verifier),
        "admin": login(client, make_user("ADMIN", all_warehouses=True)),
    }


@pytest.fixture
def po(client: TestClient, world: World, people: dict[str, Any]) -> dict[str, Any]:
    """Approved PO: line 0 orange 100 crates / 2000 kg; line 1 bulk 500 kg (kg only)."""
    body = po_body(world, [
        {"product_id": str(world.orange.id), "ordered_crates": 100, "ordered_kg": "2000.000"},
        {"product_id": str(world.bulk.id), "ordered_kg": "500.000"},
    ])  # fmt: skip
    return approved_po(client, people["manager"], people["admin"], body)


def lines_of(resp: Any) -> list[dict[str, Any]]:
    return list(resp.json()["lines"])


# ------------------------------------------------------------------ creation & numbering


def test_grn_requires_approved_po_and_permission(
    client: TestClient, world: World, people: dict[str, Any]
) -> None:
    from tests.procurement_helpers import create_po

    draft = create_po(client, people["manager"], po_body(world))
    r = create_grn(client, people["staff"], draft, [grn_line(draft, crates=1, net="10")])
    assert r.status_code == 409
    approved = approved_po(client, people["manager"], people["admin"], po_body(world))
    assert (
        create_grn(
            client, people["verifier"], approved, [grn_line(approved, crates=1, net="10")]
        ).status_code
        == 403
    )
    ok = create_grn(
        client,
        people["staff"],
        approved,
        [grn_line(approved, crates=1, net="10")],
        delivery_reference="DN-7781",
    )
    assert ok.status_code == 201
    g = ok.json()
    assert re.fullmatch(r"GRN-\d{4}-\d{5}", g["grn_number"]) and g["status"] == "DRAFT"
    assert g["supplier"]["id"] == str(world.supplier.id) and g["warehouse"]["id"] == str(
        world.warehouse.id
    )
    assert g["received_by"]["email"] and g["delivery_reference"] == "DN-7781"


def test_draft_grn_shows_live_comparison(
    client: TestClient, po: dict[str, Any], people: dict[str, Any]
) -> None:
    r = create_grn(
        client,
        people["staff"],
        po,
        [grn_line(po, 0, crates=40, net="812.500"), grn_line(po, 1, crates=None, net="120.000")],
    )
    line, bulk = lines_of(r)
    assert line["ordered_crates"] == 100 and line["ordered_kg"] == "2000.000"
    assert line["previously_received_crates"] == 0 and line["remaining_before_crates"] == 100
    assert line["variance_crates"] == -60 and line["variance_kg"] == "-1187.500"
    assert line["over_crates"] == 0 and line["values_frozen"] is False
    assert (
        bulk["ordered_crates"] is None and bulk["variance_crates"] is None
    )  # crates not ordered: no crate variance


# ------------------------------------------------------------------ partial / full / multiple


def test_partial_then_full_receipt_across_multiple_grns(
    client: TestClient, po: dict[str, Any], people: dict[str, Any]
) -> None:
    m = people["manager"]
    r1 = receive(
        client,
        people["staff"],
        po,
        [grn_line(po, 0, crates=40, net="790.000"), grn_line(po, 1, crates=None, net="200.000")],
        verifier=m,
    )
    assert r1.status_code == 200, r1.text
    after1 = get_po(client, m, po["id"])
    assert after1["status"] == "PARTIALLY_RECEIVED"
    l0, l1 = after1["lines"]
    assert (l0["received_crates"], l0["received_kg"]) == (40, "790.000")
    assert (l0["remaining_crates"], l0["remaining_kg"]) == (60, "1210.000")
    assert l1["remaining_kg"] == "300.000"
    # Original ordered quantities are preserved.
    assert (l0["ordered_crates"], l0["ordered_kg"]) == (100, "2000.000")

    r2 = receive(
        client, people["staff"], po, [grn_line(po, 0, crates=35, net="701.250")], verifier=m
    )
    assert r2.status_code == 200
    v2 = lines_of(r2)[0]
    assert (
        v2["previously_received_crates"] == 40
        and v2["remaining_before_crates"] == 60
        and v2["values_frozen"] is True
    )
    assert get_po(client, m, po["id"])["status"] == "PARTIALLY_RECEIVED"

    r3 = receive(
        client,
        people["staff"],
        po,
        [grn_line(po, 0, crates=25, net="508.750"), grn_line(po, 1, crates=None, net="300.000")],
        verifier=m,
    )
    assert r3.status_code == 200, r3.text
    final = get_po(client, m, po["id"])
    assert final["status"] == "FULLY_RECEIVED"
    assert (
        final["totals"]["received_crates"] == 100 and final["totals"]["received_kg"] == "2500.000"
    )
    assert [g["status"] for g in final["receipts"]] == ["VERIFIED"] * 3


def test_kg_only_line_completes_on_weight(
    client: TestClient, world: World, people: dict[str, Any]
) -> None:
    body = po_body(world, [{"product_id": str(world.bulk.id), "ordered_kg": "100"}])
    po = approved_po(client, people["manager"], people["admin"], body)
    r = receive(
        client,
        people["staff"],
        po,
        [grn_line(po, crates=None, net="100.000")],
        verifier=people["manager"],
    )
    assert r.status_code == 200
    assert get_po(client, people["manager"], po["id"])["status"] == "FULLY_RECEIVED"


def test_received_totals_equal_sum_of_verified_lines(
    client: TestClient, po: dict[str, Any], people: dict[str, Any], db: Session
) -> None:
    m = people["manager"]
    receive(client, people["staff"], po, [grn_line(po, 0, crates=10, net="201.111")], verifier=m)
    receive(client, people["staff"], po, [grn_line(po, 0, crates=7, net="140.222")], verifier=m)
    cancelled = create_grn(
        client, people["staff"], po, [grn_line(po, 0, crates=50, net="999")]
    ).json()
    grn_act(client, people["staff"], cancelled["id"], "cancel", reason="Entered twice")
    poi = db.get(PurchaseOrderItem, uuid.UUID(po["lines"][0]["id"]))
    assert poi is not None
    db.refresh(poi)
    verified_sum = db.execute(
        select(func.sum(GoodsReceiptItem.received_crates), func.sum(GoodsReceiptItem.net_kg))
        .join(GoodsReceipt, GoodsReceipt.id == GoodsReceiptItem.grn_id)
        .where(GoodsReceiptItem.po_item_id == poi.id, GoodsReceipt.status == "VERIFIED")
    ).one()
    assert (
        (poi.received_crates, poi.received_kg)
        == (verified_sum[0], verified_sum[1])
        == (17, Decimal("341.333"))
    )


# ------------------------------------------------------------------ weights


def test_gross_minus_tare_is_computed_and_measured_values_kept(
    client: TestClient, po: dict[str, Any], people: dict[str, Any]
) -> None:
    r = create_grn(
        client,
        people["staff"],
        po,
        [grn_line(po, 0, crates=20, method="GROSS_TARE", gross="452.300", tare="37.000")],
    )
    assert r.status_code == 201, r.text
    ln = lines_of(r)[0]
    assert (ln["gross_kg"], ln["tare_kg"], ln["net_kg"], ln["weight_method"]) == (
        "452.300",
        "37.000",
        "415.300",
        "GROSS_TARE",
    )


def test_direct_net_weight_is_not_given_invented_gross_or_tare(
    client: TestClient, po: dict[str, Any], people: dict[str, Any]
) -> None:
    ln = lines_of(
        create_grn(client, people["staff"], po, [grn_line(po, 0, crates=20, net="415.300")])
    )[0]
    assert (
        ln["weight_method"] == "NET"
        and ln["gross_kg"] is None
        and ln["tare_kg"] is None
        and ln["net_kg"] == "415.300"
    )


@pytest.mark.parametrize(
    ("line", "fragment"),
    [
        ({"method": "GROSS_TARE", "gross": "30", "tare": "40"}, "cannot exceed gross"),
        ({"method": "GROSS_TARE", "gross": "30"}, "both the measured gross and tare"),
        ({"method": "GROSS_TARE", "gross": "30", "tare": "5", "net": "26"}, "gross minus tare"),
        ({"method": "NET", "net": "20", "gross": "25"}, "leave gross and tare empty"),
        ({"method": "NET"}, "Enter the net weight"),
        ({"method": "NET", "net": "-1"}, "greater than or equal to 0"),
        ({"method": None, "net": "10"}, "how the weight was measured"),
        ({"method": "NET", "net": "0", "crates": 0}, "greater than zero"),
        ({"method": "NET", "net": "10", "crates": 2, "damaged_crates": 3}, "Damaged crates"),
        ({"method": "NET", "net": "10", "crates": 2, "damaged_kg": "11"}, "Damaged weight"),
    ],
)
def test_weight_and_tare_validation(
    client: TestClient,
    po: dict[str, Any],
    people: dict[str, Any],
    line: dict[str, Any],
    fragment: str,
) -> None:
    extra = {k: line[k] for k in ("damaged_crates", "damaged_kg") if k in line}
    body = grn_line(
        po,
        0,
        crates=line.get("crates", 5),
        method=line["method"],
        net=line.get("net"),
        gross=line.get("gross"),
        tare=line.get("tare"),
        **extra,
    )
    r = create_grn(client, people["staff"], po, [body])
    assert r.status_code == 422, r.text
    assert fragment in r.text


def test_unit_rules_follow_product_tracking(
    client: TestClient, po: dict[str, Any], people: dict[str, Any]
) -> None:
    h = people["staff"]
    r = create_grn(
        client, h, po, [grn_line(po, 1, crates=3, net="10")]
    )  # bulk product has no crates
    assert r.status_code == 422 and "not tracked in crates" in r.text
    r = create_grn(
        client, h, po, [grn_line(po, 0, crates=None, net="10")]
    )  # orange needs a crate count
    assert r.status_code == 422 and "number of crates" in r.text
    r = create_grn(client, h, po, [grn_line(po, 0, crates=5, method=None)])  # orange needs a weight
    assert r.status_code == 422 and "received weight" in r.text


def test_variable_crate_weights_are_never_assumed(
    client: TestClient, world: World, people: dict[str, Any]
) -> None:
    body = po_body(world, [
        {"product_id": str(world.orange.id), "ordered_crates": 20, "ordered_kg": "400"},
        {"product_id": str(world.lemon.id), "ordered_crates": 20, "ordered_kg": "400"},
    ])  # fmt: skip
    po = approved_po(client, people["manager"], people["admin"], body)
    r = create_grn(client, people["staff"], po, [
        grn_line(po, 0, crates=10, method="GROSS_TARE", gross="191.900", tare="18.500", crate_type_id=str(world.plastic.id)),
        grn_line(po, 1, crates=10, method="GROSS_TARE", gross="226.150", tare="24.000", crate_type_id=str(world.wooden.id)),
    ])  # fmt: skip
    a, b = lines_of(r)
    # Same crate count, different measured weights and tares: kg is never derived from crates.
    assert (a["received_crates"], b["received_crates"]) == (10, 10)
    assert (a["net_kg"], b["net_kg"]) == ("173.400", "202.150")
    # Measured tare is kept even though it differs from the crate type's reference tare.
    assert a["tare_kg"] == "18.500" and a["crate_type"]["tare_weight_kg"] == "1.850"


def test_received_at_validation(
    client: TestClient, po: dict[str, Any], people: dict[str, Any]
) -> None:
    future = (utcnow() + timedelta(hours=2)).isoformat()
    r = create_grn(
        client, people["staff"], po, [grn_line(po, 0, crates=1, net="10")], received_at=future
    )
    assert r.status_code == 422 and "future" in r.text
    past = "2020-01-01T08:00:00+00:00"
    r = create_grn(
        client, people["staff"], po, [grn_line(po, 0, crates=1, net="10")], received_at=past
    )
    assert r.status_code == 422 and "before the order date" in r.text


# ------------------------------------------------------------------ over / short receipts


def test_short_receipt_needs_no_approval(
    client: TestClient, po: dict[str, Any], people: dict[str, Any]
) -> None:
    r = receive(
        client,
        people["staff"],
        po,
        [grn_line(po, 0, crates=30, net="590")],
        verifier=people["verifier"],
    )
    assert r.status_code == 200
    assert r.json()["has_over_receipt"] is False and lines_of(r)[0]["variance_crates"] == -70


def test_over_receipt_requires_authorization_and_reason(
    client: TestClient, po: dict[str, Any], people: dict[str, Any], db: Session
) -> None:
    g = create_grn(
        client, people["staff"], po, [grn_line(po, 0, crates=105, net="2050.000")]
    ).json()
    assert g["has_over_receipt"] is True and g["lines"][0]["over_crates"] == 5
    grn_act(client, people["staff"], g["id"], "submit")
    denied = grn_act(client, people["verifier"], g["id"], "verify")
    assert denied.status_code == 403 and "over-receipt authorization" in denied.text
    no_reason = grn_act(client, people["manager"], g["id"], "verify")
    assert no_reason.status_code == 422 and no_reason.json()["field"] == "over_receipt_reason"
    ok = grn_act(
        client,
        people["manager"],
        g["id"],
        "verify",
        over_receipt_reason="Supplier sent extra; accepted at same price",
    )
    assert ok.status_code == 200, ok.text
    v = ok.json()
    assert v["over_receipt_reason"].startswith("Supplier sent extra")
    assert v["over_receipt_approved_by"]["email"] and v["over_receipt_approved_at"]
    assert (v["lines"][0]["over_crates"], v["lines"][0]["over_kg"]) == (5, "50.000")
    pol = get_po(client, people["manager"], po["id"])["lines"][0]
    assert (pol["ordered_crates"], pol["received_crates"], pol["over_received_crates"]) == (
        100,
        105,
        5,
    )  # order untouched
    actions = [a.action for a in db.scalars(select(AuditLog).where(AuditLog.entity_id == g["id"]))]
    assert "OVER_RECEIPT_APPROVED" in actions


def test_fully_received_po_needs_exception_to_receive_more(
    client: TestClient, world: World, people: dict[str, Any]
) -> None:
    po = approved_po(
        client,
        people["manager"],
        people["admin"],
        po_body(
            world, [{"product_id": str(world.orange.id), "ordered_crates": 10, "ordered_kg": "200"}]
        ),
    )
    assert (
        receive(
            client,
            people["staff"],
            po,
            [grn_line(po, crates=10, net="200")],
            verifier=people["manager"],
        ).status_code
        == 200
    )
    r = create_grn(client, people["staff"], po, [grn_line(po, crates=2, net="40")])
    assert r.status_code == 403 and "fully received" in r.text
    extra = create_grn(client, people["manager"], po, [grn_line(po, crates=2, net="40")])
    assert extra.status_code == 201  # authorized user may record the exception…
    grn_act(client, people["manager"], extra.json()["id"], "submit")
    assert (
        grn_act(client, people["manager"], extra.json()["id"], "verify").status_code == 422
    )  # …with a reason


# ------------------------------------------------------------------ lifecycle


def test_submitted_grn_is_frozen_until_returned(
    client: TestClient, po: dict[str, Any], people: dict[str, Any]
) -> None:
    g = create_grn(client, people["staff"], po, [grn_line(po, 0, crates=10, net="200")]).json()
    grn_act(client, people["staff"], g["id"], "submit")
    edit = {"lines": [grn_line(po, 0, crates=11, net="220")], "version": g["version"] + 1}
    assert (
        client.put(
            f"{API}/goods-receipts/{g['id']}", json=edit, headers=write_headers(people["staff"])
        ).status_code
        == 409
    )
    assert (
        grn_act(client, people["staff"], g["id"], "return", reason="Recount").status_code == 403
    )  # needs verify perm
    back = grn_act(
        client, people["verifier"], g["id"], "return", reason="Crate count disputed, recount"
    )
    assert (
        back.status_code == 200
        and back.json()["status"] == "DRAFT"
        and back.json()["return_reason"]
    )
    r = client.put(
        f"{API}/goods-receipts/{g['id']}",
        json={**edit, "version": back.json()["version"]},
        headers=write_headers(people["staff"]),
    )
    assert r.status_code == 200 and r.json()["lines"][0]["received_crates"] == 11


def test_duplicate_verification_is_prevented(
    client: TestClient, po: dict[str, Any], people: dict[str, Any]
) -> None:
    g = create_grn(client, people["staff"], po, [grn_line(po, 0, crates=10, net="200")]).json()
    grn_act(client, people["staff"], g["id"], "submit")
    key = str(uuid.uuid4())
    first = grn_act(client, people["manager"], g["id"], "verify", key=key)
    replay = grn_act(client, people["manager"], g["id"], "verify", key=key)
    assert (
        first.status_code == replay.status_code == 200
        and replay.headers.get("Idempotent-Replay") == "true"
    )
    again = grn_act(
        client, people["manager"], g["id"], "verify"
    )  # new key: a genuine second attempt
    assert again.status_code == 409 and "already been verified" in again.text
    assert (
        get_po(client, people["manager"], po["id"])["lines"][0]["received_crates"] == 10
    )  # counted once


def test_cancelled_grn_does_not_count(
    client: TestClient, po: dict[str, Any], people: dict[str, Any]
) -> None:
    g = create_grn(client, people["staff"], po, [grn_line(po, 0, crates=10, net="200")]).json()
    grn_act(client, people["staff"], g["id"], "submit")
    assert grn_act(client, people["staff"], g["id"], "cancel").status_code == 422  # reason required
    c = grn_act(client, people["staff"], g["id"], "cancel", reason="Wrong supplier delivery")
    assert c.status_code == 200 and c.json()["status"] == "CANCELLED"
    assert grn_act(client, people["manager"], g["id"], "verify").status_code == 409
    pol = get_po(client, people["manager"], po["id"])
    assert pol["status"] == "APPROVED" and pol["lines"][0]["received_crates"] == 0


def test_verified_grn_is_corrected_by_reversal_and_new_grn(
    client: TestClient, po: dict[str, Any], people: dict[str, Any], db: Session
) -> None:
    m = people["manager"]
    v = receive(
        client, people["staff"], po, [grn_line(po, 0, crates=40, net="800")], verifier=m
    ).json()
    cancel = grn_act(client, people["staff"], v["id"], "cancel", reason="x" * 5)
    assert cancel.status_code == 409 and "Reverse it instead" in cancel.text
    assert (
        client.put(
            f"{API}/goods-receipts/{v['id']}",
            json={"lines": [grn_line(po, 0, crates=4, net="80")], "version": v["version"]},
            headers=write_headers(people["staff"]),
        ).status_code
        == 409
    )
    assert grn_act(client, people["staff"], v["id"], "reverse", reason="Typo").status_code == 403
    rev = grn_act(client, m, v["id"], "reverse", reason="Crates keyed as 40 instead of 4")
    assert rev.status_code == 200, rev.text
    r = rev.json()
    assert (
        r["status"] == "CANCELLED"
        and r["reversed_at"]
        and r["cancel_reason"].startswith("Crates keyed")
    )
    assert r["lines"][0]["values_frozen"] is True  # historical comparison preserved
    after = get_po(client, m, po["id"])
    assert after["status"] == "APPROVED" and after["lines"][0]["received_crates"] == 0
    # Correction GRN references the reversed one.
    bad = create_grn(
        client,
        people["staff"],
        po,
        [grn_line(po, 0, crates=4, net="80")],
        corrects_grn_id=str(uuid.uuid4()),
    )
    assert bad.status_code == 422
    fixed = create_grn(
        client, people["staff"], po, [grn_line(po, 0, crates=4, net="80")], corrects_grn_id=v["id"]
    )
    assert fixed.status_code == 201 and fixed.json()["corrects_grn_id"] == v["id"]
    assert "REVERSE" in [
        a.action for a in db.scalars(select(AuditLog).where(AuditLog.entity_id == v["id"]))
    ]


def test_verification_on_cancelled_po_is_refused(
    client: TestClient, po: dict[str, Any], people: dict[str, Any]
) -> None:
    receive(
        client,
        people["staff"],
        po,
        [grn_line(po, 0, crates=10, net="200")],
        verifier=people["manager"],
    )
    cancel = client.post(
        f"{API}/purchase-orders/{po['id']}/cancel",
        json={"reason": "Supplier cannot deliver the rest"},
        headers=write_headers(people["admin"]),
    )
    assert cancel.status_code == 200 and cancel.json()["status"] == "CANCELLED"
    assert cancel.json()["lines"][0]["received_crates"] == 10  # received goods remain on record
    assert (
        create_grn(client, people["staff"], po, [grn_line(po, 0, crates=1, net="20")]).status_code
        == 409
    )


def test_grn_scope_and_listing(
    client: TestClient,
    po: dict[str, Any],
    people: dict[str, Any],
    make_user: Any,
    make_warehouse: Any,
) -> None:
    g = create_grn(
        client,
        people["staff"],
        po,
        [grn_line(po, 0, crates=10, net="200")],
        delivery_reference="DN-SCOPE-1",
    ).json()
    listing = client.get(
        f"{API}/goods-receipts", params={"q": "DN-SCOPE-1"}, headers=people["staff"]
    ).json()
    assert [i["id"] for i in listing["items"]] == [g["id"]]
    assert (
        client.get(
            f"{API}/goods-receipts",
            params={"status": "SUBMITTED", "po_id": po["id"]},
            headers=people["staff"],
        ).json()["total"]
        == 0
    )
    other = login(client, make_user("WAREHOUSE_MANAGER", warehouses=[make_warehouse()]))
    assert client.get(f"{API}/goods-receipts/{g['id']}", headers=other).status_code == 404
    assert create_grn(client, other, po, [grn_line(po, 0, crates=1, net="1")]).status_code == 404
    rec = client.get(
        f"{API}/purchase-orders/receivable", params={"q": po["po_number"]}, headers=people["staff"]
    ).json()
    assert [p["id"] for p in rec] == [po["id"]]


def test_grn_lifecycle_audited(
    client: TestClient, po: dict[str, Any], people: dict[str, Any], db: Session
) -> None:
    g = create_grn(client, people["staff"], po, [grn_line(po, 0, crates=10, net="200")]).json()
    grn_act(client, people["staff"], g["id"], "submit")
    grn_act(client, people["verifier"], g["id"], "return", reason="Recount crates")
    grn_act(client, people["staff"], g["id"], "submit")
    grn_act(client, people["manager"], g["id"], "verify")
    logs = list(
        db.scalars(select(AuditLog).where(AuditLog.entity_id == g["id"]).order_by(AuditLog.id))
    )
    assert [log.action for log in logs] == ["CREATE", "SUBMIT", "RETURN", "SUBMIT", "VERIFY"]
    po_logs = [
        log.after
        for log in db.scalars(
            select(AuditLog).where(AuditLog.entity_id == po["id"], AuditLog.action == "UPDATE")
        )
    ]
    assert any(a and a.get("status") == "PARTIALLY_RECEIVED" for a in po_logs)


# ------------------------------------------------------------------ inventory boundary


def test_verification_writes_no_inventory(
    client: TestClient, po: dict[str, Any], people: dict[str, Any], db: Session
) -> None:
    """Phase 2 boundary: verifying a GRN may only touch procurement, audit and idempotency
    tables. No batches, balances, movements or location assignments may be written."""
    g = create_grn(client, people["staff"], po, [grn_line(po, 0, crates=10, net="200")]).json()
    grn_act(client, people["staff"], g["id"], "submit")

    written: set[str] = set()
    pattern = re.compile(r"^\s*(?:INSERT INTO|UPDATE|DELETE FROM)\s+(?:invtrack\.)?(\w+)", re.I)

    def capture(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        m = pattern.match(statement)
        if m:
            written.add(m.group(1))

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        assert grn_act(client, people["manager"], g["id"], "verify").status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    allowed = {
        "goods_receipts",
        "goods_receipt_items",
        "purchase_orders",
        "purchase_order_items",
        "audit_logs",
        "idempotency_records",
    }
    assert written and written <= allowed, written
    # Phase 3 added inventory tables; verification must still never write to them.
    assert not {t for t in written if re.search(r"inventory|batch|putaway|inspection", t)}
