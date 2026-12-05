"""Human-readable document numbers, e.g. PO-2026-00042.

Counters live in `document_sequences`, one row per prefix and business year. The upsert
takes a row lock, so concurrent transactions get distinct numbers; if a transaction rolls
back its increment is rolled back too.
"""

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.time import business_today


def next_number(db: Session, prefix: str) -> str:
    year = business_today().year
    scope = f"{prefix}-{year}"
    value = db.execute(
        text(
            "INSERT INTO invtrack.document_sequences (scope, last_value) VALUES (:scope, 1) "
            "ON CONFLICT (scope) DO UPDATE "
            "SET last_value = invtrack.document_sequences.last_value + 1 "
            "RETURNING last_value"
        ),
        {"scope": scope},
    ).scalar_one()
    return f"{scope}-{value:05d}"


def next_value(db: Session, scope: str) -> int:
    """Next value of an arbitrary counter scope (row-locked upsert, rolls back with the tx)."""
    return int(
        db.execute(
            text(
                "INSERT INTO invtrack.document_sequences (scope, last_value) VALUES (:scope, 1) "
                "ON CONFLICT (scope) DO UPDATE "
                "SET last_value = invtrack.document_sequences.last_value + 1 "
                "RETURNING last_value"
            ),
            {"scope": scope},
        ).scalar_one()
    )
