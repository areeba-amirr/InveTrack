"""Simplified stock system, Phase 3: products, dealers (suppliers) and dealer prices."""

import uuid
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.audit import AuditLog
from app.models.master import Product, SupplierPrice
from tests.conftest import write_headers

API = "/api/v1"


def tag() -> str:
    return uuid.uuid4().hex[:6].upper()


def ean13(body12: str) -> str:
    """Append the GS1 check digit to 12 digits."""
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body12)))
    return body12 + str((10 - total % 10) % 10)


@pytest.fixture
def admin(as_role: Any) -> dict[str, str]:
    return dict(as_role("SUPER_ADMIN", all_warehouses=True))


def post(client: TestClient, h: dict[str, str], path: str, body: dict[str, Any], key: str | None = None) -> Any:  # fmt: skip
    return client.post(f"{API}{path}", json=body, headers=write_headers(h, key))


def patch(client: TestClient, h: dict[str, str], path: str, body: dict[str, Any]) -> Any:
    return client.patch(f"{API}{path}", json=body, headers=write_headers(h))


def new_product(client: TestClient, h: dict[str, str], **kw: Any) -> dict[str, Any]:
    body = {"sku": f"P{tag()}", "name": "Industrial Motor", "track_crates": True,
            "track_weight": False, **kw}  # fmt: skip
    r = post(client, h, "/products", body)
    assert r.status_code == 201, r.text
    return dict(r.json())


def new_dealer(client: TestClient, h: dict[str, str], **kw: Any) -> dict[str, Any]:
    r = post(client, h, "/suppliers", {"code": f"D{tag()}", "name": f"Dealer {tag()}", **kw})
    assert r.status_code == 201, r.text
    return dict(r.json())


def price(client: TestClient, h: dict[str, str], dealer: dict[str, Any], product: dict[str, Any],
          amount: str, key: str | None = None) -> Any:  # fmt: skip
    return post(client, h, "/supplier-prices",
                {"supplier_id": dealer["id"], "product_id": product["id"], "unit_price": amount},
                key)  # fmt: skip


def current(client: TestClient, h: dict[str, str], **params: str) -> list[dict[str, Any]]:
    r = client.get(f"{API}/supplier-prices/current", params=params, headers=h)
    assert r.status_code == 200, r.text
    return list(r.json())


# ------------------------------------------------------------------------------- products


def test_create_product_with_stock_fields(client: TestClient, admin: dict[str, str]) -> None:
    code = ean13(f"590{uuid.uuid4().int % 10**9:09d}")
    p = new_product(client, admin, barcode=code, unit=" Box ", min_stock_level=10, reorder_qty=25,
                    description="  Heavy duty  ")  # fmt: skip
    assert (p["barcode"], p["unit"], p["min_stock_level"], p["reorder_qty"]) == (
        code,
        "box",
        10,
        25,
    )
    assert p["description"] == "Heavy duty" and p["is_active"] is True
    got = client.get(f"{API}/products/{p['id']}", headers=admin).json()
    assert got["barcode"] == code and got["unit"] == "box"


def test_product_defaults(client: TestClient, admin: dict[str, str]) -> None:
    p = new_product(client, admin)
    assert (p["barcode"], p["unit"], p["min_stock_level"], p["reorder_qty"]) == (None, "pcs", 0, 1)


def test_edit_product_and_remove_barcode(client: TestClient, admin: dict[str, str], db: Session) -> None:  # fmt: skip
    p = new_product(client, admin, barcode=f"CODE128-{tag()}")
    r = patch(client, admin, f"/products/{p['id']}",
              {"name": "Motor 5HP", "unit": "pcs", "min_stock_level": 4, "reorder_qty": 8,
               "version": p["version"]})  # fmt: skip
    assert r.status_code == 200, r.text
    p = r.json()
    assert (p["name"], p["min_stock_level"], p["reorder_qty"]) == ("Motor 5HP", 4, 8)
    r = patch(client, admin, f"/products/{p['id']}", {"barcode": None, "version": p["version"]})
    assert r.status_code == 200 and r.json()["barcode"] is None
    assert db.get(Product, uuid.UUID(p["id"])).barcode is None  # type: ignore[union-attr]


