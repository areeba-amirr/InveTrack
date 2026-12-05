"""Warehouses and the Zone → Rack → Bin hierarchy, scoped to the actor's warehouse access.

Warehouses or locations the actor cannot access are reported as "not found" (404), so their
existence is not revealed.
"""

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from app.models.inventory import InventoryBalance
from app.models.warehouse import PARENT_TYPE, Warehouse, WarehouseLocation
from app.schemas.master import (
    LocationCreate,
    LocationOut,
    LocationUpdate,
    WarehouseCreate,
    WarehouseUpdate,
)
from app.services import crud
from app.services.context import Actor
from app.services.errors import Forbidden, NotFound, Unprocessable
from app.services.idempotency import WriteContext

# ------------------------------------------------------------------ warehouses


def _scope(stmt: Any, actor: Actor, column: Any) -> Any:
    if actor.all_warehouses:
        return stmt
    return stmt.where(column.in_(actor.warehouse_ids or {uuid.UUID(int=0)}))


def list_warehouses(
    db: Session, actor: Actor, *, q: str | None, is_active: bool | None, page: int, page_size: int
) -> tuple[list[Warehouse], int]:
    stmt = _scope(select(Warehouse).order_by(Warehouse.name), actor, Warehouse.id)
    stmt = crud.apply_common_filters(
        stmt, Warehouse, q=q, search_cols=[Warehouse.code, Warehouse.name], is_active=is_active
    )
    return crud.paginate(db, stmt, page, page_size)


def get_warehouse(
    db: Session, actor: Actor, warehouse_id: uuid.UUID, *, lock: bool = False
) -> Warehouse:
    wh = db.get(Warehouse, warehouse_id, with_for_update={"of": Warehouse} if lock else None)
    if wh is None or not actor.can_access_warehouse(wh.id):
        raise NotFound("Warehouse not found.")
    return wh


def create_warehouse(w: WriteContext, body: WarehouseCreate) -> Warehouse:
    if not w.actor.all_warehouses:
        raise Forbidden("Only users with access to all warehouses can create warehouses.")
    return crud.create_entity(w, Warehouse(**body.model_dump()), "warehouse")  # type: ignore[no-any-return]


def update_warehouse(w: WriteContext, warehouse_id: uuid.UUID, body: WarehouseUpdate) -> Warehouse:
    wh = get_warehouse(w.db, w.actor, warehouse_id, lock=True)
    changes = body.model_dump(exclude_unset=True, exclude={"version"})
    for key in ("name", "is_active"):
        if key in changes and changes[key] is None:
            raise Unprocessable("This field cannot be empty.", field=key)
    return crud.update_entity(w, wh, "warehouse", changes, body.version)  # type: ignore[no-any-return]


# ------------------------------------------------------------------ locations


