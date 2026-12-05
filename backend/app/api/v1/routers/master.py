"""Product and partner master-data endpoints (list / get / create / update).

Every resource follows the same contract:
  GET    /{resource}?q=&is_active=&page=&page_size=  -> Page[Out]  (<x>.read)
  GET    /{resource}/{id}                             -> Out        (<x>.read)
  POST   /{resource}                                  -> 201 Out    (<x>.manage, Idempotency-Key)
  PATCH  /{resource}/{id}  (version for concurrency)  -> Out        (<x>.manage, Idempotency-Key)
There is no hard delete: records are deactivated with PATCH {"is_active": false}.
"""

import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel

from app.api.deps import DbSession, require, writer
from app.api.v1.routers._common import Listing, to_page
from app.core.permissions import P
from app.schemas.common import Page
from app.schemas.master import (
    CategoryCreate,
    CategoryOut,
    CategoryUpdate,
    CrateTypeCreate,
    CrateTypeOut,
    CrateTypeUpdate,
    GradeCreate,
    GradeOut,
    GradeUpdate,
    PartnerCreate,
    PartnerOut,
    PartnerUpdate,
    ProductCreate,
    ProductOut,
    ProductUpdate,
    ShelfLifeCreate,
    ShelfLifeOut,
    ShelfLifeUpdate,
)
from app.services import master as svc
from app.services.context import Actor
from app.services.idempotency import WriteContext


def _no_filters() -> dict[str, Any]:
    return {}


def resource_router(
    *,
    prefix: str,
    tag: str,
    resource: svc.Resource[Any],
    out: type[BaseModel],
    create: type[BaseModel],
    update: type[BaseModel],
    read_perm: P,
    manage_perm: P,
    filters: Callable[..., dict[str, Any]] = _no_filters,
) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=[tag])
    Reader = Annotated[Actor, Depends(require(read_perm))]
    Manager = Annotated[WriteContext, Depends(writer(manage_perm))]
    Filters = Annotated[dict[str, Any], Depends(filters)]

    @router.get("", response_model=Page[out])  # type: ignore[valid-type]
    def list_items(db: DbSession, _: Reader, params: Listing, extra: Filters) -> Any:
        rows, total = resource.list(
            db, q=params.q, is_active=params.is_active, page=params.page,
            page_size=params.page_size, **extra,
        )  # fmt: skip
        return to_page(out, rows, total, params)

    @router.get("/{item_id}", response_model=out)
    def get_item(item_id: uuid.UUID, db: DbSession, _: Reader) -> Any:
        return out.model_validate(resource.get(db, item_id))

    @router.post("", response_model=out, status_code=status.HTTP_201_CREATED)
    def create_item(body: create, w: Manager) -> Response:  # type: ignore[valid-type]
        return w.run(201, lambda: out.model_validate(resource.create(w, body)))

    @router.patch("/{item_id}", response_model=out)
    def update_item(item_id: uuid.UUID, body: update, w: Manager) -> Response:  # type: ignore[valid-type]
        return w.run(200, lambda: out.model_validate(resource.update(w, item_id, body)))

    return router


def _product_filters(
    category_id: Annotated[uuid.UUID | None, Query()] = None,
) -> dict[str, Any]:
    return {"category_id": category_id}


def _shelf_life_filters(
    product_id: Annotated[uuid.UUID | None, Query()] = None,
    category_id: Annotated[uuid.UUID | None, Query()] = None,
    grade_id: Annotated[uuid.UUID | None, Query()] = None,
) -> dict[str, Any]:
    return {"product_id": product_id, "category_id": category_id, "grade_id": grade_id}


routers = [
    resource_router(
        prefix="/product-categories", tag="products", resource=svc.categories,
        out=CategoryOut, create=CategoryCreate, update=CategoryUpdate,
        read_perm=P.PRODUCTS_READ, manage_perm=P.PRODUCTS_MANAGE,
    ),
    resource_router(
        prefix="/products", tag="products", resource=svc.products,
        out=ProductOut, create=ProductCreate, update=ProductUpdate,
        read_perm=P.PRODUCTS_READ, manage_perm=P.PRODUCTS_MANAGE, filters=_product_filters,
    ),
    resource_router(
        prefix="/product-grades", tag="products", resource=svc.grades,
        out=GradeOut, create=GradeCreate, update=GradeUpdate,
        read_perm=P.GRADES_READ, manage_perm=P.GRADES_MANAGE,
    ),
    resource_router(
        prefix="/shelf-life-rules", tag="products", resource=svc.shelf_life,
        out=ShelfLifeOut, create=ShelfLifeCreate, update=ShelfLifeUpdate,
        read_perm=P.SHELF_LIFE_READ, manage_perm=P.SHELF_LIFE_MANAGE, filters=_shelf_life_filters,
    ),
    resource_router(
        prefix="/crate-types", tag="products", resource=svc.crate_types,
        out=CrateTypeOut, create=CrateTypeCreate, update=CrateTypeUpdate,
        read_perm=P.CRATE_TYPES_READ, manage_perm=P.CRATE_TYPES_MANAGE,
    ),
    resource_router(
        prefix="/suppliers", tag="partners", resource=svc.suppliers,
        out=PartnerOut, create=PartnerCreate, update=PartnerUpdate,
        read_perm=P.SUPPLIERS_READ, manage_perm=P.SUPPLIERS_MANAGE,
    ),
    resource_router(
        prefix="/customers", tag="partners", resource=svc.customers,
        out=PartnerOut, create=PartnerCreate, update=PartnerUpdate,
        read_perm=P.CUSTOMERS_READ, manage_perm=P.CUSTOMERS_MANAGE,
    ),
]  # fmt: skip
