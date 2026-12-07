"""Product photos and barcode checks (migration 0010).

  PUT    /products/{id}/image          raw JPEG / PNG / WebP body -> Product   (products.manage)
  DELETE /products/{id}/image          -> Product                               (products.manage)
  GET    /products/{id}/image?size=    the stored JPEG (full or thumb)           (products.read)
  GET    /product-barcodes/check?code=&product_id=   is this barcode free?      (products.read)

The image is sent as the request body itself (Content-Type image/jpeg, image/png or image/webp),
not as a multipart form: no extra upload library is needed and the body is the file's bytes.
"""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response

from app.api.deps import DbSession, require, writer
from app.core.permissions import P
from app.models.master import Product
from app.schemas.common import RequiredBarcode
from app.schemas.master import BarcodeCheck, ProductOut
from app.services import crud, product_barcodes, product_images
from app.services.context import Actor
from app.services.idempotency import WriteContext

router = APIRouter(tags=["products"])

Reader = Annotated[Actor, Depends(require(P.PRODUCTS_READ))]
Manager = Annotated[WriteContext, Depends(writer(P.PRODUCTS_MANAGE))]


async def _body(request: Request) -> bytes:
    return await request.body()  # already read (and cached) by the writer dependency


RawBody = Annotated[bytes, Depends(_body)]
IMAGE_BODY = {
    "required": True,
    "content": {
        t: {"schema": {"type": "string", "format": "binary"}}
        for t in ("image/jpeg", "image/png", "image/webp")
    },
}


@router.put(
    "/products/{product_id}/image",
    response_model=ProductOut,
    openapi_extra={"requestBody": IMAGE_BODY},
    responses={413: {"description": "Image too large"}, 415: {"description": "Not JPG/PNG/WebP"}},
)
def upload_image(product_id: uuid.UUID, request: Request, body: RawBody, w: Manager) -> Response:
    """Add or replace the product's photo."""
    return product_images.replace(w, product_id, body, request.headers.get("content-type"))


@router.delete("/products/{product_id}/image", response_model=ProductOut)
def delete_image(product_id: uuid.UUID, w: Manager) -> Response:
    """Remove the product's photo."""
    return product_images.remove(w, product_id)


@router.get(
    "/products/{product_id}/image",
    response_class=Response,
    responses={200: {"content": {"image/jpeg": {}}}, 404: {"description": "No image"}},
)
def get_image(
    product_id: uuid.UUID,
    db: DbSession,
    _: Reader,
    size: Annotated[Literal["full", "thumb"], Query()] = "full",
) -> Response:
    """The product's photo as JPEG. Its URL changes with every new image (`v=` the image key),
    so the browser may cache it."""
    product = crud.get_or_404(db, Product, product_id, "Product")
    data = product_images.read(product, thumb=size == "thumb")
    return Response(
        data,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=86400", "Content-Disposition": "inline"},
    )


@router.get("/product-barcodes/check", response_model=BarcodeCheck)
def check_barcode(
    db: DbSession,
    _: Reader,
    code: Annotated[RequiredBarcode, Query(max_length=64)],
    product_id: Annotated[uuid.UUID | None, Query(description="The product being edited")] = None,
) -> BarcodeCheck:
    """Whether a barcode can be registered for a product: free, already registered for this
    product, or assigned to another product (which one). Read-only."""
    return product_barcodes.check(db, code, product_id)