def _child_counts(db: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not ids:
        return {}
    rows = db.execute(
        select(WarehouseLocation.parent_id, func.count())
        .where(WarehouseLocation.parent_id.in_(ids))
        .group_by(WarehouseLocation.parent_id)
    ).all()
    return {r[0]: int(r[1]) for r in rows if r[0] is not None}


def to_location_out(db: Session, locs: list[WarehouseLocation]) -> list[LocationOut]:
    counts = _child_counts(db, [loc.id for loc in locs])
    return [
        LocationOut.model_validate(loc).model_copy(update={"child_count": counts.get(loc.id, 0)})
        for loc in locs
    ]


def list_locations(
    db: Session,
    actor: Actor,
    *,
    warehouse_id: uuid.UUID | None,
    parent_id: uuid.UUID | None,
    location_type: str | None,
    q: str | None,
    is_active: bool | None,
    page: int,
    page_size: int,
) -> tuple[list[WarehouseLocation], int]:
    if warehouse_id is not None:
        get_warehouse(db, actor, warehouse_id)  # 404 if not accessible
    stmt = _scope(
        select(WarehouseLocation).order_by(WarehouseLocation.full_code),
        actor,
        WarehouseLocation.warehouse_id,
    )
    stmt = crud.apply_common_filters(
        stmt,
        WarehouseLocation,
        q=q,
        search_cols=[WarehouseLocation.full_code, WarehouseLocation.name],
        is_active=is_active,
    )
    if warehouse_id:
        stmt = stmt.where(WarehouseLocation.warehouse_id == warehouse_id)
    if parent_id:
        stmt = stmt.where(WarehouseLocation.parent_id == parent_id)
    if location_type:
        stmt = stmt.where(WarehouseLocation.location_type == location_type)
    return crud.paginate(db, stmt, page, page_size)


def get_location(
    db: Session, actor: Actor, location_id: uuid.UUID, *, lock: bool = False
) -> WarehouseLocation:
    loc = db.get(
        WarehouseLocation, location_id, with_for_update={"of": WarehouseLocation} if lock else None
    )
    if loc is None or not actor.can_access_warehouse(loc.warehouse_id):
        raise NotFound("Location not found.")
    return loc


def create_location(w: WriteContext, body: LocationCreate) -> WarehouseLocation:
    db, actor = w.db, w.actor
    wh = get_warehouse(db, actor, body.warehouse_id)
    if not wh.is_active:
        raise Unprocessable("Cannot add locations to an inactive warehouse.", field="warehouse_id")

    expected_parent = PARENT_TYPE[body.location_type]
    parent: WarehouseLocation | None = None
    if expected_parent is None:
        if body.parent_id is not None:
            kind = "quarantine area" if body.location_type == "QUARANTINE" else "zone"
            raise Unprocessable(
                f"A {kind} sits directly in the warehouse and has no parent.", field="parent_id"
            )
    else:
        if body.parent_id is None:
            kind, parent_kind = body.location_type.lower(), expected_parent.lower()
            raise Unprocessable(
                f"A {kind} must be placed inside a {parent_kind}.", field="parent_id"
            )
        parent = db.get(WarehouseLocation, body.parent_id)
        if parent is None or parent.warehouse_id != wh.id:
            raise Unprocessable("Parent location not found in this warehouse.", field="parent_id")
        if parent.location_type != expected_parent:
            kind, parent_kind = body.location_type.lower(), expected_parent.lower()
            raise Unprocessable(
                f"A {kind} must be placed inside a {parent_kind}, "
                f"not a {parent.location_type.lower()}.",
                field="parent_id",
            )
        if not parent.is_active:
            raise Unprocessable("The parent location is inactive.", field="parent_id")

    full_code = f"{parent.full_code}-{body.code}" if parent else body.code
    loc = WarehouseLocation(
        warehouse_id=wh.id,
        parent_id=parent.id if parent else None,
        parent_type=parent.location_type if parent else None,
        location_type=body.location_type,
        code=body.code,
        full_code=full_code,
        name=body.name,
        description=body.description,
    )
    return crud.create_entity(w, loc, "warehouse_location")  # type: ignore[no-any-return]


def update_location(
    w: WriteContext, location_id: uuid.UUID, body: LocationUpdate
) -> WarehouseLocation:
    db = w.db
    loc = get_location(db, w.actor, location_id, lock=True)
    changes = body.model_dump(exclude_unset=True, exclude={"version"})
    if "is_active" in changes:
        if changes["is_active"] is None:
            raise Unprocessable("This field cannot be empty.", field="is_active")
        if changes["is_active"] is False and loc.is_active:
            active_children = db.scalar(
                select(func.count()).where(
                    WarehouseLocation.parent_id == loc.id, WarehouseLocation.is_active.is_(True)
                )
            )
            if active_children:
                raise Unprocessable(
                    f"Deactivate the {active_children} active location(s) inside it first."
                )
            stocked = db.scalar(
                select(func.count()).where(
                    InventoryBalance.location_id == loc.id,
                    (InventoryBalance.crates > 0) | (InventoryBalance.kg > 0),
                )
            )
            if stocked:
                raise Unprocessable(
                    "This location still holds stock. It can be deactivated once it is empty."
                )
        if changes["is_active"] is True and not loc.is_active and loc.parent_id:
            parent = aliased(WarehouseLocation)
            parent_active = db.scalar(select(parent.is_active).where(parent.id == loc.parent_id))
            if not parent_active:
                raise Unprocessable("Activate the parent location first.")
    return crud.update_entity(w, loc, "warehouse_location", changes, body.version)  # type: ignore[no-any-return]
