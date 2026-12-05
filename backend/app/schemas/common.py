import re
import uuid
from typing import Annotated

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field


def _strip(v: object) -> object:
    return v.strip() if isinstance(v, str) else v


def _blank_to_none(v: object) -> object:
    if isinstance(v, str):
        v = v.strip()
        return v or None
    return v


def _upper(v: object) -> object:
    return v.strip().upper() if isinstance(v, str) else v


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _email(v: str | None) -> str | None:
    if v is None:
        return None
    v = v.lower()
    if not _EMAIL_RE.match(v):
        raise ValueError("Enter a valid email address")
    return v


#: Master-data code / SKU: normalized to upper case. Letters, digits, '-' and '_'.
Code = Annotated[
    str,
    BeforeValidator(_upper),
    Field(min_length=1, max_length=32, pattern=r"^[A-Z0-9][A-Z0-9_-]{0,31}$"),
]
#: Location segment code: letters and digits only (segments are joined with '-').
LocationCode = Annotated[
    str, BeforeValidator(_upper), Field(min_length=1, max_length=12, pattern=r"^[A-Z0-9]{1,12}$")
]
Name = Annotated[str, BeforeValidator(_strip), Field(min_length=1, max_length=150)]
OptStr = Annotated[str | None, BeforeValidator(_blank_to_none)]
OptText = Annotated[str | None, BeforeValidator(_blank_to_none), Field(max_length=2000)]
Phone = Annotated[
    str | None,
    BeforeValidator(_blank_to_none),
    Field(max_length=40, pattern=r"^[0-9+()\-.\s]{3,40}$"),
]
Email = Annotated[str, BeforeValidator(_strip), AfterValidator(_email), Field(max_length=254)]
OptEmail = Annotated[
    str | None, BeforeValidator(_blank_to_none), AfterValidator(_email), Field(max_length=254)
]


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Page[T](BaseModel):
    items: list[T]
    total: int
    page: int
    page_size: int


class VersionedUpdate(BaseModel):
    """Base for PATCH bodies. `version` enables optimistic concurrency (409 if stale)."""

    model_config = ConfigDict(extra="forbid")
    version: int | None = Field(default=None, ge=1)


class StrictCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Ref(ORMModel):
    id: uuid.UUID
    code: str
    name: str
