"""Shared builders for procurement / receiving tests."""

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.master import CrateType, Product, Supplier
from app.models.warehouse import Warehouse
from tests.conftest import write_headers

API = "/api/v1"


@dataclass
class World:
    supplier: Supplier
    warehouse: Warehouse
    orange: Product  # crates + kg
    lemon: Product  # crates + kg
    bulk: Product  # kg only
    plastic: CrateType  # tare 1.850
    wooden: CrateType  # tare 2.400


def make_world(db: Session) -> World:
    tag = uuid.uuid4().hex[:6].upper()
    supplier = Supplier(code=f"S{tag}", name=f"Sargodha Farms {tag}")
    wh = Warehouse(code=f"W{tag}", name=f"Warehouse {tag}")
    orange = Product(sku=f"OR{tag}", name="Kinnow Orange", track_crates=True, track_weight=True)
    lemon = Product(sku=f"LE{tag}", name="Lemon", track_crates=True, track_weight=True)
    bulk = Product(
        sku=f"BU{tag}", name="Bulk Orange (loose)", track_crates=False, track_weight=True
    )
    plastic = CrateType(code=f"PL{tag}", name="Plastic", tare_weight_kg=Decimal("1.850"))
    wooden = CrateType(code=f"WD{tag}", name="Wooden", tare_weight_kg=Decimal("2.400"))
    db.add_all([supplier, wh, orange, lemon, bulk, plastic, wooden])
    db.commit()
    return World(supplier, wh, orange, lemon, bulk, plastic, wooden)


def po_body(w: World, lines: list[dict[str, Any]] | None = None, **extra: Any) -> dict[str, Any]:
    return {
        "supplier_id": str(w.supplier.id),
        "warehouse_id": str(w.warehouse.id),
        "lines": lines
        or [{"product_id": str(w.orange.id), "ordered_crates": 100, "ordered_kg": "2000.000"}],
        **extra,
    }


def create_po(client: TestClient, h: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
    r = client.post(f"{API}/purchase-orders", json=body, headers=write_headers(h))
    assert r.status_code == 201, r.text
    return dict(r.json())


def act(client: TestClient, h: dict[str, str], po_id: str, action: str, **body: Any) -> Any:
    return client.post(
        f"{API}/purchase-orders/{po_id}/{action}", json=body or None, headers=write_headers(h)
    )


def approved_po(
    client: TestClient, creator: dict[str, str], approver: dict[str, str], body: dict[str, Any]
) -> dict[str, Any]:
    po = create_po(client, creator, body)
    assert act(client, creator, po["id"], "submit").status_code == 200
    r = act(client, approver, po["id"], "approve")
    assert r.status_code == 200, r.text
    return dict(r.json())


def grn_line(
    po: dict[str, Any],
    idx: int = 0,
    *,
    crates: int | None = None,
    method: str | None = "NET",
    net: str | None = None,
    gross: str | None = None,
    tare: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    line: dict[str, Any] = {
        "po_item_id": po["lines"][idx]["id"],
        "received_crates": crates,
        "weight_method": method,
    }
    if net is not None:
        line["net_kg"] = net
    if gross is not None:
        line["gross_kg"] = gross
    if tare is not None:
        line["tare_kg"] = tare
    return {**line, **extra}


def create_grn(
    client: TestClient,
    h: dict[str, str],
    po: dict[str, Any],
    lines: list[dict[str, Any]],
    **extra: Any,
) -> Any:
    return client.post(
        f"{API}/goods-receipts",
        json={"po_id": po["id"], "lines": lines, **extra},
        headers=write_headers(h),
    )


def grn_act(
    client: TestClient,
    h: dict[str, str],
    grn_id: str,
    action: str,
    key: str | None = None,
    **body: Any,
) -> Any:
    payload: Any = body if body else ({} if action == "verify" else None)
    return client.post(
        f"{API}/goods-receipts/{grn_id}/{action}", json=payload, headers=write_headers(h, key)
    )


def receive(
    client: TestClient,
    h: dict[str, str],
    po: dict[str, Any],
    lines: list[dict[str, Any]],
    verifier: dict[str, str] | None = None,
    **verify: Any,
) -> Any:
    """Create, submit and verify a GRN; returns the verify response."""
    r = create_grn(client, h, po, lines)
    assert r.status_code == 201, r.text
    grn = r.json()
    assert grn_act(client, h, grn["id"], "submit").status_code == 200
    return grn_act(client, verifier or h, grn["id"], "verify", **verify)


def get_po(client: TestClient, h: dict[str, str], po_id: str) -> dict[str, Any]:
    r = client.get(f"{API}/purchase-orders/{po_id}", headers=h)
    assert r.status_code == 200, r.text
    return dict(r.json())
