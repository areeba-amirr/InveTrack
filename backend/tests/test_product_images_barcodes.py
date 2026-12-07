"""Pre-Phase 5: product photos and several barcodes per product (migration 0010)."""

import io
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import get_settings
from app.models.audit import AuditLog
from app.models.inventory import InventoryMovement
from app.models.master import Product, ProductBarcode
from tests.conftest import _alembic_config, write_headers

API = "/api/v1"


def tag() -> str:
    return uuid.uuid4().hex[:6].upper()


def ean13(body12: str) -> str:
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body12)))
    return body12 + str((10 - total % 10) % 10)


def new_ean() -> str:
    return ean13(f"59{uuid.uuid4().int % 10**10:010d}")


def upca(body11: str) -> str:
    """A UPC-A number (12 digits) with its check digit."""
    return ean13("0" + body11)[1:]


@pytest.fixture
def admin(as_role: Any) -> dict[str, str]:
    return dict(as_role("SUPER_ADMIN", all_warehouses=True))


def post(client: TestClient, h: dict[str, str], path: str, body: dict[str, Any]) -> Any:
    return client.post(f"{API}{path}", json=body, headers=write_headers(h))


def patch(client: TestClient, h: dict[str, str], path: str, body: dict[str, Any]) -> Any:
    return client.patch(f"{API}{path}", json=body, headers=write_headers(h))


def create(client: TestClient, h: dict[str, str], **kw: Any) -> Any:
    body = {"sku": f"P{tag()}", "name": "Vinegar 500ml", "track_crates": True,
            "track_weight": False, **kw}  # fmt: skip
    return post(client, h, "/products", body)


def new_product(client: TestClient, h: dict[str, str], **kw: Any) -> dict[str, Any]:
    r = create(client, h, **kw)
    assert r.status_code == 201, r.text
    return dict(r.json())


def find(client: TestClient, h: dict[str, str], code: str) -> Any:
    return client.get(f"{API}/stock/lookup", params={"code": code}, headers=h)


def rows(db: Session, product_id: str) -> list[ProductBarcode]:
    return list(
        db.scalars(
            select(ProductBarcode)
            .where(ProductBarcode.product_id == uuid.UUID(product_id))
            .order_by(ProductBarcode.created_at)
        )
    )


# ------------------------------------------------------------------ barcodes


def test_create_without_description_sends_null(client: TestClient, admin: dict[str, str]) -> None:
    """The product form sends description null when it is empty (this was a server error)."""
    for value in (None, "", "   "):
        r = create(client, admin, description=value)
        assert r.status_code == 201, (value, r.text)
        assert r.json()["description"] is None
    r = create(client, admin, description="x" * 2001)
    assert r.status_code == 422 and "2000" in r.text
    p = new_product(client, admin, description="text")
    r = patch(client, admin, f"/products/{p['id']}", {"description": None, "version": p["version"]})
    assert r.status_code == 200 and r.json()["description"] is None


def test_create_with_several_barcodes(client: TestClient, admin: dict[str, str], db: Session) -> None:  # fmt: skip
    codes = [new_ean(), f"C128-{tag()}", new_ean()]
    p = new_product(client, admin, barcodes=codes)
    assert [b["barcode"] for b in p["barcodes"]] == codes  # entry order kept
    assert p["barcode"] == codes[0]  # the first is the primary (products.barcode)
    assert [r.barcode for r in rows(db, p["id"])] == codes
    assert all(r.is_active for r in rows(db, p["id"]))
    # The creation is audited with its barcodes.
    entry = db.scalars(
        select(AuditLog).where(AuditLog.entity_type == "product", AuditLog.entity_id == p["id"])
    ).one()
    assert entry.action == "CREATE" and entry.after and entry.after["barcodes"] == codes


def test_old_single_barcode_field_still_works(client: TestClient, admin: dict[str, str]) -> None:
    first, second = new_ean(), new_ean()
    p = new_product(client, admin, barcode=first, barcodes=[second])
    assert p["barcode"] == first and [b["barcode"] for b in p["barcodes"]] == [first, second]
    p = new_product(client, admin)
    assert p["barcode"] is None and p["barcodes"] == []


