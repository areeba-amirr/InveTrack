# InvTrack Industrial: Architecture

## 1. System overview

```
┌──────────────────────────── Browser (PWA) ────────────────────────────┐
│ React 19 + TypeScript + Vite                                          │
│ Tailwind CSS v4 + shadcn/ui · React Router · TanStack Query · Recharts│
│                                                                       │
│  lib/api      typed fetch client (base URL from VITE_API_BASE_URL,    │
│               Idempotency-Key on every write, timeout, error kinds)   │
│  lib/scanner  USB keyboard-wedge barcode input            (Phase 3–4) │
│  lib/offline  Dexie/IndexedDB cache + outbox + sync         (Phase 7) │
└──────────────────────────────┬────────────────────────────────────────┘
                               │ HTTPS · JSON · /api/v1 · JWT (Phase 1)
┌──────────────────────────────▼────────────────────────────────────────┐
│ FastAPI (Python 3.12)                                                 │
│  api/v1/routers  → HTTP only: validation (Pydantic), auth, RBAC       │
│  services        → business rules, transaction boundaries             │
│     InventoryService: the ONLY writer of stock_movements and          │
│                       inventory_balances (row locks, no negatives)    │
│     AllocationService (FEFO/FIFO) · SyncService (idempotent replay)   │
│  models          → SQLAlchemy 2.0 ORM, schema "invtrack"              │
│  core            → settings, security, permissions, logging, time     │
└──────────────────────────────┬────────────────────────────────────────┘
                               │ psycopg 3 · SQLAlchemy pool · Alembic
┌──────────────────────────────▼────────────────────────────────────────┐
│ PostgreSQL 17 (Docker Compose "db"): schema "invtrack" (private)      │
└───────────────────────────────────────────────────────────────────────┘
```

## 2. Principles

1. **One entry point for data.** The browser talks only to FastAPI and never to the database. Database credentials exist only in server-side `.env` files (the root `.env` for Docker Compose, `backend/.env` for manual runs).
2. **The ledger is the truth.** `stock_movements` is append-only, and `inventory_balances` is a cached current state updated in the same transaction. See [database-design.md](database-design.md).
3. **Thin routers, rich services.** Routers parse, authorize and delegate. Services own the rules and the commit/rollback.
4. **Idempotent writes.** Every POST/PUT/PATCH/DELETE carries an `Idempotency-Key` UUID. A retry with the same key returns the original result. Offline sync (Phase 7) builds on this.
5. **UTC storage, Karachi business time.** `timestamptz` is stored in UTC. "Today", reports and business dates use `Asia/Karachi` (`app/core/time.py`).
6. **Two quantities, always.** Crates (`integer`) and kg (`numeric(12,3)`) are tracked independently. Net weight is measured, never derived from crate count.

## 3. Backend layout

```
backend/
├─ app/
│  ├─ main.py               app factory: logging, middleware, CORS, routers, /health
│  ├─ core/
│  │  ├─ config.py          Settings (pydantic-settings, reads backend/.env)
│  │  ├─ logging.py         console logging with request id
│  │  ├─ middleware.py      X-Request-ID, access log, JSON 500s
│  │  └─ time.py            utcnow(), business_today(), business-day bounds
│  ├─ db/
│  │  ├─ base.py            Declarative Base (schema invtrack, naming convention), mixins
│  │  └─ session.py         engine, sessionmaker, get_db dependency
│  ├─ api/
│  │  ├─ deps.py            DbSession, IdempotencyKey dependencies
│  │  └─ v1/routers/        health.py (more per phase)
│  ├─ models/ schemas/ services/ utils/
├─ alembic/                 env.py (schema-aware), versions/0001 baseline
└─ tests/
```

### Endpoints

