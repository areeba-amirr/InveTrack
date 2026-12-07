"""product images + multiple barcodes per product

Additive only: nothing is dropped, deleted or rewritten.

- product_barcodes: new table. Every barcode a product is known by; an active barcode belongs to
  exactly one product (partial unique index). Removing a barcode deactivates its row.
- Every existing products.barcode is copied into product_barcodes (same product, same value), so
  existing barcodes keep scanning. products.barcode itself is KEPT: it stays the product's first
  (primary) barcode, maintained by the application, for backward compatibility.
- products: image_key / image_size_bytes / image_width / image_height / image_updated_at. The
  image file lives in the media folder (not in the database); only its key and metadata are here.

Downgrade refuses (with a clear message) while data that the old schema cannot hold exists:
extra barcodes beyond products.barcode, removed barcodes, or product images.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-07 12:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "invtrack"
IMAGE_COLUMNS = ("image_key", "image_size_bytes", "image_width", "image_height", "image_updated_at")


def upgrade() -> None:
    op.create_table(
        "product_barcodes",
        sa.Column("product_id", sa.UUID(), nullable=False),
        sa.Column("barcode", sa.String(length=64), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deactivated_by", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "barcode ~ '^[!-~]{1,64}$'", name=op.f("ck_product_barcodes_barcode_format")
        ),
        sa.CheckConstraint(
            "is_active OR deactivated_at IS NOT NULL",
            name=op.f("ck_product_barcodes_deactivated_when_inactive"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            [f"{S}.products.id"],
            name=op.f("fk_product_barcodes_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            [f"{S}.users.id"],
            name=op.f("fk_product_barcodes_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["deactivated_by"],
            [f"{S}.users.id"],
            name=op.f("fk_product_barcodes_deactivated_by_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_barcodes")),
        schema=S,
    )
    op.create_index(
        "uq_product_barcodes_active_barcode",
        "product_barcodes",
        ["barcode"],
        unique=True,
        schema=S,
        postgresql_where=sa.text("is_active"),
    )
    op.create_index(
        "ix_product_barcodes_product_id", "product_barcodes", ["product_id"], unique=False, schema=S
    )
    # Preserve every existing barcode (products.barcode is unique, so no conflicts are possible).
    op.execute(
        f"INSERT INTO {S}.product_barcodes (id, product_id, barcode, created_by)"
        f" SELECT gen_random_uuid(), id, barcode, updated_by FROM {S}.products"
        " WHERE barcode IS NOT NULL"
    )

    op.add_column("products", sa.Column("image_key", sa.String(length=32), nullable=True), schema=S)
    op.add_column("products", sa.Column("image_size_bytes", sa.Integer(), nullable=True), schema=S)
    op.add_column("products", sa.Column("image_width", sa.Integer(), nullable=True), schema=S)
    op.add_column("products", sa.Column("image_height", sa.Integer(), nullable=True), schema=S)
    op.add_column(
        "products",
        sa.Column("image_updated_at", sa.DateTime(timezone=True), nullable=True),
        schema=S,
    )
    # The key names the image file: 32 hex characters only, so it can never form another path.
    op.create_check_constraint(
        op.f("ck_products_image_key_format"),
        "products",
        "image_key IS NULL OR image_key ~ '^[0-9a-f]{32}$'",
        schema=S,
    )
    # Privileges: covered by the schema-wide default privileges set in the baseline migration.


def _refuse_if(sql: str, what: str) -> None:
    n = op.get_bind().execute(sa.text(sql)).scalar_one()
    if n:
        raise RuntimeError(
            f"Cannot downgrade 0010: {n} {what} exist that the previous schema cannot hold. "
            "Restore the pre-migration backup instead (nothing was deleted)."
        )


def downgrade() -> None:
    _refuse_if(
        f"SELECT count(*) FROM {S}.product_barcodes b JOIN {S}.products p ON p.id = b.product_id"
        " WHERE NOT b.is_active OR p.barcode IS DISTINCT FROM b.barcode",
        "additional or removed product barcodes",
    )
    _refuse_if(f"SELECT count(*) FROM {S}.products WHERE image_key IS NOT NULL", "product images")

    op.drop_constraint(op.f("ck_products_image_key_format"), "products", schema=S)
    for col in reversed(IMAGE_COLUMNS):
        op.drop_column("products", col, schema=S)
    op.drop_index("ix_product_barcodes_product_id", table_name="product_barcodes", schema=S)
    op.drop_index(
        "uq_product_barcodes_active_barcode",
        table_name="product_barcodes",
        schema=S,
        postgresql_where=sa.text("is_active"),
    )
    op.drop_table("product_barcodes", schema=S)