def test_same_barcode_twice_is_one_registration(client: TestClient, admin: dict[str, str], db: Session) -> None:  # fmt: skip
    """Ten packets with one barcode: scanned ten times, registered once."""
    code = new_ean()
    p = new_product(client, admin, barcodes=[code] * 10)
    assert [b["barcode"] for b in p["barcodes"]] == [code]
    assert len(rows(db, p["id"])) == 1
    # Barcodes are not stock: registering them records no stock movement.
    moved = db.scalar(
        select(func.count()).where(InventoryMovement.product_id == uuid.UUID(p["id"]))
    )
    assert moved == 0


def test_equivalent_forms_in_one_request_are_refused(client: TestClient, admin: dict[str, str]) -> None:  # fmt: skip
    a = upca(f"{uuid.uuid4().int % 10**11:011d}")
    r = create(client, admin, barcodes=[a, "0" + a])
    assert r.status_code == 422 and r.json()["field"] == "barcodes", r.text
    assert "same barcode" in r.json()["detail"]


def test_barcode_of_another_product_is_refused(client: TestClient, admin: dict[str, str], db: Session) -> None:  # fmt: skip
    code = new_ean()
    owner = new_product(client, admin, name="Shangrila Vinegar", barcodes=[code])
    sku = f"N{tag()}"
    r = create(client, admin, sku=sku, barcodes=[new_ean(), code])
    assert r.status_code == 409 and r.json()["field"] == "barcodes", r.text
    assert owner["sku"] in r.json()["detail"] and "Shangrila Vinegar" in r.json()["detail"]
    # Nothing was created, and the barcode stays with its owner.
    assert db.scalar(select(Product).where(Product.sku == sku)) is None
    assert [r.barcode for r in rows(db, owner["id"])] == [code]
    # Editing another product to add it is refused the same way.
    other = new_product(client, admin)
    r = patch(client, admin, f"/products/{other['id']}", {"barcodes": [code], "version": other["version"]})  # fmt: skip
    assert r.status_code == 409 and owner["sku"] in r.json()["detail"]
    # The older single-barcode field is checked too.
    r = patch(client, admin, f"/products/{other['id']}", {"barcode": code, "version": other["version"]})  # fmt: skip
    assert r.status_code == 409


def test_equivalent_gs1_form_of_another_products_barcode_is_refused(client: TestClient, admin: dict[str, str]) -> None:  # fmt: skip
    a = upca(f"{uuid.uuid4().int % 10**11:011d}")  # 12-digit UPC-A
    owner = new_product(client, admin, barcodes=[a])
    r = create(client, admin, barcodes=["0" + a])  # the same number as a 13-digit EAN
    assert r.status_code == 409 and f"registered as {a}" in r.json()["detail"], r.text
    assert owner["sku"] in r.json()["detail"]


def test_inactive_owner_still_blocks(client: TestClient, admin: dict[str, str]) -> None:
    code = new_ean()
    owner = new_product(client, admin, barcodes=[code])
    r = patch(client, admin, f"/products/{owner['id']}", {"is_active": False, "version": owner["version"]})  # fmt: skip
    assert r.status_code == 200
    r = create(client, admin, barcodes=[code])
    assert r.status_code == 409 and "(inactive)" in r.json()["detail"]


def test_invalid_barcodes_are_refused(client: TestClient, admin: dict[str, str]) -> None:
    for bad in ("has space", "5901234123458", "12345678", "", "x" * 65):
        r = create(client, admin, barcodes=[new_ean(), bad])
        assert r.status_code == 422, (bad, r.text)
    r = create(client, admin, barcodes=[new_ean() for _ in range(51)])
    assert r.status_code == 422