def test_deactivate_and_reactivate_product(client: TestClient, admin: dict[str, str]) -> None:
    p = new_product(client, admin)
    r = patch(client, admin, f"/products/{p['id']}", {"is_active": False, "version": p["version"]})
    assert r.status_code == 200 and r.json()["is_active"] is False
    r = patch(client, admin, f"/products/{p['id']}", {"is_active": True, "version": r.json()["version"]})  # fmt: skip
    assert r.status_code == 200 and r.json()["is_active"] is True


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("min_stock_level", -1),
        ("reorder_qty", 0),
        ("unit", ""),
        ("unit", "1box"),
        ("barcode", "has space"),
        ("barcode", "5901234123458"),  # EAN-13 with a wrong check digit (correct: ...457)
        ("barcode", "12345678"),  # EAN-8 with a wrong check digit (correct: ...0)
        ("name", ""),
        ("sku", "bad code!"),
    ],
)
def test_product_validation(client: TestClient, admin: dict[str, str], field: str, value: Any) -> None:  # fmt: skip
    body = {"sku": f"P{tag()}", "name": "X", field: value}
    r = post(client, admin, "/products", body)
    assert r.status_code == 422, r.text


def test_valid_barcode_formats(client: TestClient, admin: dict[str, str]) -> None:
    # EAN-13, EAN-8, UPC-A (correct check digits) and a Code 128 style alphanumeric code.
    for code in ("5901234123457", "96385074", "036000291452", f"ABC-{tag()}/7"):
        assert new_product(client, admin, barcode=code)["barcode"] == code


def test_duplicate_product_code_and_barcode(client: TestClient, admin: dict[str, str]) -> None:
    code = ean13(f"400{uuid.uuid4().int % 10**9:09d}")
    p = new_product(client, admin, barcode=code)
    r = post(client, admin, "/products", {"sku": p["sku"], "name": "Copy"})
    assert r.status_code == 409 and r.json()["field"] == "sku", r.text
    assert "product code" in r.json()["detail"]
    r = post(client, admin, "/products", {"sku": f"P{tag()}", "name": "Copy", "barcode": code})
    assert r.status_code == 409 and r.json()["field"] == "barcode", r.text
    # Editing another product to the same barcode is refused too.
    other = new_product(client, admin)
    r = patch(client, admin, f"/products/{other['id']}", {"barcode": code, "version": other["version"]})  # fmt: skip
    assert r.status_code == 409 and r.json()["field"] == "barcode"


def test_search_by_name_code_and_barcode(client: TestClient, admin: dict[str, str]) -> None:
    code = f"SRCH{tag()}"
    p = new_product(client, admin, name=f"Gearbox {code}", barcode=f"BC{code}")
    for q in (f"gearbox {code.lower()}", p["sku"], f"BC{code}"):
        items = client.get(f"{API}/products", params={"q": q}, headers=admin).json()["items"]
        assert [i["id"] for i in items] == [p["id"]], q


def test_product_permissions(client: TestClient, as_role: Any) -> None:
    staff = as_role("WAREHOUSE_STAFF")  # products.read only
    assert client.get(f"{API}/products", headers=staff).status_code == 200
    assert post(client, staff, "/products", {"sku": f"P{tag()}", "name": "X"}).status_code == 403
    anonymous = {"Idempotency-Key": str(uuid.uuid4())}
    assert client.post(f"{API}/products", json={}, headers=anonymous).status_code == 401


# -------------------------------------------------------------------------------- dealers


