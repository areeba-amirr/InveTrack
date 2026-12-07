"""Schemas for the simplified stock system (dashboard, stock in/out, dealer prices).

Quantities are whole numbers in the product's own unit (`Product.unit`). In the database they
live in the ledger's integer quantity column (`crates` / `crates_delta`), see services/stock_simple.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import OptText, ORMModel, StrictCreate
from app.schemas.master import ProductOut


class LowStockProduct(BaseModel):
    product_id: uuid.UUID
    sku: str
    name: str
    unit: str
    available: int
    min_stock_level: int
    reorder_qty: int


class StockActivity(BaseModel):
    id: uuid.UUID
    occurred_at: datetime
    movement_type: str
    product_id: uuid.UUID
    product_name: str
    sku: str
    unit: str
    batch_code: str
    #: Signed: positive = stock added, negative = stock removed.
    quantity: int
    balance_after: int
    actor_name: str | None


class PendingPurchaseOrder(BaseModel):
    id: uuid.UUID
    po_number: str
    supplier_name: str
    status: str
    order_date: date


class StockDashboard(BaseModel):
    total_products: int
    total_stock_quantity: int
    low_stock_count: int
    low_stock: list[LowStockProduct]
    pending_po_count: int
    pending_purchase_orders: list[PendingPurchaseOrder]
    recent_activity: list[StockActivity]


# ------------------------------------------------------------------ dealer prices (Phase 3)

#: A purchase price per unit: more than 0, at most 2 decimals.
Price = Field(gt=0, le=Decimal("999999999999.99"), max_digits=14, decimal_places=2)


class PriceDealer(ORMModel):
    id: uuid.UUID
    code: str
    name: str
    is_active: bool


class PriceProduct(ORMModel):
    id: uuid.UUID
    sku: str
    name: str
    unit: str
    is_active: bool


class SupplierPriceCreate(StrictCreate):
    supplier_id: uuid.UUID
    product_id: uuid.UUID
    unit_price: Decimal = Price
    notes: OptText = None


class SupplierPriceOut(ORMModel):
    """One recorded price (a row of the price history)."""

    id: uuid.UUID
    supplier: PriceDealer
    product: PriceProduct
    unit_price: Decimal
    recorded_at: datetime
    recorded_by_name: str | None = None
    notes: str | None


class CurrentPriceOut(BaseModel):
    """A dealer's latest recorded price for a product, compared with the other dealers."""

    supplier: PriceDealer
    product: PriceProduct
    unit_price: Decimal
    recorded_at: datetime
    #: The price recorded before the latest one (None if there is only one).
    previous_price: Decimal | None
    #: unit_price - previous_price (None if there is no previous price).
    change: Decimal | None
    #: Cheapest latest price for this product among ACTIVE dealers.
    is_lowest: bool
    #: unit_price - lowest latest price for this product among active dealers.
    above_lowest: Decimal | None
    #: How many prices have been recorded for this dealer and product.
    price_count: int


# ------------------------------------------------------------------ product lookup (Phase 4)


class ProductLookup(BaseModel):
    """The product a scanned or typed code belongs to, with its current stock."""

    product: ProductOut
    #: Which field the code matched: the product's barcode or its product code.
    matched_by: Literal["barcode", "code"]
    #: Usable quantity (on hand minus reserved, excluding quarantined stock); same figure as
    #: the dashboard. 0 when the product has never been received.
    current_stock: int
    #: Inactive products are found (so a scan never looks "unknown"), but must not be used
    #: in stock operations.
    available_for_operations: bool


class ProductStock(BaseModel):
    """Current stock of one product (shown on the product details page)."""

    product_id: uuid.UUID
    #: Same figure as ProductLookup.current_stock and the dashboard.
    current_stock: int
    available_for_operations: bool