Phase 1 endpoints (auth, users, roles, audit, master data) are listed in [phase-1.md](phase-1.md#5-api-endpoints-apiv1). Health endpoints:

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Unversioned liveness probe for load balancers |
| GET | `/api/v1/health` | Liveness, plus version, server UTC time and business date (used by clients for clock-skew checks) |
| GET | `/api/v1/health/ready` | Readiness: database `ok`, `unavailable` or `not_configured`. Never throws |
| GET | `/api/docs` | OpenAPI UI (disabled in production) |

### Request handling
- Each request gets an `X-Request-ID`, either the client's (if safe) or a generated one. It is echoed in the response and included in every log line.
- Unhandled errors return `{"detail": "Internal server error", "request_id": …}` and never a stack trace.
- CORS allows only the origins listed in `CORS_ORIGINS`, and only the required headers (`Authorization`, `Content-Type`, `Idempotency-Key`, `X-Request-ID`).

### Database connectivity
- psycopg 3 driver (`postgresql+psycopg://`), `pool_pre_ping`, and a short connect timeout.
- Server-side prepared statements are disabled, so it's safe behind poolers.
- `search_path=invtrack,public` and session `timezone=UTC`.
- Alembic keeps its version table in `invtrack`, and manages only tables in that schema (any other schemas in the database are ignored).

## 4. Frontend layout

```
frontend/src/
├─ main.tsx                 providers: Theme, TanStack Query, Tooltip, Router
├─ app/
│  ├─ router.tsx            routes (placeholders for future modules)
│  ├─ navigation.ts         sidebar groups/items in workflow order + phase
│  └─ layout/               AppLayout (top bar), AppSidebar (collapsible; sheet on mobile)
├─ components/              PageHeader, BackendStatus, ModulePlaceholder, NotFoundPage
│  └─ ui/                   shadcn/ui components (generated; do not hand-edit)
├─ features/dashboard/      structural dashboard preview
├─ hooks/                   use-online-status, use-mobile
├─ lib/
│  ├─ api/                  config, client, health queries, status helpers
│  ├─ offline/              (Phase 7)
│  ├─ scanner/              (Phase 3–4)
│  ├─ theme.tsx, theme-context.ts, utils.ts
└─ styles/globals.css       Tailwind + InvTrack theme tokens (light & dark)
```

### API access
- `VITE_API_BASE_URL` defaults to `/api/v1`. In development the Vite server proxies `/api` to `DEV_API_PROXY_TARGET` (default `http://127.0.0.1:8000`), so the browser stays same-origin.
- In production, set `VITE_API_BASE_URL` to the deployed API and add the site's origin to the backend's `CORS_ORIGINS`.
- `ApiError.kind` is `network`, `timeout` or `http`. `isUnreachable` also covers proxy 502/503/504, so the UI shows "Server unreachable" rather than a generic failure.

### Theme
Theme tokens are defined in `styles/globals.css`:
- Navy (slate-tinted) sidebar and surfaces
- Orange `primary` (brand)
- Green `success`, amber `warning` and red `destructive`, each with light and dark variants

## 5. Environment & security

| File | Holds | Committed? |
|---|---|---|
| `backend/.env.example` | Documented template | Yes |
| `backend/.env` | DB URLs, JWT secret | **No** (git-ignored) |
| `frontend/.env.example` | Documented template | Yes |
| `frontend/.env.local` | Public build-time values only (`VITE_*`) | **No** (git-ignored) |

Anything prefixed `VITE_` ends up in the browser bundle, so it must never contain secrets.

## 6. Local Docker setup

The application runs on local PostgreSQL 17 through Docker Compose (ADR-067); Supabase is not used. `docker-compose.yml` starts `db` (PostgreSQL, volume `invtrack_pgdata`, health check), `migrate` (one-shot `alembic upgrade head` after the database is healthy), `api` (starts only after the migration succeeded) and `web` (nginx: the built app plus a same-origin proxy of `/api` to `api:8000`). Settings come from the root `.env` (template: `.env.example`). Step-by-step instructions are in the README, under "Local Docker setup".

## 7. Insight layer (Phase 6)

- `services/analytics.py`: dashboard KPIs, distribution, movements, aging, expiry classes and valuation. All SQL aggregations, read-only, built on `services/stock.py` bucket definitions.
- `services/reports.py`: a registry of 11 report definitions (one SQL query each). Filtering, search, sorting, totals, pagination and CSV/PDF export are applied generically.
- `services/alert_engine.py`: rule evaluators that produce conditions, and an idempotent apply step (refresh, raise, auto-resolve). Runs are serialized with `pg_advisory_xact_lock`. It is called by `POST /alerts/evaluate` and `python -m app.cli evaluate-alerts`.
- `services/alerts.py`: alert lifecycle (acknowledge, resolve, dismiss) and rule configuration, with audit logging.
- Frontend: `features/dashboard`, `features/insight/{analytics,alerts,reports}.tsx`, `components/insight/common.tsx`, `lib/insight.ts`, and Recharts for charts.

## 8. Offline & synchronization (Phase 7)

**Principle.** PostgreSQL stays the single source of truth. A device never sends balances: it sends *intentions* (receive, inspect, put away, scan, pick, report a problem, dispatch). The server replays each one through the same service the online screen uses, under the user's *current* permissions, and decides.

```
 Offline Work page --enqueue--> IndexedDB outbox (client UUID, user, device, seq)
                                     |  online / resume / 30 s timer / Background Sync relay / "Sync now"
                                     v
  sync engine: /health > session > device > due items in order > POST /sync/push (max 25 per call)
                                     |                    per item, ONE transaction:
                                     |                    permission > dependency > existing service
                                     |                    > audit (request_id = sync:{id}) > idempotency record
                                     v                    > sync_operations row
  ACCEPTED -> Synchronized | REJECTED -> Rejected by server | CONFLICT -> Needs supervisor review
  BLOCKED -> waits for its parent | network/5xx -> PENDING with backoff -> FAILED after 8 tries
                                     v
  GET /sync/pull refreshes the read cache (scoped snapshot, labelled with its time)
```

**Backend.** `services/sync.py` (devices, push, classification, history, review), `services/sync_pull.py` (read-only snapshot built from the existing read services), `api/v1/routers/sync.py`. The only service change is that `quality.complete_inspection` accepts validated device-issued batch codes.

**Frontend.** `lib/offline/` holds `db.ts` (Dexie), `device.ts`, `outbox.ts`, `sync.ts` (a transport-agnostic engine), `transport.ts`, `cache.ts`, `session.ts`, `OfflineProvider.tsx` (triggers) and `labels.ts`. Pages live in `features/offline/` (Sync Center, Devices, Offline Data and the five Offline Work pages). Indicators are in `components/offline/`.

**What is cached, and why.**

| Where | What | Why |
|---|---|---|
| Service worker (Cache Storage) | Built JS/CSS/HTML, fonts, icons, manifest | So the app opens without a connection |
| Service worker | Nothing from `/api` | API data is user-specific; it is never cached by URL |
| IndexedDB `invtrack-user-{id}` | Products, grades, the user's warehouses and locations, open batches, stock balances, approved POs, verified lines awaiting QC, the user's picking tasks, picked lines awaiting dispatch | The data the offline pages need, scoped to the user's warehouses and permissions. Stock is shown as a snapshot "as of ..." and is flagged after 15 minutes |
| IndexedDB `invtrack-user-{id}` | Outbox and sync log | Work recorded offline, until the server decides on it |
| IndexedDB `invtrack-device` | Device id and code, offline batch counter, last user's public profile, pending-logout flag | Device identity, collision-free batch codes, offline resume |

Passwords, access and refresh tokens, and the JWT secret are never stored in browser storage. The access token stays in page memory; the refresh token is an HttpOnly cookie.

**Security and its limits.** Synchronization re-checks authentication, the device (it must be registered and active), permissions and warehouse scope for every transaction; a transaction can never be sent under another user. Signing out deletes the user's cache. Unsynchronized work stays in that user's own database and is only sent after the same user signs in again online. Browser storage is **not encrypted**: anyone with access to the unlocked OS account and the browser profile can read IndexedDB with developer tools. Shared tablets should therefore use a separate OS or browser profile per person, device disk encryption and screen lock. Offline resume relies on the device being in trusted hands for up to 14 days after the last online sign-in.

**Boundaries.** Offline mode covers temporary outages, not independent operation. Two devices cannot hold consistent stock while disconnected; the server resolves the race, and the loser becomes a conflict.
