"""Several barcodes per product (migration 0010).

A barcode identifies a PRODUCT, not a unit: the same barcode printed on ten packets is one
registration. Each active barcode belongs to exactly one product, and is never moved silently:
registering a barcode that another product already has is refused with that product's name.

GS1 numbers can be written several ways (UPC-A 12 digits, the same as EAN-13 with a leading 0,
UPC-E 8 digits); camera readers and people use different forms. All forms of one number count as
the same barcode here, exactly as in the product lookup (see `barcode_variants`).

`products.barcode` (the single barcode of migration 0009) is kept as the product's first
(primary) barcode, so older clients and reports keep working.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.gs1 import barcode_variants
from app.models.master import Product, ProductBarcode
from app.schemas.master import MAX_PRODUCT_BARCODES, BarcodeCheck, BarcodeOwner
from app.services.errors import Conflict, Unprocessable
from app.services.idempotency import WriteContext


def find_owner(db: Session, code: str) -> tuple[Product, str] | None:
    """The product an (active) barcode is registered to, and the form it was registered in.

    An exact match wins; otherwise the closest equivalent GS1 form. `products.barcode` is checked
    too, for rows written directly by older code paths.
    """
    variants = barcode_variants(code)
    found: dict[str, Product] = {}
    for row in db.scalars(
        select(ProductBarcode).where(
            ProductBarcode.barcode.in_(variants), ProductBarcode.is_active.is_(True)
        )
    ):
        product = db.get(Product, row.product_id)
        if product is not None:
            found.setdefault(row.barcode, product)
    for product in db.scalars(select(Product).where(Product.barcode.in_(variants))):
        if product.barcode is not None:
            found.setdefault(product.barcode, product)
    for v in variants:
        if v in found:
            return found[v], v
    return None


def check(db: Session, code: str, product_id: uuid.UUID | None) -> BarcodeCheck:
    """Can `code` be registered for `product_id` (or for a new product when None)?"""
    owner = find_owner(db, code)
    if owner is None:
        return BarcodeCheck(barcode=code, status="available")
    product, saved = owner
    return BarcodeCheck(
        barcode=code,
        status="this_product" if product.id == product_id else "other_product",
        product=BarcodeOwner.model_validate(product),
        registered_as=saved,
    )


def _same(a: str, b: str) -> bool:
    return b in barcode_variants(a)


def _conflict_message(code: str, product: Product, saved: str) -> str:
    form = "" if saved == code else f" (registered as {saved})"
    state = "" if product.is_active else " (inactive)"
    return (
        f"Barcode {code}{form} is already assigned to product {product.sku} · {product.name}"
        f"{state}. Remove it from that product first if it really belongs here."
    )


def _dedupe(codes: list[str], field: str) -> list[str]:
    out: list[str] = []
    for code in codes:
        twin = next((c for c in out if _same(c, code)), None)
        if twin is None:
            out.append(code)
        elif twin != code:
            raise Unprocessable(
                f"{code} and {twin} are the same barcode written two ways. Keep one of them.",
                field=field,
            )
    if len(out) > MAX_PRODUCT_BARCODES:
        raise Unprocessable(
            f"A product can have at most {MAX_PRODUCT_BARCODES} barcodes.", field=field
        )
    return out


def active_codes(product: Product) -> list[str]:
    return [b.barcode for b in product.barcodes]


def set_barcodes(
    w: WriteContext, product: Product, wanted: list[str], *, field: str = "barcodes"
) -> None:
    """Make `wanted` the product's complete list of active barcodes.

    New codes are registered (refused if another product has them); registered codes missing
    from the list are deactivated (the rows stay, as history). Codes already registered for this
    product, in any equivalent form, are kept as they are. Also keeps `products.barcode` (the
    primary barcode) in step. The product row must already be locked or newly created.
    Errors name `field` (the older single `barcode` field when the client sent that one).
    """
    db = w.db
    wanted = _dedupe(wanted, field)
    db.flush()
    current = list(
        db.scalars(
            select(ProductBarcode)
            .where(ProductBarcode.product_id == product.id, ProductBarcode.is_active.is_(True))
            .order_by(ProductBarcode.created_at, ProductBarcode.id)
        )
    )
    keep: list[ProductBarcode] = []
    new: list[str] = []
    for code in wanted:
        row = next((r for r in current if _same(code, r.barcode)), None)
        if row is not None:
            keep.append(row)
            continue
        owner = find_owner(db, code)
        if owner is not None and owner[0].id != product.id:
            raise Conflict(_conflict_message(code, *owner), field=field)
        new.append(code)

    now = datetime.now(UTC)
    for row in current:
        if row not in keep:
            row.is_active = False
            row.deactivated_at = now
            row.deactivated_by = w.actor.id
    db.flush()  # removals first, so the unique index never sees a barcode twice
    # Entry order is kept: each new row is a microsecond later than the previous one.
    for i, code in enumerate(new):
        db.add(
            ProductBarcode(
                product_id=product.id,
                barcode=code,
                created_by=w.actor.id,
                created_at=now + timedelta(microseconds=i),
            )
        )
    db.flush()

    # Primary barcode: unchanged while it is still registered, else the first remaining one.
    remaining = [r.barcode for r in keep] + new
    if product.barcode not in remaining:
        product.barcode = None
        db.flush()  # free the old primary before another product could take it as primary
        product.barcode = remaining[0] if remaining else None
    db.flush()
    db.expire(product, ["barcodes"])


def legacy_update(product: Product, barcode: str | None) -> list[str]:
    """The barcode list meant by the older single `barcode` field on an update: a value replaces
    the primary barcode, null removes it; any other barcodes stay."""
    others = [c for c in active_codes(product) if c != product.barcode]
    return ([barcode] if barcode else []) + others
