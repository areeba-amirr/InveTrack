"""baseline: private invtrack schema

Creates the application schema and locks it down so that Supabase's client-facing
roles (anon, authenticated) cannot reach it. All application data flows through FastAPI.
No business tables yet: those arrive in Phase 1 after the database design is signed off.

Revision ID: 0001
Revises:
Create Date: 2026-11-18
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS invtrack")
    op.execute("REVOKE ALL ON SCHEMA invtrack FROM PUBLIC")
    # Supabase roles only exist on Supabase; guard so this also runs on plain Postgres.
    op.execute(
        """
        DO $$
        DECLARE r text;
        BEGIN
          FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
              EXECUTE 'REVOKE ALL ON SCHEMA invtrack FROM ' || quote_ident(r);
              EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA invtrack REVOKE ALL ON TABLES FROM '
                      || quote_ident(r);
              EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA invtrack REVOKE ALL ON SEQUENCES FROM '
                      || quote_ident(r);
            END IF;
          END LOOP;
        END $$;
        """
    )


def downgrade() -> None:
    # Intentionally does not drop the schema: it would destroy all data.
    pass