def test_dealer_create_edit_deactivate(client: TestClient, admin: dict[str, str]) -> None:
    d = new_dealer(client, admin, contact_person="Ali Khan", phone="+92 300 1234567",
                   email="Sales@Dealer.PK", address="Karachi")  # fmt: skip
    assert d["email"] == "sales@dealer.pk" and d["contact_person"] == "Ali Khan"
    r = patch(client, admin, f"/suppliers/{d['id']}", {"phone": "021-111-222", "version": d["version"]})  # fmt: skip
    assert r.status_code == 200 and r.json()["phone"] == "021-111-222"
    r = patch(client, admin, f"/suppliers/{d['id']}", {"is_active": False, "version": r.json()["version"]})  # fmt: skip
    assert r.status_code == 200 and r.json()["is_active"] is False


def test_dealer_validation_and_duplicates(client: TestClient, admin: dict[str, str]) -> None:
    d = new_dealer(client, admin)
    r = post(client, admin, "/suppliers", {"code": d["code"], "name": "Copy"})
    assert r.status_code == 409 and r.json()["field"] == "code"
    assert "dealer" in r.json()["detail"]
    for bad in ({"email": "not-an-email"}, {"phone": "abc"}, {"name": ""}):
        r = post(client, admin, "/suppliers", {"code": f"D{tag()}", "name": "Ok", **bad})
        assert r.status_code == 422, bad


# -------------------------------------------------------------------------- dealer prices


def test_price_history_is_preserved(client: TestClient, admin: dict[str, str], db: Session) -> None:
    p, a = new_product(client, admin), new_dealer(client, admin)
    for amount in ("5000", "5000.00", "5500.50"):
        r = price(client, admin, a, p, amount)
        assert r.status_code == 201, r.text
    rows = db.scalars(
        select(SupplierPrice).where(SupplierPrice.product_id == uuid.UUID(p["id"]))
    ).all()
    assert sorted(r.unit_price for r in rows) == [
        Decimal("5000"),
        Decimal("5000"),
        Decimal("5500.50"),
    ]
    hist = client.get(
        f"{API}/supplier-prices", params={"product_id": p["id"]}, headers=admin
    ).json()
    assert hist["total"] == 3
    assert [i["unit_price"] for i in hist["items"]] == [
        "5500.50",
        "5000.00",
        "5000.00",
    ]  # newest first
    assert hist["items"][0]["recorded_by_name"]
    (cur,) = current(client, admin, product_id=p["id"])
    assert (cur["unit_price"], cur["previous_price"], cur["change"], cur["price_count"]) == (
        "5500.50", "5000.00", "500.50", 3)  # fmt: skip


def test_compare_dealers_for_a_product(client: TestClient, admin: dict[str, str]) -> None:
    p = new_product(client, admin)
    a, b, c = (new_dealer(client, admin, name=n) for n in ("Dealer A", "Dealer B", "Dealer C"))
    for d, amount in ((a, "5000"), (a, "5500"), (b, "4700"), (c, "5200")):
        assert price(client, admin, d, p, amount).status_code == 201
    rows = current(client, admin, product_id=p["id"])
    assert [r["supplier"]["name"] for r in rows] == [
        "Dealer B",
        "Dealer C",
        "Dealer A",
    ]  # cheapest first
    by = {r["supplier"]["name"]: r for r in rows}
    assert by["Dealer B"]["is_lowest"] is True and by["Dealer B"]["above_lowest"] == "0.00"
    assert by["Dealer A"]["is_lowest"] is False and by["Dealer A"]["above_lowest"] == "800.00"
    assert by["Dealer A"]["previous_price"] == "5000.00"
    assert by["Dealer C"]["previous_price"] is None and by["Dealer C"]["change"] is None


