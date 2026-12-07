"""Simplified stock system, Phase 4: product lookup by scanned or typed barcode / product code."""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.gs1 import barcode_variants, compress_upca, expand_upce, gs1_valid
from app.models.identity import Role
from app.models.master import Product
from tests.conftest import login, write_headers
from tests.phase3_helpers import make_locations
from tests.procurement_helpers import make_world
from tests.test_simple_stock_phase2 import _direct_batch

API = "/api/v1"


def ean13(body12: str) -> str:
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body12)))
    return body12 + str((10 - total % 10) % 10)


@pytest.fixture
def env(db: Session, make_user: Any) -> dict[str, Any]:
    w = make_world(db)
    admin = make_user("SUPER_ADMIN", all_warehouses=True)
    tag = uuid.uuid4().hex[:5].upper()
    motor = Product(sku=f"MOT{tag}", name="Industrial Motor", unit="pcs", min_stock_level=10,
                    reorder_qty=20, barcode=ean13(f"590{uuid.uuid4().int % 10**9:09d}"))  # fmt: skip
    belt = Product(sku=f"BLT{tag}", name="Drive Belt", unit="box", barcode=f"Code128-{tag}")
    old = Product(sku=f"OLD{tag}", name="Old Pump", unit="pcs", is_active=False,
                  barcode=ean13(f"591{uuid.uuid4().int % 10**9:09d}"))  # fmt: skip
    db.add_all([motor, belt, old])
    db.commit()
    return {"w": w, "admin": admin, "motor": motor, "belt": belt, "old": old}


def find(client: TestClient, h: dict[str, str], code: str) -> Any:
    return client.get(f"{API}/stock/lookup", params={"code": code}, headers=h)


def test_lookup_by_barcode(client: TestClient, env: dict[str, Any]) -> None:
    h = login(client, env["admin"])
    r = find(client, h, env["motor"].barcode)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["matched_by"] == "barcode"
    assert body["product"]["id"] == str(env["motor"].id)
    assert body["product"]["sku"] == env["motor"].sku
    assert body["product"]["unit"] == "pcs"
    assert body["product"]["min_stock_level"] == 10
    assert body["product"]["reorder_qty"] == 20
    assert body["product"]["is_active"] is True
    assert body["current_stock"] == 0  # never received: zero, not invented
    assert body["available_for_operations"] is True


def test_lookup_by_product_code_ignores_case_and_spaces(
    client: TestClient, env: dict[str, Any]
) -> None:
    h = login(client, env["admin"])
    r = find(client, h, f"  {env['belt'].sku.lower()}  ")
    assert r.status_code == 200, r.text
    assert r.json()["matched_by"] == "code"
    assert r.json()["product"]["id"] == str(env["belt"].id)


def test_code_128_barcode_with_letters_matches_exactly(
    client: TestClient, env: dict[str, Any]
) -> None:
    h = login(client, env["admin"])
    r = find(client, h, env["belt"].barcode)
    assert r.status_code == 200 and r.json()["matched_by"] == "barcode"
    # Barcodes are matched exactly (a different case is a different barcode).
    assert find(client, h, env["belt"].barcode.upper()).status_code == 404


