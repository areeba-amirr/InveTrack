import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, model_validator

from app.schemas.common import (
    Code,
    LocationCode,
    Name,
    OptEmail,
    OptStr,
    OptText,
    ORMModel,
    Phone,
    Ref,
    StrictCreate,
    VersionedUpdate,
)


class AuditedOut(ORMModel):
    id: uuid.UUID
    is_active: bool
    version: int
    created_at: datetime
    updated_at: datetime


# ------------------------------------------------------------------ categories


class CategoryCreate(StrictCreate):
    code: Code
    name: Name
    description: OptText = None
    is_active: bool = True


class CategoryUpdate(VersionedUpdate):
    name: Name | None = None
    description: OptText = None
    is_active: bool | None = None


class CategoryOut(AuditedOut):
    code: str
    name: str
    description: str | None


# ------------------------------------------------------------------ crate types


class CrateTypeCreate(StrictCreate):
    code: Code
    name: Name
    description: OptText = None
    tare_weight_kg: Decimal = Field(gt=0, lt=1000, max_digits=8, decimal_places=3)
    is_active: bool = True


class CrateTypeUpdate(VersionedUpdate):
    name: Name | None = None
    description: OptText = None
    tare_weight_kg: Decimal | None = Field(
        default=None, gt=0, lt=1000, max_digits=8, decimal_places=3
    )
    is_active: bool | None = None


class CrateTypeOut(AuditedOut):
    code: str
    name: str
    description: str | None
    tare_weight_kg: Decimal


# ------------------------------------------------------------------ products


class ProductCreate(StrictCreate):
    sku: Code
    name: Name
    description: OptText = None
    category_id: uuid.UUID | None = None
    track_crates: bool = True
    track_weight: bool = True
    default_crate_type_id: uuid.UUID | None = None
    is_active: bool = True

    @model_validator(mode="after")
    def _units(self) -> "ProductCreate":
        if not (self.track_crates or self.track_weight):
            raise ValueError("Track at least one unit: crates and/or kilograms.")
        return self


class ProductUpdate(VersionedUpdate):
    name: Name | None = None
    description: OptText = None
    category_id: uuid.UUID | None = None
    track_crates: bool | None = None
    track_weight: bool | None = None
    default_crate_type_id: uuid.UUID | None = None
    is_active: bool | None = None


class ProductOut(AuditedOut):
    sku: str
    name: str
    description: str | None
    category: Ref | None
    track_crates: bool
    track_weight: bool
    default_crate_type: Ref | None


# ------------------------------------------------------------------ grades


class GradeCreate(StrictCreate):
    code: Code
    name: Annotated[str, BeforeValidator(str.strip), Field(min_length=1, max_length=80)]
    description: OptText = None
    is_rejection: bool = False
    sort_order: int = Field(default=0, ge=0, le=10000)
    is_active: bool = True


class GradeUpdate(VersionedUpdate):
    name: Annotated[str, BeforeValidator(str.strip), Field(min_length=1, max_length=80)] | None = (
        None
    )
    description: OptText = None
    is_rejection: bool | None = None
    sort_order: int | None = Field(default=None, ge=0, le=10000)
    is_active: bool | None = None


class GradeOut(AuditedOut):
    code: str
    name: str
    description: str | None
    is_rejection: bool
    sort_order: int


# ------------------------------------------------------------------ shelf life

DurationUnit = Literal["HOURS", "DAYS", "WEEKS"]


class ShelfLifeCreate(StrictCreate):
    product_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    grade_id: uuid.UUID | None = None
    duration_value: int = Field(gt=0, le=3650)
    duration_unit: DurationUnit = "DAYS"
    storage_conditions: OptStr = Field(default=None, max_length=200)
    notes: OptText = None
    is_active: bool = True

    @model_validator(mode="after")
    def _one_target(self) -> "ShelfLifeCreate":
        if (self.product_id is None) == (self.category_id is None):
            raise ValueError("Choose exactly one target: a product or a category.")
        return self


class ShelfLifeUpdate(VersionedUpdate):
    duration_value: int | None = Field(default=None, gt=0, le=3650)
    duration_unit: DurationUnit | None = None
    storage_conditions: OptStr = Field(default=None, max_length=200)
    notes: OptText = None
    is_active: bool | None = None


class SkuRef(ORMModel):
    id: uuid.UUID
    sku: str
    name: str


class ShelfLifeOut(AuditedOut):
    product: SkuRef | None
    category: Ref | None
    grade: Ref | None
    duration_value: int
    duration_unit: str
    storage_conditions: str | None
    notes: str | None
    #: Always true: values are configured estimates, not spoilage predictions.
    is_estimate: bool = True


# ------------------------------------------------------------------ partners


class PartnerCreate(StrictCreate):
    code: Code
    name: Name
    contact_person: OptStr = Field(default=None, max_length=120)
    phone: Phone = None
    email: OptEmail = None
    address: OptText = None
    is_active: bool = True


class PartnerUpdate(VersionedUpdate):
    name: Name | None = None
    contact_person: OptStr = Field(default=None, max_length=120)
    phone: Phone = None
    email: OptEmail = None
    address: OptText = None
    is_active: bool | None = None


class PartnerOut(AuditedOut):
    code: str
    name: str
    contact_person: str | None
    phone: str | None
    email: str | None
    address: str | None


# ------------------------------------------------------------------ warehouses


class WarehouseCreate(StrictCreate):
    code: Code
    name: Name
    address: OptText = None
    description: OptText = None
    is_active: bool = True


class WarehouseUpdate(VersionedUpdate):
    name: Name | None = None
    address: OptText = None
    description: OptText = None
    is_active: bool | None = None


class WarehouseOut(AuditedOut):
    code: str
    name: str
    address: str | None
    description: str | None


LocationType = Literal["ZONE", "RACK", "BIN", "QUARANTINE"]


class LocationCreate(StrictCreate):
    warehouse_id: uuid.UUID
    parent_id: uuid.UUID | None = None
    location_type: LocationType
    code: LocationCode
    name: OptStr = Field(default=None, max_length=120)
    description: OptText = None


class LocationUpdate(VersionedUpdate):
    name: OptStr = Field(default=None, max_length=120)
    description: OptText = None
    is_active: bool | None = None


class LocationOut(AuditedOut):
    warehouse_id: uuid.UUID
    parent_id: uuid.UUID | None
    location_type: str
    code: str
    full_code: str
    name: str | None
    description: str | None
    child_count: int = 0