def test_dealer_view_lists_its_products_compared_with_others(
    client: TestClient, admin: dict[str, str]
) -> None:
    p1, p2, p3 = (new_product(client, admin, name=n) for n in ("Alpha", "Beta", "Gamma"))
    a, b = new_dealer(client, admin), new_dealer(client, admin)
    price(client, admin, a, p1, "100")
    price(client, admin, b, p1, "90")
    price(client, admin, a, p2, "50")
    price(client, admin, b, p3, "10")
    rows = current(client, admin, supplier_id=a["id"])
    assert [(r["product"]["name"], r["is_lowest"], r["above_lowest"]) for r in rows] == [
        ("Alpha", False, "10.00"), ("Beta", True, "0.00")]  # fmt: skip


def test_inactive_dealer_is_never_the_lowest(client: TestClient, admin: dict[str, str]) -> None:
    p, cheap, normal = (
        new_product(client, admin),
        new_dealer(client, admin),
        new_dealer(client, admin),
    )
    price(client, admin, cheap, p, "10")
    price(client, admin, normal, p, "20")
    patch(client, admin, f"/suppliers/{cheap['id']}", {"is_active": False, "version": cheap["version"]})  # fmt: skip
    rows = {r["supplier"]["id"]: r for r in current(client, admin, product_id=p["id"])}
    assert rows[normal["id"]]["is_lowest"] is True
    assert rows[cheap["id"]]["is_lowest"] is False and rows[cheap["id"]]["supplier"]["is_active"] is False  # fmt: skip
    # ...and no new price can be recorded for it until it is reactivated.
    r = price(client, admin, cheap, p, "9")
    assert r.status_code == 422 and r.json()["field"] == "supplier_id"


@pytest.mark.parametrize("amount", ["0", "-5", "10.555", "abc", "1000000000000.00"])
def test_invalid_prices_rejected(client: TestClient, admin: dict[str, str], amount: str) -> None:
    p, d = new_product(client, admin), new_dealer(client, admin)
    assert price(client, admin, d, p, amount).status_code == 422


def test_price_needs_existing_active_product(client: TestClient, admin: dict[str, str]) -> None:
    p, d = new_product(client, admin), new_dealer(client, admin)
    r = post(client, admin, "/supplier-prices",
             {"supplier_id": d["id"], "product_id": str(uuid.uuid4()), "unit_price": "1"})  # fmt: skip
    assert r.status_code == 422 and r.json()["field"] == "product_id"
    patch(client, admin, f"/products/{p['id']}", {"is_active": False, "version": p["version"]})
    r = price(client, admin, d, p, "1")
    assert r.status_code == 422 and r.json()["field"] == "product_id"


def test_price_retry_with_same_key_saves_once(client: TestClient, admin: dict[str, str], db: Session) -> None:  # fmt: skip
    p, d = new_product(client, admin), new_dealer(client, admin)
    key = str(uuid.uuid4())
    first, second = price(client, admin, d, p, "75", key), price(client, admin, d, p, "75", key)
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    n = db.scalar(select(func.count()).select_from(SupplierPrice).where(
        SupplierPrice.product_id == uuid.UUID(p["id"])))  # fmt: skip
    assert n == 1


def test_price_is_audited(client: TestClient, admin: dict[str, str], db: Session) -> None:
    p, d = new_product(client, admin), new_dealer(client, admin)
    row_id = price(client, admin, d, p, "12.50").json()["id"]
    assert db.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.entity_type == "supplier_price", AuditLog.entity_id == row_id))  # fmt: skip


def test_price_permissions(client: TestClient, admin: dict[str, str], as_role: Any) -> None:
    p, d = new_product(client, admin), new_dealer(client, admin)
    inspector = as_role("QUALITY_INSPECTOR")  # suppliers.read, not suppliers.manage
    assert client.get(f"{API}/supplier-prices/current", params={"product_id": p["id"]},
                      headers=inspector).status_code == 200  # fmt: skip
    assert price(client, inspector, d, p, "5").status_code == 403
    staff = as_role("WAREHOUSE_STAFF")  # no supplier access at all
    assert client.get(f"{API}/supplier-prices", headers=staff).status_code == 403
    assert client.get(f"{API}/supplier-prices").status_code == 401
