from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, Query
from pydantic import BaseModel

from app.schemas.common import Page


@dataclass
class ListParams:
    q: str | None
    is_active: bool | None
    page: int
    page_size: int


def list_params(
    q: Annotated[str | None, Query(max_length=100, description="Search text")] = None,
    is_active: Annotated[bool | None, Query(description="Filter by status; omit for all")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=500)] = 25,
) -> ListParams:
    return ListParams(q=q, is_active=is_active, page=page, page_size=page_size)


Listing = Annotated[ListParams, Depends(list_params)]


def to_page[T: BaseModel](
    schema: type[T], rows: list[Any], total: int, params: ListParams
) -> Page[T]:
    return Page[schema](  # type: ignore[valid-type]
        items=[schema.model_validate(r) for r in rows],
        total=total,
        page=params.page,
        page_size=params.page_size,
    )
