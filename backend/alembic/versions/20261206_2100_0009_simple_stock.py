"""simple stock: barcode, minimum stock, direct stock in/out, dealer prices

Simplified InvTrack (university stock system). Additive only: nothing is dropped or deleted.

- products: barcode (unique when set), unit, min_stock_level, reorder_qty.
- batches: unit_price (purchase price per unit). The links to grade / PO / GRN / inspection
  become optional so a batch can be created directly by Stock In; batches created through the
  existing receiving + quality workflow still carry them.
- inventory_movements: two new movement types, STOCK_IN (increase) and STOCK_OUT (decrease).
- supplier_prices: new table. A dealer's price for a product; every change is a new row, so it
  is also the price history.

Downgrade refuses (with a clear message) while data created by the simplified system exists,
instead of silently deleting it.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-06 21:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "invtrack"

#: Batch columns that become optional (they stay set for workflow-created batches).
OPTIONAL_BATCH_LINKS = (
    "grade_id",
    "po_id",
    "po_item_id",
    "grn_id",
    "grn_item_id",
    "inspection_id",
    "inspection_result_id",
)

_INCREASE_OLD = "'PUTAWAY', 'QUARANTINE_PLACEMENT', 'TRANSFER_IN', 'ADJUSTMENT_INCREASE', 'RECONCILIATION_INCREASE'"
_DECREASE_OLD = (
    "'TRANSFER_OUT', 'ADJUSTMENT_DECREASE', 'RECONCILIATION_DECREASE', 'WASTAGE', 'DISPATCH'"
)


def _movement_checks(increase: str, decrease: str) -> None:
    op.drop_constraint(
        op.f("ck_inventory_movements_movement_type_valid"), "inventory_movements", schema=S
    )
    op.drop_constraint(
        op.f("ck_inventory_movements_delta_sign_matches_type"), "inventory_movements", schema=S
    )
    op.create_check_constraint(
        op.f("ck_inventory_movements_movement_type_valid"),
        "inventory_movements",
        f"movement_type IN ({increase}, {decrease})",
        schema=S,
    )
    op.create_check_constraint(
        op.f("ck_inventory_movements_delta_sign_matches_type"),
        "inventory_movements",
        f"(movement_type IN ({increase}) AND crates_delta >= 0 AND kg_delta >= 0)"
        f" OR (movement_type IN ({decrease}) AND crates_delta <= 0 AND kg_delta <= 0)",
        schema=S,
    )


def upgrade() -> None:
    # --- products ------------------------------------------------------------------------
    op.add_column("products", sa.Column("barcode", sa.String(length=64), nullable=True), schema=S)
    op.add_column(
        "products",
        sa.Column("unit", sa.String(length=20), server_default="pcs", nullable=False),
        schema=S,
    )
    op.add_column(
        "products",
        sa.Column("min_stock_level", sa.Integer(), server_default="0", nullable=False),
        schema=S,
    )
    op.add_column(
        "products",
        sa.Column("reorder_qty", sa.Integer(), server_default="1", nullable=False),
        schema=S,
    )
    op.create_check_constraint(
        op.f("ck_products_barcode_format"),
        "products",
        "barcode IS NULL OR barcode ~ '^[!-~]{1,64}$'",
        schema=S,
    )
    op.create_check_constraint(
        op.f("ck_products_min_stock_level_nonneg"), "products", "min_stock_level >= 0", schema=S
    )
    op.create_check_constraint(
        op.f("ck_products_reorder_qty_positive"), "products", "reorder_qty > 0", schema=S
    )
    op.create_index(
        "uq_products_barcode",
        "products",
        ["barcode"],
        unique=True,
        schema=S,
        postgresql_where=sa.text("barcode IS NOT NULL"),
    )

    # --- batches -------------------------------------------------------------------------
    op.add_column(
        "batches",
        sa.Column("unit_price", sa.Numeric(precision=14, scale=2), nullable=True),
        schema=S,
    )
    op.create_check_constraint(
        op.f("ck_batches_unit_price_nonneg"),
        "batches",
        "unit_price IS NULL OR unit_price >= 0",
        schema=S,
    )
    for col in OPTIONAL_BATCH_LINKS:
        op.alter_column("batches", col, existing_type=sa.UUID(), nullable=True, schema=S)

    # --- inventory_movements: STOCK_IN / STOCK_OUT ---------------------------------------
    _movement_checks(f"{_INCREASE_OLD}, 'STOCK_IN'", f"{_DECREASE_OLD}, 'STOCK_OUT'")

    # --- supplier_prices -----------------------------------------------------------------
    op.create_table(
        "supplier_prices",
        sa.Column("supplier_id", sa.UUID(), nullable=False),
        sa.Column("product_id", sa.UUID(), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("recorded_by", sa.UUID(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.CheckConstraint("unit_price >= 0", name=op.f("ck_supplier_prices_unit_price_nonneg")),
        sa.ForeignKeyConstraint(
            ["product_id"],
            [f"{S}.products.id"],
            name=op.f("fk_supplier_prices_product_id_products"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["recorded_by"],
            [f"{S}.users.id"],
            name=op.f("fk_supplier_prices_recorded_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            [f"{S}.suppliers.id"],
            name=op.f("fk_supplier_prices_supplier_id_suppliers"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_supplier_prices")),
        schema=S,
    )
    op.create_index(
        "ix_supplier_prices_product_supplier",
        "supplier_prices",
        ["product_id", "supplier_id", "recorded_at"],
        unique=False,
        schema=S,
    )
    op.create_index(
        "ix_supplier_prices_supplier_id", "supplier_prices", ["supplier_id"], unique=False, schema=S
    )
    # Privileges: covered by the schema-wide default privileges set in the baseline migration.


def _refuse_if(sql: str, what: str) -> None:
    n = op.get_bind().execute(sa.text(sql)).scalar_one()
    if n:
        raise RuntimeError(
            f"Cannot downgrade 0009: {n} {what} created by the simplified stock system exist. "
            "Restore the pre-migration backup instead (nothing was deleted)."
        )


def downgrade() -> None:
    _refuse_if(
        f"SELECT count(*) FROM {S}.inventory_movements"
        " WHERE movement_type IN ('STOCK_IN', 'STOCK_OUT')",
        "stock movements",
    )
    _refuse_if(
        f"SELECT count(*) FROM {S}.batches WHERE "
        + " OR ".join(f"{c} IS NULL" for c in OPTIONAL_BATCH_LINKS),
        "directly received batches",
    )
    _refuse_if(f"SELECT count(*) FROM {S}.supplier_prices", "dealer prices")

    op.drop_index("ix_supplier_prices_supplier_id", table_name="supplier_prices", schema=S)
    op.drop_index("ix_supplier_prices_product_supplier", table_name="supplier_prices", schema=S)
    op.drop_table("supplier_prices", schema=S)

    _movement_checks(_INCREASE_OLD, _DECREASE_OLD)

    for col in OPTIONAL_BATCH_LINKS:
        op.alter_column("batches", col, existing_type=sa.UUID(), nullable=False, schema=S)
    op.drop_constraint(op.f("ck_batches_unit_price_nonneg"), "batches", schema=S)
    op.drop_column("batches", "unit_price", schema=S)

    op.drop_index(
        "uq_products_barcode",
        table_name="products",
        schema=S,
        postgresql_where=sa.text("barcode IS NOT NULL"),
    )
    op.drop_constraint(op.f("ck_products_reorder_qty_positive"), "products", schema=S)
    op.drop_constraint(op.f("ck_products_min_stock_level_nonneg"), "products", schema=S)
    op.drop_constraint(op.f("ck_products_barcode_format"), "products", schema=S)
    op.drop_column("products", "reorder_qty", schema=S)
    op.drop_column("products", "min_stock_level", schema=S)
    op.drop_column("products", "unit", schema=S)
    op.drop_column("products", "barcode", schema=S)
