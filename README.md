# InvTrack Industrial

Smart perishable inventory and supply-chain management for fruit processing and storage, starting with oranges.

Supplier → PO → Goods Receiving → QC & Grading → Batch & Label → Putaway → Inventory → Customer Order → FEFO/FIFO allocation → Pick & Scan → Dispatch → Reports.

**Current version:** 0.9.0 (release candidate). Phase 8 (audit, security hardening, performance fixes, deployment artifacts, backup/restore) is complete; the system is ready for a supervised pilot, not yet declared production-ready. Start with [docs/INVTRACK_COMPLETE_PROJECT_GUIDE.md](docs/INVTRACK_COMPLETE_PROJECT_GUIDE.md). Phase 7 added the installable PWA and offline sync; Phases 1–6 provide identity, RBAC, audit, master data, purchasing, receiving, quality, batches, putaway, the inventory ledger, stock control, sales, picking, dispatch, dashboards, alerts and reports. See [docs/phase-roadmap.md](docs/phase-roadmap.md).

## Stack

| Layer | Technology |
|---|---|
| Frontend | React 19, TypeScript, Vite, Tailwind CSS v4, shadcn/ui, React Router, TanStack Query, react-hook-form + zod, Recharts, Dexie (IndexedDB), vite-plugin-pwa (Workbox); Vitest + fake-indexeddb for tests |
| Backend | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic, psycopg 3, Argon2id, PyJWT |
| Database | Supabase PostgreSQL (private schema `invtrack`, reached only through the API). Local dev and tests use PostgreSQL 17 in Docker |

## Repository layout

```
backend/    FastAPI app (app/), Alembic migrations, pytest suite, CLI (app/cli.py)
frontend/   React application
docs/       architecture, workflow, database design, decisions, roadmap, phase-1 … phase-6
```

## Prerequisites
- Node.js 24+
- [uv](https://docs.astral.sh/uv/) (`python -m pip install --user uv`). It provisions Python 3.12 for `backend/` automatically.
- Docker Desktop, for the local PostgreSQL.

## 1. Local database (development and tests)

```bash
docker run -d --name invtrack-postgres-dev \
  -e POSTGRES_USER=invtrack -e POSTGRES_PASSWORD=invtrack_dev_only -e POSTGRES_DB=invtrack_dev \
  -p 127.0.0.1:54329:5432 --restart unless-stopped postgres:17-alpine
docker exec invtrack-postgres-dev psql -U invtrack -d invtrack_dev -c "CREATE DATABASE invtrack_test"
```
These credentials are local-only and bound to 127.0.0.1. Never reuse them anywhere else.

## 2. Backend

```bash
cd backend
cp .env.example .env      # set DATABASE_URL and JWT_SECRET (see comments in the file)
python -m uv sync         # creates backend/.venv with Python 3.12
python -m uv run alembic upgrade head
python -m uv run python -m app.cli create-superadmin --email you@company.com --name "Your Name"
python -m uv run uvicorn app.main:app --reload --port 8000
```

- Local `DATABASE_URL`: `postgresql+psycopg://invtrack:invtrack_dev_only@127.0.0.1:54329/invtrack_dev`
- There is **no default account**. `create-superadmin` prompts for the password, or reads `INVTRACK_BOOTSTRAP_PASSWORD`.
- API docs: http://127.0.0.1:8000/api/docs. Health: `/health`, `/api/v1/health`, `/api/v1/health/ready`.

Checks:
```bash
python -m uv run pytest -q                    # needs the Docker DB (TEST_DATABASE_URL overrides)
python -m uv run ruff check . && python -m uv run ruff format --check .
python -m uv run mypy app tests
```

## 3. Frontend

```bash
cd frontend
cp .env.example .env.local    # optional; defaults work for local dev
npm install
npm run dev                   # http://localhost:5173 (/api is proxied to :8000)
npm run check                 # type check + lint + production build
```

## Using Supabase instead of the local database
1. In Supabase, go to **Connect** and copy the **Session pooler** URL (port 5432). Do not use the Transaction pooler (port 6543).
2. Change the scheme to `postgresql+psycopg://`, append `?sslmode=require`, and set the result as `DATABASE_URL` in `backend/.env`.
3. Run `python -m uv run alembic upgrade head`, then `create-superadmin`.
4. Check that `GET /api/v1/health/ready` returns `"database": "ok"`.

## Configuration
- `backend/.env.example` documents every server setting: database, JWT and session lifetimes, lockout, password policy, cookie security, CORS and logging.
- `frontend/.env.example` documents the public build-time settings (`VITE_API_BASE_URL`, timeout, dev proxy target).
- `.env` and `.env.*` files are git-ignored. Never put secrets in `VITE_*` variables, because they are embedded in the browser bundle.

## Ground rules
- Creating a PO or verifying a GRN never changes inventory. Stock starts at putaway, and only `InventoryService` writes the ledger and balances.
- `inventory_movements` and `audit_logs` are append-only: the database rejects edits.
- Every write request carries an `Idempotency-Key` header.
- Crates and kg are tracked independently. Net weight is always measured.
- Storage is UTC. Business dates use Asia/Karachi.
- Permissions are enforced by the API on every request. The UI only hides what the user can't do.

## Documentation
- [Architecture](docs/architecture.md)
- [Business workflow](docs/workflow.md)
- [Database design](docs/database-design.md)
- [Phase 1: identity & master data](docs/phase-1.md): auth flow, RBAC, audit, endpoints, test results
- [Phase 2: procurement & receiving](docs/phase-2.md): PO/GRN lifecycles, weight and variance rules, endpoints, test results
- [Phase 3: quality, batches & inventory](docs/phase-3.md): inspection rules, batches, labels, putaway, ledger, stock buckets, test results
- [Phase 4: inventory operations & stock control](docs/phase-4.md): transfers, adjustments, stock counts, wastage, ledger rules, test results
- [Phase 5: sales, reservations, picking & dispatch](docs/phase-5.md): FEFO/FIFO algorithm, reservations, picking, dispatch, traceability, test results
- [Phase 6: dashboard, alerts & analytics](docs/phase-6.md): metric definitions, alert rules and evaluation, reports, test results
- [Phase 7: offline & sync](docs/phase-roadmap.md): supported operations, tests, manual test guide (architecture in [architecture.md section 8](docs/architecture.md))
- [Complete project guide](docs/INVTRACK_COMPLETE_PROJECT_GUIDE.md): how to run and deploy, Phase 8 audit and hardening, backup and recovery, test results, acceptance checklist
- [Decision log](docs/decisions.md)
- [Phase roadmap](docs/phase-roadmap.md)