def test_barcode_wins_over_product_code(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    """If one product's barcode equals another's product code, the barcode (what a scanner
    reads) decides, so a scan always opens the same product."""
    other = Product(sku=f"X{uuid.uuid4().hex[:6].upper()}", name="Other", barcode=env["belt"].sku)
    db.add(other)
    db.commit()
    r = find(client, login(client, env["admin"]), env["belt"].sku)
    assert r.json()["product"]["id"] == str(other.id)
    assert r.json()["matched_by"] == "barcode"


def test_current_stock_comes_from_stock_records(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    locs = make_locations(db, env["w"].warehouse)
    for qty in (7, 5):
        _direct_batch(db, product=env["motor"], supplier=env["w"].supplier,
                      wh=env["w"].warehouse, locs=locs, qty=qty, actor=env["admin"])  # fmt: skip
    r = find(client, login(client, env["admin"]), env["motor"].barcode)
    assert r.json()["current_stock"] == 12


def test_stock_respects_warehouse_access(
    client: TestClient, db: Session, env: dict[str, Any], make_user: Any
) -> None:
    locs = make_locations(db, env["w"].warehouse)
    _direct_batch(db, product=env["motor"], supplier=env["w"].supplier, wh=env["w"].warehouse,
                  locs=locs, qty=4, actor=env["admin"])  # fmt: skip
    outsider = make_user("WAREHOUSE_MANAGER", warehouses=[])
    r = find(client, login(client, outsider), env["motor"].barcode)
    assert r.status_code == 200 and r.json()["current_stock"] == 0


def test_unknown_code_is_404_and_creates_nothing(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    before = db.scalar(select(func.count()).select_from(Product))
    r = find(client, login(client, env["admin"]), "4006381333931")
    assert r.status_code == 404
    body = r.json()
    assert body["code"] == "not_found" and body["field"] == "code"
    assert "4006381333931" in body["detail"]
    assert db.scalar(select(func.count()).select_from(Product)) == before


def test_inactive_product_is_found_but_not_available(
    client: TestClient, env: dict[str, Any]
) -> None:
    r = find(client, login(client, env["admin"]), env["old"].barcode)
    assert r.status_code == 200
    assert r.json()["product"]["is_active"] is False
    assert r.json()["available_for_operations"] is False


@pytest.mark.parametrize("code", ["   ", "x" * 65, "ABC\x00DEF", "line\nbreak"])
def test_invalid_codes_rejected(client: TestClient, env: dict[str, Any], code: str) -> None:
    r = find(client, login(client, env["admin"]), code)
    assert r.status_code == 422
    assert r.json()["field"] == "code"


def test_missing_or_too_long_parameter_rejected(client: TestClient, env: dict[str, Any]) -> None:
    h = login(client, env["admin"])
    assert client.get(f"{API}/stock/lookup", headers=h).status_code == 422
    assert find(client, h, "").status_code == 422
    assert find(client, h, "9" * 201).status_code == 422


def test_lookup_requires_login(client: TestClient) -> None:
    assert find(client, {}, "123").status_code == 401


@pytest.mark.parametrize("role", ["WAREHOUSE_STAFF", "QUALITY_INSPECTOR", "SALES_STAFF"])
def test_roles_with_product_access_can_look_up(
    client: TestClient, env: dict[str, Any], make_user: Any, role: str
) -> None:
    r = find(client, login(client, make_user(role)), env["motor"].sku)
    assert r.status_code == 200


def test_lookup_needs_products_permission(
    client: TestClient, db: Session, env: dict[str, Any], make_user: Any
) -> None:
    no_products = Role(code=f"NOPROD_{uuid.uuid4().hex[:6].upper()}", name="No product access")
    db.add(no_products)
    db.commit()
    user = make_user("WAREHOUSE_STAFF")
    user.role = no_products
    db.commit()
    assert find(client, login(client, user), env["motor"].sku).status_code == 403


def test_lookup_is_read_only(client: TestClient, db: Session, env: dict[str, Any]) -> None:
    h = login(client, env["admin"])
    version = env["motor"].version
    for _ in range(3):  # repeated scans of the same code
        assert find(client, h, env["motor"].barcode).status_code == 200
    db.refresh(env["motor"])
    assert env["motor"].version == version


# ------------------------------------------------------------------ equivalent GS1 forms


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("01234565", ["01234565", "012345000065", "0012345000065"]),  # UPC-E
        ("012345000065", ["012345000065", "0012345000065", "01234565"]),  # UPC-A
        ("0012345000065", ["0012345000065", "012345000065", "01234565"]),  # as EAN-13
        ("036000291452", ["036000291452", "0036000291452"]),  # UPC-A without UPC-E form
        ("4006381333931", ["4006381333931"]),  # EAN-13 not starting with 0
        ("96385074", ["96385074"]),  # EAN-8 (starts with 9: not UPC-E)
        ("ABC-1", ["ABC-1"]),
    ],
)
def test_barcode_variants(code: str, expected: list[str]) -> None:
    assert barcode_variants(code) == expected


@pytest.mark.parametrize("variant", ["0", "1", "2", "3", "4", "5", "9"])
def test_upce_expansion_round_trips(variant: str) -> None:
    upce = "0" + "12345"[:5] + variant + "7"
    upca = expand_upce(upce)
    assert upca is not None and len(upca) == 12
    assert compress_upca(upca) == upce


@pytest.mark.parametrize(
    ("saved", "scanned"),
    [
        ("036000291452", "0036000291452"),  # saved as UPC-A, camera reports EAN-13
        ("01234565", "0012345000065"),  # saved as UPC-E, camera reports the expanded form
        ("0036000291452", "036000291452"),  # saved as EAN-13, UPC-A typed
    ],
)
def test_lookup_matches_equivalent_forms(
    client: TestClient, db: Session, env: dict[str, Any], saved: str, scanned: str
) -> None:
    db.execute(update(Product).where(Product.barcode == saved).values(barcode=None))
    p = Product(sku=f"G{uuid.uuid4().hex[:6].upper()}", name="GS1 item", barcode=saved)
    db.add(p)
    db.commit()
    r = find(client, login(client, env["admin"]), scanned)
    assert r.status_code == 200, r.text
    assert r.json()["product"]["id"] == str(p.id)
    assert r.json()["matched_by"] == "barcode"


def test_exact_barcode_beats_equivalent_form(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    db.execute(
        update(Product)
        .where(Product.barcode.in_(["036000291452", "0036000291452"]))
        .values(barcode=None)
    )
    a = Product(sku=f"A{uuid.uuid4().hex[:6].upper()}", name="UPC-A form", barcode="036000291452")
    b = Product(sku=f"B{uuid.uuid4().hex[:6].upper()}", name="EAN form", barcode="0036000291452")
    db.add_all([a, b])
    db.commit()
    h = login(client, env["admin"])
    assert find(client, h, "036000291452").json()["product"]["id"] == str(a.id)
    assert find(client, h, "0036000291452").json()["product"]["id"] == str(b.id)


# ------------------------------------------------------------------ UPC-E can be saved (bug fix)


@pytest.mark.parametrize(
    ("code", "valid"),
    [
        ("04252614", True),  # UPC-E: check digit comes from its UPC-A form (EAN-8 rule says 0)
        ("04252615", False),
        ("96385074", True),  # EAN-8
        ("96385075", False),
        ("12345678", False),  # neither a valid EAN-8 nor a valid UPC-E
        ("036000291452", True),
        ("4006381333931", True),
        ("4006381333932", False),
    ],
)
def test_gs1_check_digits(code: str, valid: bool) -> None:
    assert gs1_valid(code) is valid


def test_upce_barcode_can_be_saved_and_scanned(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    db.execute(
        update(Product)
        .where(Product.barcode.in_(["04252614", "042100005264", "0042100005264"]))
        .values(barcode=None)
    )
    db.commit()
    h = login(client, env["admin"])
    body = {"sku": f"U{uuid.uuid4().hex[:6].upper()}", "name": "UPC-E item", "barcode": "04252614"}
    r = client.post(f"{API}/products", json=body, headers=write_headers(h))
    assert r.status_code == 201, r.text
    # Camera readers report UPC-E in its expanded 13-digit form.
    found = find(client, h, "0042100005264")
    assert found.status_code == 200 and found.json()["product"]["id"] == r.json()["id"]


# ------------------------------------------------------------------ stock on the details page


def test_product_stock_endpoint(client: TestClient, db: Session, env: dict[str, Any]) -> None:
    h = login(client, env["admin"])
    r = client.get(f"{API}/stock/products/{env['motor'].id}", headers=h)
    assert r.status_code == 200
    assert r.json() == {"product_id": str(env["motor"].id), "current_stock": 0,
                        "available_for_operations": True}  # fmt: skip
    locs = make_locations(db, env["w"].warehouse)
    _direct_batch(db, product=env["motor"], supplier=env["w"].supplier, wh=env["w"].warehouse,
                  locs=locs, qty=9, actor=env["admin"])  # fmt: skip
    assert (
        client.get(f"{API}/stock/products/{env['motor'].id}", headers=h).json()["current_stock"]
        == 9
    )
    old = client.get(f"{API}/stock/products/{env['old'].id}", headers=h).json()
    assert old["available_for_operations"] is False
    assert client.get(f"{API}/stock/products/{uuid.uuid4()}", headers=h).status_code == 404
    assert client.get(f"{API}/stock/products/{env['motor'].id}").status_code == 401
