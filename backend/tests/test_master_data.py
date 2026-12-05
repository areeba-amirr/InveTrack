"""CRUD, validation, uniqueness, idempotency and permissions for master data."""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import write_headers

API = "/api/v1"

# resource path -> (create payload, update payload, read-only role that must get 403 on write)
CASES: dict[str, tuple[dict[str, Any], dict[str, Any], str]] = {
    "product-categories": ({"code": "citrus", "name": "Citrus"}, {"name": "Citrus fruit"}, "WAREHOUSE_STAFF"),
    "products": ({"sku": "org-kinnow", "name": "Kinnow Orange"}, {"name": "Kinnow"}, "SALES_STAFF"),
    "product-grades": ({"code": "A-PLUS", "name": "Grade A+", "sort_order": 5}, {"name": "A Plus"}, "QUALITY_INSPECTOR"),
    "crate-types": ({"code": "pl-20", "name": "Plastic 20 kg", "tare_weight_kg": "1.850"}, {"tare_weight_kg": "1.900"}, "WAREHOUSE_STAFF"),
    "suppliers": ({"code": "sup-001", "name": "Sargodha Farms", "phone": "+92 300 1234567", "email": "Ops@Farm.PK"}, {"contact_person": "Ali"}, "QUALITY_INSPECTOR"),
    "customers": ({"code": "cus-001", "name": "Lahore Fresh Mart"}, {"address": "Mall Road"}, "SALES_STAFF"),
}  # fmt: skip