def test_edit_adds_and_removes_barcodes(client: TestClient, admin: dict[str, str], db: Session) -> None:  # fmt: skip
    a, b, c = new_ean(), new_ean(), f"C128-{tag()}"
    p = new_product(client, admin, barcodes=[a, b])
    r = patch(client, admin, f"/products/{p['id']}", {"barcodes": [b, c], "version": p["version"]})  # fmt: skip
    assert r.status_code == 200, r.text
    q = r.json()
    assert [x["barcode"] for x in q["barcodes"]] == [b, c]
    assert q["barcode"] == b  # the primary was removed: the next one takes over
    assert q["version"] == p["version"] + 1
    # The removed barcode is deactivated, not deleted (history kept).
    removed = [r for r in rows(db, p["id"]) if r.barcode == a]
    assert len(removed) == 1 and not removed[0].is_active and removed[0].deactivated_at
    assert removed[0].deactivated_by is not None
    # Audited with the before / after lists.
    entry = db.scalars(
        select(AuditLog)
        .where(AuditLog.entity_type == "product", AuditLog.entity_id == p["id"])
        .where(AuditLog.action == "UPDATE")
    ).one()
    assert entry.before and entry.before["barcodes"] == [a, b] and entry.before["barcode"] == a
    assert entry.after and entry.after["barcodes"] == [b, c] and entry.after["barcode"] == b
    # Sending the same list again changes nothing (no new version, no audit row).
    r = patch(client, admin, f"/products/{p['id']}", {"barcodes": [c, b], "version": q["version"]})  # fmt: skip
    assert r.status_code == 200 and r.json()["version"] == q["version"]
    # Leaving `barcodes` out keeps them.
    r = patch(client, admin, f"/products/{p['id']}", {"name": "Renamed", "version": q["version"]})  # fmt: skip
    assert [x["barcode"] for x in r.json()["barcodes"]] == [b, c]


def test_stale_version_is_refused(client: TestClient, admin: dict[str, str]) -> None:
    p = new_product(client, admin, barcodes=[new_ean()])
    ok = patch(client, admin, f"/products/{p['id']}", {"name": "New", "version": p["version"]})
    assert ok.status_code == 200
    r = patch(client, admin, f"/products/{p['id']}", {"barcodes": [], "version": p["version"]})
    assert r.status_code == 409


def test_both_barcode_fields_in_one_update_are_refused(client: TestClient, admin: dict[str, str]) -> None:  # fmt: skip
    p = new_product(client, admin)
    r = patch(client, admin, f"/products/{p['id']}",
              {"barcode": new_ean(), "barcodes": [new_ean()], "version": p["version"]})  # fmt: skip
    assert r.status_code == 422


def test_old_field_null_removes_only_the_primary(client: TestClient, admin: dict[str, str]) -> None:
    a, b = new_ean(), new_ean()
    p = new_product(client, admin, barcodes=[a, b])
    r = patch(client, admin, f"/products/{p['id']}", {"barcode": None, "version": p["version"]})
    assert r.status_code == 200 and r.json()["barcode"] == b
    assert [x["barcode"] for x in r.json()["barcodes"]] == [b]


def test_removed_barcode_can_then_be_registered_elsewhere(client: TestClient, admin: dict[str, str], db: Session) -> None:  # fmt: skip
    code = new_ean()
    first = new_product(client, admin, barcodes=[code])
    r = patch(client, admin, f"/products/{first['id']}", {"barcodes": [], "version": first["version"]})  # fmt: skip
    assert r.status_code == 200 and r.json()["barcode"] is None
    second = new_product(client, admin, barcodes=[code])
    assert second["barcode"] == code
    assert find(client, admin, code).json()["product"]["id"] == second["id"]
    # History: one inactive row on the first product, one active row on the second.
    assert [(r.is_active) for r in rows(db, first["id"])] == [False]
    assert [(r.is_active) for r in rows(db, second["id"])] == [True]


def test_lookup_finds_every_registered_barcode(client: TestClient, admin: dict[str, str]) -> None:
    a, b = new_ean(), f"C128-{tag()}"
    u = upca(f"{uuid.uuid4().int % 10**11:011d}")
    p = new_product(client, admin, barcodes=[a, b, u])
    for code in (a, b, u, "0" + u, p["sku"].lower()):
        r = find(client, admin, code)
        assert r.status_code == 200, (code, r.text)
        assert r.json()["product"]["id"] == p["id"]
        assert r.json()["matched_by"] == ("code" if code == p["sku"].lower() else "barcode")
    assert find(client, admin, new_ean()).status_code == 404  # unknown stays unknown
    # A removed barcode no longer finds the product.
    r = patch(client, admin, f"/products/{p['id']}", {"barcodes": [a], "version": p["version"]})
    assert r.status_code == 200
    assert find(client, admin, b).status_code == 404
    assert find(client, admin, a).status_code == 200


