"""Batches: traceability, codes, shelf-life dates, lookup, barcodes and PDF labels."""

import io
import re
from datetime import date, datetime, timedelta
from typing import Any

import pypdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.identity import Role
from app.models.master import ShelfLifeRule
from tests.conftest import login
from tests.phase3_helpers import grades, inspect_and_complete, result, verified_grn
from tests.procurement_helpers import (
    API,
    World,
    approved_po,
    grn_line,
    make_world,
    po_body,
    receive,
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
def batches(
    client: TestClient, people: dict[str, Any], world: World, db: Session
) -> dict[str, Any]:
    g = grades(db)
    db.add(
        ShelfLifeRule(
            product_id=world.orange.id, grade_id=g["A"].id, duration_value=21, duration_unit="DAYS"
        )
    )
    db.commit()
    grn = verified_grn(client, people, world)
    done = inspect_and_complete(
        client, people["inspector"], grn["lines"][0]["id"],
        [result(g["A"], 60, "1210.000"), result(g["B"], 30, "590.000"), result(g["REJECTED"], 10, "200.000", "Soft rot")],
        is_final=True, harvest_date="2026-11-01", supplier_best_before="2026-12-20",
    )  # fmt: skip
    by_grade = {r["grade"]["code"]: r["batch_id"] for r in done["results"]}
    return {"grn": grn, "inspection": done, "ids": by_grade}


def test_batch_traceability_and_dates(
    client: TestClient, people: dict[str, Any], batches: dict[str, Any], world: World
) -> None:
    b = client.get(f"{API}/batches/{batches['ids']['A']}", headers=people["staff"]).json()
    assert re.fullmatch(rf"{world.warehouse.code}-SRV-\d{{6}}-\d{{4}}", b["batch_code"])
    assert b["supplier"]["id"] == str(world.supplier.id) and b["warehouse"]["id"] == str(
        world.warehouse.id
    )
    assert b["grn"]["grn_number"] == batches["grn"]["grn_number"] and b["grn"]["line_no"] == 1
    assert b["purchase_order"]["po_number"] == batches["grn"]["purchase_order"]["po_number"]
    assert b["purchase_order"]["ordered_crates"] == 100
    assert b["inspection"]["inspection_number"] == batches["inspection"]["inspection_number"]
    assert (b["inspection"]["accepted_crates"], b["inspection"]["rejected_crates"]) == (90, 10)
    assert (b["qty"]["initial_crates"], b["qty"]["initial_kg"], b["qty"]["located_crates"]) == (
        60,
        "1210.000",
        0,
    )
    # Actual supplied dates and the calculated estimate are kept apart.
    d = b["dates"]
    assert d["supplier_best_before"] == "2026-12-20" and d["harvest_date"] == "2026-11-01"
    assert (d["shelf_life_value"], d["shelf_life_unit"]) == (21, "DAYS")
    rec_local = (
        datetime.fromisoformat(batches["grn"]["received_at"]).astimezone(get_settings().tz).date()
    )
    assert date.fromisoformat(d["received_date"]) == rec_local
    assert date.fromisoformat(d["estimated_expiry_date"]) == rec_local + timedelta(days=21)
    # Grade B has no rule: no estimate is invented.
    b2 = client.get(f"{API}/batches/{batches['ids']['B']}", headers=people["staff"]).json()
    assert b2["dates"]["estimated_expiry_date"] is None


def test_separate_batches_per_grade_and_unique_codes(
    client: TestClient, people: dict[str, Any], batches: dict[str, Any]
) -> None:
    listing = client.get(
        f"{API}/batches", params={"grn_id": batches["grn"]["id"]}, headers=people["staff"]
    ).json()
    assert listing["total"] == 3
    codes = [b["batch_code"] for b in listing["items"]]
    assert len(set(codes)) == 3
    assert {b["grade"]["code"]: b["is_quarantine"] for b in listing["items"]} == {
        "A": False,
        "B": False,
        "REJECTED": True,
    }
    quarantine = client.get(
        f"{API}/batches",
        params={"grn_id": batches["grn"]["id"], "quarantine": True},
        headers=people["staff"],
    ).json()
    assert [b["grade"]["code"] for b in quarantine["items"]] == ["REJECTED"]


def test_multiple_batches_from_one_grn_with_two_products(
    client: TestClient, people: dict[str, Any], world: World, db: Session
) -> None:
    g = grades(db)
    body = po_body(world, [
        {"product_id": str(world.orange.id), "ordered_crates": 10, "ordered_kg": "200"},
        {"product_id": str(world.lemon.id), "ordered_crates": 5, "ordered_kg": "80"},
    ])  # fmt: skip
    po = approved_po(client, people["manager"], people["admin"], body)
    grn = receive(
        client,
        people["staff"],
        po,
        [grn_line(po, 0, crates=10, net="200"), grn_line(po, 1, crates=5, net="80")],
        verifier=people["manager"],
    ).json()
    for line in grn["lines"]:
        inspect_and_complete(
            client,
            people["inspector"],
            line["id"],
            [result(g["A"], line["received_crates"], line["net_kg"])],
            is_final=True,
        )
    items = client.get(
        f"{API}/batches", params={"grn_id": grn["id"]}, headers=people["staff"]
    ).json()["items"]
    assert sorted(b["product"]["name"] for b in items) == ["Kinnow Orange", "Lemon"]


def test_lookup_handles_scanner_input_and_invalid_codes(
    client: TestClient,
    people: dict[str, Any],
    batches: dict[str, Any],
    make_user: Any,
    make_warehouse: Any,
) -> None:
    b = client.get(f"{API}/batches/{batches['ids']['A']}", headers=people["staff"]).json()
    scanned = (
        f"  {b['batch_code'].lower()}\r\n"  # keyboard-wedge scanners may add whitespace / Enter
    )
    r = client.get(f"{API}/batches/lookup", params={"code": scanned}, headers=people["staff"])
    assert r.status_code == 200 and r.json()["id"] == b["id"]
    missing = client.get(
        f"{API}/batches/lookup", params={"code": "NOPE-SRV-000000-0000"}, headers=people["staff"]
    )
    assert missing.status_code == 404 and "No batch found" in missing.text
    other = login(client, make_user("WAREHOUSE_STAFF", warehouses=[make_warehouse()]))
    assert (
        client.get(
            f"{API}/batches/lookup", params={"code": b["batch_code"]}, headers=other
        ).status_code
        == 404
    )
    assert client.get(f"{API}/batches/{b['id']}", headers=other).status_code == 404


def test_barcode_svgs(client: TestClient, people: dict[str, Any], batches: dict[str, Any]) -> None:
    for sym in ("qr", "code128"):
        r = client.get(
            f"{API}/batches/{batches['ids']['A']}/barcode.svg",
            params={"symbology": sym},
            headers=people["staff"],
        )
        assert (
            r.status_code == 200
            and r.headers["content-type"].startswith("image/svg+xml")
            and b"<svg" in r.content
        )


def test_label_pdf_content(
    client: TestClient, people: dict[str, Any], batches: dict[str, Any]
) -> None:
    ids = [batches["ids"]["A"], batches["ids"]["REJECTED"]]
    r = client.get(
        f"{API}/batches/labels.pdf",
        params={"ids": ",".join(ids), "copies": 2},
        headers=people["staff"],
    )
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    reader = pypdf.PdfReader(io.BytesIO(r.content))
    assert len(reader.pages) == 4  # 2 batches x 2 copies
    a = client.get(f"{API}/batches/{ids[0]}", headers=people["staff"]).json()
    first = reader.pages[0].extract_text()
    for text in ("InvTrack Industrial", a["batch_code"], "Kinnow Orange", "Grade: Grade A", "Received:",
                 "Supplier best-before: 2026-12-20", "Est. expiry (estimate):", "60 crates / 1210.000 kg"):  # fmt: skip
        assert text in first, text
    quarantine = reader.pages[2].extract_text()
    assert "QUARANTINE - NOT FOR SALE" in quarantine and "Rejected" in quarantine
    # Nothing sensitive is printed.
    assert "@" not in first and "password" not in first.lower()


def test_label_request_validation(
    client: TestClient, people: dict[str, Any], batches: dict[str, Any]
) -> None:
    assert (
        client.get(
            f"{API}/batches/labels.pdf", params={"ids": "not-a-uuid"}, headers=people["staff"]
        ).status_code
        == 422
    )
    too_many = client.get(
        f"{API}/batches/labels.pdf",
        params={"ids": batches["ids"]["A"], "copies": 21},
        headers=people["staff"],
    )
    assert too_many.status_code == 422
    assert (
        client.get(f"{API}/batches/labels.pdf", params={"ids": batches["ids"]["A"]}).status_code
        == 401
    )


def test_batches_need_permission(
    client: TestClient, batches: dict[str, Any], make_user: Any, world: World, db: Session
) -> None:
    no_batch_role = Role(code="NO_BATCHES_ROLE", name="No batch access")
    db.add(no_batch_role)
    db.commit()
    user = make_user("WAREHOUSE_STAFF", warehouses=[world.warehouse])
    user.role = no_batch_role
    db.commit()
    h = login(client, user)
    assert client.get(f"{API}/batches", headers=h).status_code == 403
    assert (
        client.get(f"{API}/batches/{batches['ids']['A']}/barcode.svg", headers=h).status_code == 403
    )
    assert client.get(f"{API}/batches").status_code == 401
