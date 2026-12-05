"""Warehouses and locations. All reads and writes are limited to the actor's warehouses."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import DbSession, require, writer
from app.api.v1.routers._common import Listing, to_page
from app.core.permissions import P
from app.schemas.common import Page
from app.schemas.master import (
    LocationCreate,
    LocationOut,
    LocationUpdate,
    WarehouseCreate,
    WarehouseOut,
    WarehouseUpdate,
)
from app.services import warehouses as svc
from app.services.context import Actor
from app.services.idempotency import WriteContext

router = APIRouter(tags=["warehouses"])

WhReader = Annotated[Actor, Depends(require(P.WAREHOUSES_READ))]
WhManager = Annotated[WriteContext, Depends(writer(P.WAREHOUSES_MANAGE))]
LocReader = Annotated[Actor, Depends(require(P.LOCATIONS_READ))]
LocManager = Annotated[WriteContext, Depends(writer(P.LOCATIONS_MANAGE))]


@router.get("/warehouses", response_model=Page[WarehouseOut])
def list_warehouses(db: DbSession, actor: WhReader, params: Listing) -> Page[WarehouseOut]:
    rows, total = svc.list_warehouses(
        db,
        actor,
        q=params.q,
        is_active=params.is_active,
        page=params.page,
        page_size=params.page_size,
    )
    return to_page(WarehouseOut, rows, total, params)


@router.get("/warehouses/{warehouse_id}", response_model=WarehouseOut)
def get_warehouse(warehouse_id: uuid.UUID, db: DbSession, actor: WhReader) -> WarehouseOut:
    return WarehouseOut.model_validate(svc.get_warehouse(db, actor, warehouse_id))


@router.post("/warehouses", response_model=WarehouseOut, status_code=status.HTTP_201_CREATED)
def create_warehouse(body: WarehouseCreate, w: WhManager) -> Response:
    return w.run(201, lambda: WarehouseOut.model_validate(svc.create_warehouse(w, body)))


@router.patch("/warehouses/{warehouse_id}", response_model=WarehouseOut)
def update_warehouse(warehouse_id: uuid.UUID, body: WarehouseUpdate, w: WhManager) -> Response:
    return w.run(
        200, lambda: WarehouseOut.model_validate(svc.update_warehouse(w, warehouse_id, body))
    )


@router.get("/locations", response_model=Page[LocationOut])
def list_locations(
    db: DbSession,
    actor: LocReader,
    params: Listing,
    warehouse_id: Annotated[uuid.UUID | None, Query()] = None,
    parent_id: Annotated[uuid.UUID | None, Query()] = None,
    location_type: Annotated[Literal["ZONE", "RACK", "BIN", "QUARANTINE"] | None, Query()] = None,
) -> Page[LocationOut]:
    rows, total = svc.list_locations(
        db, actor, warehouse_id=warehouse_id, parent_id=parent_id, location_type=location_type,
        q=params.q, is_active=params.is_active, page=params.page, page_size=params.page_size,
    )  # fmt: skip
    return Page[LocationOut](
        items=svc.to_location_out(db, rows),
        total=total,
        page=params.page,
        page_size=params.page_size,
    )


@router.get("/locations/{location_id}", response_model=LocationOut)
def get_location(location_id: uuid.UUID, db: DbSession, actor: LocReader) -> LocationOut:
    return svc.to_location_out(db, [svc.get_location(db, actor, location_id)])[0]


@router.post("/locations", response_model=LocationOut, status_code=status.HTTP_201_CREATED)
def create_location(body: LocationCreate, w: LocManager) -> Response:
    return w.run(201, lambda: svc.to_location_out(w.db, [svc.create_location(w, body)])[0])


@router.patch("/locations/{location_id}", response_model=LocationOut)
def update_location(location_id: uuid.UUID, body: LocationUpdate, w: LocManager) -> Response:
    return w.run(
        200, lambda: svc.to_location_out(w.db, [svc.update_location(w, location_id, body)])[0]
    )