def test_lookup_of_inactive_product_by_secondary_barcode(client: TestClient, admin: dict[str, str]) -> None:  # fmt: skip
    a, b = new_ean(), new_ean()
    p = new_product(client, admin, barcodes=[a, b])
    patch(client, admin, f"/products/{p['id']}", {"is_active": False, "version": p["version"]})
    r = find(client, admin, b)
    assert r.status_code == 200 and r.json()["available_for_operations"] is False


def test_barcode_check(client: TestClient, admin: dict[str, str]) -> None:
    u = upca(f"{uuid.uuid4().int % 10**11:011d}")
    p = new_product(client, admin, barcodes=[u])

    def check(code: str, product_id: str | None = None) -> Any:
        params = {"code": code} | ({"product_id": product_id} if product_id else {})
        return client.get(f"{API}/product-barcodes/check", params=params, headers=admin)

    free = check(new_ean())
    assert free.status_code == 200 and free.json()["status"] == "available"
    mine = check("0" + u, p["id"]).json()
    assert mine["status"] == "this_product" and mine["registered_as"] == u
    other = check(u).json()
    assert other["status"] == "other_product" and other["product"]["sku"] == p["sku"]
    assert check("5901234123458").status_code == 422  # wrong check digit


def test_search_matches_any_barcode(client: TestClient, admin: dict[str, str]) -> None:
    second = f"SRCH-{tag()}"
    p = new_product(client, admin, barcodes=[new_ean(), second])
    r = client.get(f"{API}/products", params={"q": second}, headers=admin)
    assert r.status_code == 200 and [x["id"] for x in r.json()["items"]] == [p["id"]]
    assert r.json()["items"][0]["barcodes"][1]["barcode"] == second


def test_read_only_role(client: TestClient, admin: dict[str, str], as_role: Any) -> None:
    p = new_product(client, admin, barcodes=[new_ean()])
    staff = as_role("WAREHOUSE_STAFF")  # products.read only
    r = patch(client, staff, f"/products/{p['id']}", {"barcodes": [], "version": p["version"]})
    assert r.status_code == 403
    r = client.put(f"{API}/products/{p['id']}/image", content=png_bytes(),
                   headers=write_headers(staff) | {"Content-Type": "image/png"})  # fmt: skip
    assert r.status_code == 403
    assert client.delete(f"{API}/products/{p['id']}/image", headers=write_headers(staff)).status_code == 403  # fmt: skip
    assert client.get(f"{API}/product-barcodes/check", params={"code": new_ean()}, headers=staff).status_code == 200  # fmt: skip
    assert client.get(f"{API}/stock/levels", headers=staff).status_code == 200
    anon = client.get(f"{API}/products/{p['id']}/image")
    assert anon.status_code == 401


# ------------------------------------------------------------------ images


def png_bytes(size: tuple[int, int] = (2400, 1200), alpha: bool = True) -> bytes:
    im = Image.new("RGBA" if alpha else "RGB", size, (200, 30, 30, 0) if alpha else (200, 30, 30))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def jpeg_with_exif() -> bytes:
    im = Image.new("RGB", (400, 300), (10, 120, 200))
    exif = Image.Exif()
    exif[0x0112] = 6  # orientation: rotate 90°
    exif[0x010F] = "PhoneMaker"  # camera make
    out = io.BytesIO()
    im.save(out, "JPEG", exif=exif)
    return out.getvalue()


def put_image(client: TestClient, h: dict[str, str], pid: str, data: bytes, ctype: str, key: str | None = None) -> Any:  # fmt: skip
    return client.put(f"{API}/products/{pid}/image", content=data,
                      headers=write_headers(h, key) | {"Content-Type": ctype})  # fmt: skip


def media_files() -> list[str]:
    root = Path(get_settings().media_dir) / "products"
    return sorted(p.name for p in root.iterdir()) if root.exists() else []


