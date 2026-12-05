import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.common import OptText, Ref
from app.schemas.procurement import GradeRef, ProductRef, UserRef

Kg = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=3)]
Crates = Annotated[int, Field(ge=0, le=1_000_000)]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ======================================================================== inspections


class ResultIn(_In):
    grade_id: uuid.UUID
    crates: Crates | None = None
    kg: Kg | None = None
    rejection_reason: Annotated[str, Field(min_length=3, max_length=1000)] | None = None

    @model_validator(mode="after")
    def _something(self) -> Self:
        if not ((self.crates or 0) > 0 or (self.kg or 0) > 0):
            raise ValueError("Each grade line needs crates and/or kg greater than zero.")
        return self


class InspectionWrite(_In):
    inspected_at: datetime | None = Field(default=None, description="Defaults to now (UTC)")
    observations: OptText = None
    notes: OptText = None
    harvest_date: date | None = None
    supplier_best_before: date | None = Field(
        default=None, description="Actual date supplied by the supplier"
    )
    results: Annotated[list[ResultIn], Field(min_length=1, max_length=20)]
    #: Final inspection closes the GRN line; any remaining difference needs `variance_reason`.
    is_final: bool = False
    variance_reason: Annotated[str, Field(min_length=3, max_length=1000)] | None = None


class InspectionCreate(InspectionWrite):
    grn_item_id: uuid.UUID


class InspectionUpdate(InspectionWrite):
    version: Annotated[int, Field(ge=1)]


class CancelIn(_In):
    reason: Annotated[str, Field(min_length=3, max_length=1000)]


class ResultOut(BaseModel):
    id: uuid.UUID
    line_no: int
    grade: GradeRef
    is_rejection: bool
    crates: int | None
    kg: Decimal | None
    rejection_reason: str | None
    batch_id: uuid.UUID | None
    batch_code: str | None


class LineQty(BaseModel):
    """Crates and kg of one GRN line. A unit not tracked for the product is None."""

    received_crates: int | None
    received_kg: Decimal | None
    classified_crates: int | None
    classified_kg: Decimal | None
    accepted_crates: int | None
    accepted_kg: Decimal | None
    rejected_crates: int | None
    rejected_kg: Decimal | None
    remaining_crates: int | None
    remaining_kg: Decimal | None


class GRNLineRef(BaseModel):
    grn_id: uuid.UUID
    grn_number: str
    grn_item_id: uuid.UUID
    line_no: int
    po_id: uuid.UUID
    po_number: str
    received_at: datetime


class InspectionOut(BaseModel):
    id: uuid.UUID
    inspection_number: str
    status: Literal["DRAFT", "COMPLETED", "CANCELLED"]
    grn: GRNLineRef
    product: ProductRef
    supplier: Ref
    warehouse: Ref
    inspected_at: datetime
    inspector: UserRef | None
    observations: str | None
    notes: str | None
    harvest_date: date | None
    supplier_best_before: date | None
    is_final: bool
    unaccounted_crates: int | None
    unaccounted_kg: Decimal | None
    variance_reason: str | None
    results: list[ResultOut]
    totals: "InspectionTotals"
    #: Quantities of the whole GRN line (all completed inspections), for comparison.
    line: LineQty
    completed_at: datetime | None
    completed_by: UserRef | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    created_at: datetime
    version: int
    actions: list[str]


class InspectionTotals(BaseModel):
    accepted_crates: int
    accepted_kg: Decimal
    rejected_crates: int
    rejected_kg: Decimal


class InspectionListItem(BaseModel):
    id: uuid.UUID
    inspection_number: str
    status: Literal["DRAFT", "COMPLETED", "CANCELLED"]
    grn: GRNLineRef
    product: ProductRef
    supplier: Ref
    warehouse: Ref
    inspected_at: datetime
    inspector: UserRef | None
    is_final: bool
    totals: InspectionTotals


class PendingLine(BaseModel):
    grn: GRNLineRef
    product: ProductRef
    grade_ordered: GradeRef | None
    supplier: Ref
    warehouse: Ref
    qty: LineQty
    inspections: int
    draft_inspection_id: uuid.UUID | None


class QualitySummary(BaseModel):
    pending_lines: int
    draft_inspections: int
    completed_today: int
    accepted_kg_today: Decimal
    rejected_kg_today: Decimal


InspectionOut.model_rebuild()