@pytest.mark.parametrize("path", list(CASES))
def test_crud_lifecycle(client: TestClient, as_role: Any, path: str) -> None:
    create, update, _ = CASES[path]
    h = as_role("ADMIN")
    r = client.post(f"{API}/{path}", json=create, headers=write_headers(h))
    assert r.status_code == 201, r.text
    item = r.json()
    code_field = "sku" if path == "products" else "code"
    assert item[code_field] == create[code_field].upper()  # codes normalized
    assert item["is_active"] is True and item["version"] == 1

    got = client.get(f"{API}/{path}/{item['id']}", headers=h)
    assert got.status_code == 200 and got.json()["id"] == item["id"]

    found = client.get(f"{API}/{path}", params={"q": create[code_field][:4]}, headers=h).json()
    assert any(i["id"] == item["id"] for i in found["items"])

    upd = client.patch(
        f"{API}/{path}/{item['id']}", json={**update, "version": 1}, headers=write_headers(h)
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["version"] == 2

    off = client.patch(
        f"{API}/{path}/{item['id']}", json={"is_active": False}, headers=write_headers(h)
    )
    assert off.status_code == 200 and off.json()["is_active"] is False
    active = client.get(
        f"{API}/{path}", params={"is_active": True, "page_size": 500}, headers=h
    ).json()
    assert all(i["id"] != item["id"] for i in active["items"])
    inactive = client.get(f"{API}/{path}", params={"is_active": False}, headers=h).json()
    assert any(i["id"] == item["id"] for i in inactive["items"])


@pytest.mark.parametrize("path", list(CASES))
def test_duplicate_code_rejected_case_insensitively(
    client: TestClient, as_role: Any, path: str
) -> None:
    create, _, _ = CASES[path]
    h = as_role("ADMIN")
    assert client.post(f"{API}/{path}", json=create, headers=write_headers(h)).status_code == 201
    code_field = "sku" if path == "products" else "code"
    dup = client.post(
        f"{API}/{path}",
        json={**create, code_field: create[code_field].lower()},
        headers=write_headers(h),
    )
    assert dup.status_code == 409
    assert dup.json()["field"] == code_field


@pytest.mark.parametrize("path", list(CASES))
def test_read_only_roles_cannot_write(client: TestClient, as_role: Any, path: str) -> None:
    create, _, reader = CASES[path]
    h = as_role(reader)
    assert client.get(f"{API}/{path}", headers=h).status_code in (200, 403)
    assert client.post(f"{API}/{path}", json=create, headers=write_headers(h)).status_code == 403


def test_unauthenticated_master_data_access_denied(client: TestClient) -> None:
    for path in CASES:
        assert client.get(f"{API}/{path}").status_code == 401


def test_code_format_and_unknown_fields_rejected(client: TestClient, as_role: Any) -> None:
    h = as_role("ADMIN")
    assert (
        client.post(
            f"{API}/suppliers", json={"code": "bad code!", "name": "X"}, headers=write_headers(h)
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"{API}/suppliers",
            json={"code": "OK1", "name": "X", "rating": 5},
            headers=write_headers(h),
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"{API}/suppliers",
            json={"code": "OK2", "name": "X", "email": "nope"},
            headers=write_headers(h),
        ).status_code
        == 422
    )


def test_code_is_immutable(client: TestClient, as_role: Any) -> None:
    h = as_role("ADMIN")
    item = client.post(
        f"{API}/suppliers", json={"code": "SUP-9", "name": "X"}, headers=write_headers(h)
    ).json()
    r = client.patch(
        f"{API}/suppliers/{item['id']}", json={"code": "SUP-10"}, headers=write_headers(h)
    )
    assert r.status_code == 422


def test_required_field_cannot_be_nulled(client: TestClient, as_role: Any) -> None:
    h = as_role("ADMIN")
    item = client.post(
        f"{API}/suppliers", json={"code": "SUP-N", "name": "X"}, headers=write_headers(h)
    ).json()
    r = client.patch(f"{API}/suppliers/{item['id']}", json={"name": None}, headers=write_headers(h))
    assert r.status_code == 422


def test_stale_version_conflict(client: TestClient, as_role: Any) -> None:
    h = as_role("ADMIN")
    item = client.post(
        f"{API}/customers", json={"code": "C-V", "name": "X"}, headers=write_headers(h)
    ).json()
    assert (
        client.patch(
            f"{API}/customers/{item['id']}",
            json={"name": "Y", "version": 1},
            headers=write_headers(h),
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"{API}/customers/{item['id']}",
            json={"name": "Z", "version": 1},
            headers=write_headers(h),
        ).status_code
        == 409
    )


# ------------------------------------------------------------------ idempotency


def test_idempotent_retry_returns_original_result_without_duplicate(
    client: TestClient, as_role: Any
) -> None:
    h = as_role("ADMIN")
    key = str(uuid.uuid4())
    first = client.post(
        f"{API}/suppliers", json={"code": "IDEM", "name": "Once"}, headers=write_headers(h, key)
    )
    retry = client.post(
        f"{API}/suppliers", json={"code": "IDEM", "name": "Once"}, headers=write_headers(h, key)
    )
    assert first.status_code == retry.status_code == 201
    assert retry.json() == first.json()
    assert retry.headers.get("Idempotent-Replay") == "true"
    listing = client.get(f"{API}/suppliers", params={"q": "IDEM"}, headers=h).json()
    assert listing["total"] == 1


def test_idempotency_key_reused_for_different_body_rejected(
    client: TestClient, as_role: Any
) -> None:
    h = as_role("ADMIN")
    key = str(uuid.uuid4())
    assert (
        client.post(
            f"{API}/suppliers", json={"code": "K1", "name": "A"}, headers=write_headers(h, key)
        ).status_code
        == 201
    )
    other = client.post(
        f"{API}/suppliers", json={"code": "K2", "name": "B"}, headers=write_headers(h, key)
    )
    assert other.status_code == 422


def test_write_without_idempotency_key_rejected(client: TestClient, as_role: Any) -> None:
    h = as_role("ADMIN")
    assert (
        client.post(f"{API}/suppliers", json={"code": "NOKEY", "name": "A"}, headers=h).status_code
        == 400
    )


# ------------------------------------------------------------------ products & shelf life


def test_product_requires_tracking_unit_and_active_references(
    client: TestClient, as_role: Any
) -> None:
    h = as_role("ADMIN")
    none = client.post(
        f"{API}/products",
        json={"sku": "P0", "name": "X", "track_crates": False, "track_weight": False},
        headers=write_headers(h),
    )
    assert none.status_code == 422
    cat = client.post(
        f"{API}/product-categories", json={"code": "OLD", "name": "Old"}, headers=write_headers(h)
    ).json()
    client.patch(
        f"{API}/product-categories/{cat['id']}", json={"is_active": False}, headers=write_headers(h)
    )
    r = client.post(
        f"{API}/products",
        json={"sku": "P1", "name": "X", "category_id": cat["id"]},
        headers=write_headers(h),
    )
    assert r.status_code == 422 and r.json()["field"] == "category_id"
    crate = client.post(
        f"{API}/crate-types",
        json={"code": "WOOD", "name": "Wood", "tare_weight_kg": "2.5"},
        headers=write_headers(h),
    ).json()
    ok = client.post(
        f"{API}/products", json={"sku": "P2", "name": "Orange", "default_crate_type_id": crate["id"], "track_crates": True, "track_weight": True},
        headers=write_headers(h),
    )  # fmt: skip
    assert ok.status_code == 201 and ok.json()["default_crate_type"]["code"] == "WOOD"


def test_crate_tare_must_be_positive_and_precise(client: TestClient, as_role: Any) -> None:
    h = as_role("ADMIN")
    for bad in ("0", "-1", "1.2345", "1000"):
        r = client.post(
            f"{API}/crate-types",
            json={"code": f"C{abs(hash(bad)) % 999}", "name": "X", "tare_weight_kg": bad},
            headers=write_headers(h),
        )
        assert r.status_code == 422, bad
    ok = client.post(
        f"{API}/crate-types",
        json={"code": "PREC", "name": "X", "tare_weight_kg": "1.125"},
        headers=write_headers(h),
    )
    assert ok.json()["tare_weight_kg"] == "1.125"  # exact decimal, not float


def test_shelf_life_rules(client: TestClient, as_role: Any) -> None:
    h = as_role("ADMIN")
    prod = client.post(
        f"{API}/products", json={"sku": "SL-P", "name": "Orange"}, headers=write_headers(h)
    ).json()
    cat = client.post(
        f"{API}/product-categories",
        json={"code": "SL-C", "name": "Citrus"},
        headers=write_headers(h),
    ).json()
    grades = client.get(f"{API}/product-grades", headers=h).json()["items"]
    grade_a = next(g for g in grades if g["code"] == "A")

    both = client.post(
        f"{API}/shelf-life-rules",
        json={"product_id": prod["id"], "category_id": cat["id"], "duration_value": 21},
        headers=write_headers(h),
    )
    assert both.status_code == 422
    neither = client.post(
        f"{API}/shelf-life-rules", json={"duration_value": 21}, headers=write_headers(h)
    )
    assert neither.status_code == 422

    rule = client.post(
        f"{API}/shelf-life-rules", json={"product_id": prod["id"], "grade_id": grade_a["id"], "duration_value": 21, "duration_unit": "DAYS"},
        headers=write_headers(h),
    )  # fmt: skip
    assert rule.status_code == 201
    assert rule.json()["is_estimate"] is True and rule.json()["grade"]["code"] == "A"
    dup = client.post(
        f"{API}/shelf-life-rules",
        json={"product_id": prod["id"], "grade_id": grade_a["id"], "duration_value": 14},
        headers=write_headers(h),
    )
    assert dup.status_code == 409
    # "Any grade" rule for the same product is a different target -> allowed.
    any_grade = client.post(
        f"{API}/shelf-life-rules",
        json={"product_id": prod["id"], "duration_value": 14},
        headers=write_headers(h),
    )
    assert any_grade.status_code == 201
    # Category-level rule.
    cat_rule = client.post(
        f"{API}/shelf-life-rules",
        json={"category_id": cat["id"], "duration_value": 3, "duration_unit": "WEEKS"},
        headers=write_headers(h),
    )
    assert cat_rule.status_code == 201
    # Deactivated rule frees the slot.
    client.patch(
        f"{API}/shelf-life-rules/{rule.json()['id']}",
        json={"is_active": False},
        headers=write_headers(h),
    )
    again = client.post(
        f"{API}/shelf-life-rules",
        json={"product_id": prod["id"], "grade_id": grade_a["id"], "duration_value": 18},
        headers=write_headers(h),
    )
    assert again.status_code == 201
    bad_unit = client.post(
        f"{API}/shelf-life-rules",
        json={"category_id": cat["id"], "duration_value": 3, "duration_unit": "YEARS"},
        headers=write_headers(h),
    )
    assert bad_unit.status_code == 422


def test_seeded_grades_are_configurable(client: TestClient, as_role: Any) -> None:
    h = as_role("ADMIN")
    grades = client.get(f"{API}/product-grades", headers=h).json()["items"]
    assert [g["code"] for g in grades] == ["A", "B", "C", "REJECTED"]
    c = next(g for g in grades if g["code"] == "C")
    r = client.patch(
        f"{API}/product-grades/{c['id']}",
        json={"name": "Grade C (processing)"},
        headers=write_headers(h),
    )
    assert r.status_code == 200 and r.json()["name"] == "Grade C (processing)"