def test_upload_replace_and_remove_image(client: TestClient, admin: dict[str, str], db: Session) -> None:  # fmt: skip
    p = new_product(client, admin)
    assert p["image_key"] is None
    r = put_image(client, admin, p["id"], png_bytes(), "image/png")
    assert r.status_code == 200, r.text
    q = r.json()
    key = q["image_key"]
    assert len(key) == 32 and (q["image_width"], q["image_height"]) == (1600, 800)
    assert q["image_size_bytes"] > 0 and q["image_updated_at"] and q["version"] == p["version"] + 1
    assert media_files() == [f"{key}-thumb.jpg", f"{key}.jpg"]
    full = client.get(f"{API}/products/{p['id']}/image", headers=admin)
    assert full.status_code == 200 and full.headers["content-type"] == "image/jpeg"
    with Image.open(io.BytesIO(full.content)) as im:
        assert im.format == "JPEG" and im.size == (1600, 800)
        assert im.getpixel((5, 5)) == pytest.approx((255, 255, 255), abs=3)  # transparent -> white
    thumb = client.get(f"{API}/products/{p['id']}/image", params={"size": "thumb"}, headers=admin)
    with Image.open(io.BytesIO(thumb.content)) as im:
        assert max(im.size) == 320
    # Replace: a new key; the old files are deleted.
    r = put_image(client, admin, p["id"], jpeg_with_exif(), "image/jpeg")
    assert r.status_code == 200, r.text
    new_key = r.json()["image_key"]
    assert new_key != key and media_files() == [f"{new_key}-thumb.jpg", f"{new_key}.jpg"]
    stored = client.get(f"{API}/products/{p['id']}/image", headers=admin).content
    with Image.open(io.BytesIO(stored)) as im:
        assert im.size == (300, 400)  # camera rotation applied
        assert not im.getexif()  # metadata (camera, location) removed
    # Remove: columns cleared, files deleted, the image is gone.
    r = client.delete(f"{API}/products/{p['id']}/image", headers=write_headers(admin))
    assert r.status_code == 200 and r.json()["image_key"] is None
    assert r.json()["image_size_bytes"] is None and media_files() == []
    assert client.get(f"{API}/products/{p['id']}/image", headers=admin).status_code == 404
    actions = db.scalars(
        select(AuditLog.after).where(AuditLog.entity_type == "product", AuditLog.entity_id == p["id"])
        .where(AuditLog.action == "UPDATE")
    ).all()  # fmt: skip
    assert [a["image_key"] for a in actions if a] == [key, new_key, None]


def test_webp_upload(client: TestClient, admin: dict[str, str]) -> None:
    p = new_product(client, admin)
    out = io.BytesIO()
    Image.new("RGB", (640, 480), (0, 200, 0)).save(out, "WEBP")
    r = put_image(client, admin, p["id"], out.getvalue(), "image/webp")
    assert r.status_code == 200, r.text
    assert (r.json()["image_width"], r.json()["image_height"]) == (640, 480)


