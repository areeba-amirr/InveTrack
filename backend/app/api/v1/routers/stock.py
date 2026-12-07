"""Simplified stock system endpoints.

- /stock/dashboard                 home page figures (Phase 2)
- /stock/lookup                    find a product by scanned/typed barcode or code (Phase 4)
- /stock/products/{id}             current stock of one product (Phase 4)
- /stock/levels                    current stock of all products (product list)
- /supplier-prices                 dealer prices: record, history, latest + comparison (Phase 3)

Stock in/out, FIFO and reordering are added in later phases.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import DbSession, require, writer
from app.api.v1.routers._common import Listing
from app.core.permissions import P
from app.schemas.common import Page
from app.schemas.stock import (
    CurrentPriceOut,
    ProductLookup,
    ProductStock,
    StockDashboard,
    SupplierPriceCreate,
    SupplierPriceOut,
)
from app.services import stock_simple, supplier_prices
from app.services.context import Actor
from app.services.idempotency import WriteContext

router = APIRouter(prefix="/stock", tags=["stock"])
prices_router = APIRouter(prefix="/supplier-prices", tags=["dealer prices"])

Dash = Annotated[Actor, Depends(require(P.DASHBOARD))]


@router.get("/dashboard", response_model=StockDashboard)
def stock_dashboard(db: DbSession, actor: Dash) -> StockDashboard:
    """Totals and short lists for the home page. Read-only; computed from database records."""
    return stock_simple.dashboard(db, actor)


ProductReader = Annotated[Actor, Depends(require(P.PRODUCTS_READ))]
LookupCode = Annotated[
    str, Query(min_length=1, max_length=200, description="Barcode or product code")
]


@router.get(
    "/lookup",
    response_model=ProductLookup,
    responses={404: {"description": "No product has this barcode or product code"}},
)
def product_lookup(
    db: DbSession,
    actor: ProductReader,
    code: LookupCode,
) -> ProductLookup:
    """Find a product by barcode or product code (camera scan and typed entry). Read-only."""
    return stock_simple.lookup(db, actor, code)


@router.get("/levels", response_model=dict[uuid.UUID, int])
def stock_levels(db: DbSession, actor: ProductReader) -> dict[uuid.UUID, int]:
    """Current stock of every product that has any (product id -> quantity), for the product
    list. Products not listed have none. Read-only."""
    return {uuid.UUID(str(k)): v for k, v in stock_simple.available_by_product(db, actor).items()}


@router.get("/products/{product_id}", response_model=ProductStock)
def product_stock(db: DbSession, actor: ProductReader, product_id: uuid.UUID) -> ProductStock:
    """Current stock of one product. Read-only."""
    return stock_simple.product_stock(db, actor, product_id)


# ------------------------------------------------------------------ dealer prices

PriceReader = Annotated[Actor, Depends(require(P.SUPPLIERS_READ))]
PriceWriter = Annotated[WriteContext, Depends(writer(P.SUPPLIERS_MANAGE))]
ProductFilter = Annotated[uuid.UUID | None, Query(description="Only this product")]
DealerFilter = Annotated[uuid.UUID | None, Query(description="Only this dealer (supplier)")]


@prices_router.get("", response_model=Page[SupplierPriceOut])
def price_history(
    db: DbSession, _: PriceReader, params: Listing,
    product_id: ProductFilter = None, supplier_id: DealerFilter = None,
) -> Page[SupplierPriceOut]:  # fmt: skip
    """Price history, newest first. Every recorded price is kept."""
    items, total = supplier_prices.history(
        db, product_id=product_id, supplier_id=supplier_id,
        page=params.page, page_size=params.page_size,
    )  # fmt: skip
    return Page[SupplierPriceOut](
        items=items, total=total, page=params.page, page_size=params.page_size
    )


@prices_router.get("/current", response_model=list[CurrentPriceOut])
def current_prices(
    db: DbSession,
    _: PriceReader,
    product_id: ProductFilter = None,
    supplier_id: DealerFilter = None,
) -> list[CurrentPriceOut]:
    """Latest price of each dealer for each product, with the previous price and how it compares
    with the cheapest active dealer for the same product."""
    return supplier_prices.current(db, product_id=product_id, supplier_id=supplier_id)


@prices_router.post("", response_model=SupplierPriceOut, status_code=status.HTTP_201_CREATED)
def record_price(body: SupplierPriceCreate, w: PriceWriter) -> Response:
    """Record a dealer's price for a product. Adds a history row; nothing is overwritten."""
    return w.run(201, lambda: supplier_prices.record(w, body))