def test_rejected_uploads_leave_nothing_behind(client: TestClient, admin: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    p = new_product(client, admin)
    cases = [
        (b"plain text", "text/plain", 415),
        (b"GIF89a....", "image/gif", 415),
        (b"", "image/png", 422),
        (b"\x89PNG\r\n\x1a\n this is not really a png", "image/png", 422),
        (png_bytes((20, 20)), "image/png", 422),  # too small
    ]
    for data, ctype, status in cases:
        r = put_image(client, admin, p["id"], data, ctype)
        assert r.status_code == status, (ctype, r.text)
        assert r.json()["field"] == "image"
    monkeypatch.setenv("PRODUCT_IMAGE_MAX_BYTES", "100000")
    get_settings.cache_clear()
    big = Image.effect_noise((600, 600), 60).convert("RGB")
    out = io.BytesIO()
    big.save(out, "PNG")
    assert len(out.getvalue()) > 100000
    r = put_image(client, admin, p["id"], out.getvalue(), "image/png")
    assert r.status_code == 413 and "too large" in r.json()["detail"]
    # Unknown product: the files written before the check are removed again.
    r = put_image(client, admin, str(uuid.uuid4()), png_bytes(), "image/png")
    assert r.status_code == 404
    assert media_files() == []
    got = client.get(f"{API}/products/{p['id']}", headers=admin).json()
    assert got["image_key"] is None and got["version"] == p["version"]


def test_retried_upload_keeps_one_copy(client: TestClient, admin: dict[str, str]) -> None:
    """A retry with the same Idempotency-Key (e.g. after a network drop) stores no second copy."""
    p = new_product(client, admin)
    key = str(uuid.uuid4())
    first = put_image(client, admin, p["id"], png_bytes(), "image/png", key)
    again = put_image(client, admin, p["id"], png_bytes(), "image/png", key)
    assert first.status_code == again.status_code == 200
    assert again.headers.get("Idempotent-Replay") == "true"
    image_key = first.json()["image_key"]
    assert media_files() == [f"{image_key}-thumb.jpg", f"{image_key}.jpg"]


def test_stock_levels(client: TestClient, admin: dict[str, str]) -> None:
    r = client.get(f"{API}/stock/levels", headers=admin)
    assert r.status_code == 200 and isinstance(r.json(), dict)


# ------------------------------------------------------------------ migration


def test_migration_preserves_existing_barcodes(migrated_engine: Engine) -> None:
    """0009 -> 0010 copies every products.barcode into product_barcodes; downgrade refuses
    while there is data the old schema cannot hold, and works (losing nothing) otherwise."""
    cfg = _alembic_config()
    sku_a, sku_b, sku_c = f"MA{tag()}", f"MB{tag()}", f"MC{tag()}"
    code_a, code_b = new_ean(), f"C128-{tag()}"
    try:
        command.downgrade(cfg, "0009")
        with migrated_engine.begin() as c:
            c.execute(
                text(
                    "INSERT INTO invtrack.products (id, sku, name, barcode) VALUES"
                    " (gen_random_uuid(), :a, 'A', :ca), (gen_random_uuid(), :b, 'B', :cb),"
                    " (gen_random_uuid(), :c, 'C', NULL)"
                ),
                {"a": sku_a, "b": sku_b, "c": sku_c, "ca": code_a, "cb": code_b},
            )
        command.upgrade(cfg, "0010")
        with migrated_engine.connect() as c:
            got = c.execute(
                text(
                    "SELECT p.sku, p.barcode, b.barcode, b.is_active FROM invtrack.products p"
                    " LEFT JOIN invtrack.product_barcodes b ON b.product_id = p.id"
                    " WHERE p.sku IN (:a, :b, :c) ORDER BY p.sku"
                ),
                {"a": sku_a, "b": sku_b, "c": sku_c},
            ).all()
        assert [tuple(r) for r in got] == [
            (sku_a, code_a, code_a, True),
            (sku_b, code_b, code_b, True),
            (sku_c, None, None, None),
        ]
        # Data the old schema cannot hold: the downgrade refuses and changes nothing.
        with migrated_engine.begin() as c:
            c.execute(
                text(
                    "INSERT INTO invtrack.product_barcodes (id, product_id, barcode)"
                    " SELECT gen_random_uuid(), id, :x FROM invtrack.products WHERE sku = :a"
                ),
                {"x": f"EXTRA-{tag()}", "a": sku_a},
            )
        with pytest.raises(RuntimeError, match="Cannot downgrade 0010"):
            command.downgrade(cfg, "0009")
        with migrated_engine.begin() as c:
            c.execute(text("DELETE FROM invtrack.product_barcodes WHERE barcode LIKE 'EXTRA-%'"))
        # Only copied barcodes left: the downgrade works and products.barcode is intact.
        command.downgrade(cfg, "0009")
        with migrated_engine.connect() as c:
            kept = c.execute(
                text("SELECT barcode FROM invtrack.products WHERE sku IN (:a, :b) ORDER BY sku"),
                {"a": sku_a, "b": sku_b},
            ).scalars().all()  # fmt: skip
        assert kept == [code_a, code_b]
    finally:
        command.upgrade(cfg, "head")
        with migrated_engine.begin() as c:
            ids = "SELECT id FROM invtrack.products WHERE sku IN (:a, :b, :c)"
            params = {"a": sku_a, "b": sku_b, "c": sku_c}
            c.execute(text(f"DELETE FROM invtrack.product_barcodes WHERE product_id IN ({ids})"), params)  # fmt: skip
            c.execute(text("DELETE FROM invtrack.products WHERE sku IN (:a, :b, :c)"), params)
