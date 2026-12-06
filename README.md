# InvTrack Industrial

Smart perishable inventory and supply-chain management for fruit processing and storage, starting with oranges.

Supplier → PO → Goods Receiving → QC & Grading → Batch & Label → Putaway → Inventory → Customer Order → FEFO/FIFO allocation → Pick & Scan → Dispatch → Reports.

**Current version:** 0.9.0 (release candidate). Phase 8 (audit, security hardening, performance fixes, deployment artifacts, backup/restore) is complete; the system is ready for a supervised pilot, not yet declared production-ready. Start with [docs/INVTRACK_COMPLETE_PROJECT_GUIDE.md](docs/INVTRACK_COMPLETE_PROJECT_GUIDE.md). Phase 7 added the installable PWA and offline sync; Phases 1–6 provide identity, RBAC, audit, master data, purchasing, receiving, quality, batches, putaway, the inventory ledger, stock control, sales, picking, dispatch, dashboards, alerts and reports. See [docs/phase-roadmap.md](docs/phase-roadmap.md).

## Stack

| Layer | Technology |
|---|---|
| Frontend | React 19, TypeScript, Vite, Tailwind CSS v4, shadcn/ui, React Router, TanStack Query, react-hook-form + zod, Recharts, Dexie (IndexedDB), vite-plugin-pwa (Workbox); Vitest + fake-indexeddb for tests |
| Backend | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic, psycopg 3, Argon2id, PyJWT |
| Database | PostgreSQL 17 (private schema `invtrack`, reached only through the API), run locally in Docker |

## Repository layout

```
backend/    FastAPI app (app/), Alembic migrations, pytest suite, CLI (app/cli.py)
frontend/   React application
docs/       architecture, workflow, database design, decisions, roadmap, phase-1 … phase-6
```

## Local Docker setup (recommended)

This runs the complete application on your computer: the database, the backend API and the web app. You only need Docker. No other software, cloud account or AI tool is required.

### What runs

| Service | What it does | Reachable at |
|---|---|---|
| `db` | PostgreSQL 17. Stores all data in a Docker volume called `invtrack_pgdata`. | `localhost:54330`, for database tools only |
| `migrate` | Runs once at every start. Creates or updates the database tables (`alembic upgrade head`), then exits. If the tables are already up to date it does nothing. It never deletes data. | — |
| `api` | The FastAPI backend. Starts only after `migrate` has finished successfully. | http://localhost:8000/api/docs (API documentation) |
| `web` | The web app (nginx). Also forwards every `/api/...` request to the `api` service, so the browser only ever talks to one address. | **http://localhost:8080** |

### 1. Prerequisites

- **Docker Desktop** (Windows or macOS) or Docker Engine with the Compose plugin (Linux), **installed and running**. Check in a terminal:
  ```
  docker --version
  docker compose version
  ```
- **Git**, to download the project.
- About 3 GB of free disk space for the images.

On Windows, use **PowerShell** or **Windows Terminal** for the commands below.

### 2. Download the project

```
git clone <repository URL>
cd <project folder>
```

Replace `<repository URL>` with the project's GitHub URL, and `<project folder>` with the folder that `git clone` created.

### 3. Create your `.env` file

The project root contains `.env.example`. Copy it to a file called `.env` in the same folder:

| Windows PowerShell | macOS / Linux |
|---|---|
| `Copy-Item .env.example .env` | `cp .env.example .env` |

Open `.env` in a text editor and replace the two `CHANGE_ME` values:

- **`POSTGRES_PASSWORD`**: any password for your local database. **Use letters and digits only.**
- **`JWT_SECRET`**: a random string of at least 32 characters. To generate one:
  ```
  docker run --rm python:3.12-slim python -c "import secrets; print(secrets.token_urlsafe(48))"
  ```

Save the file. `.env` is ignored by Git, so your values are never committed.

### 4. Start the application

```
docker compose up --build
```

- The first start takes a few minutes, while Docker downloads and builds the images.
- Wait until the output stops scrolling, with lines from `web-1` and `api-1`.
- This command keeps running in the terminal. To run in the background instead, use `docker compose up --build -d`.

### 5. Open the application

| What | URL |
|---|---|
| **The application** | **http://localhost:8080** |
| API documentation | http://localhost:8000/api/docs |
| Health check | http://localhost:8080/api/v1/health/ready (shows `"database":"ok"`) |

### 6. Create the first admin account

There is **no default account and no default password**. While the application is running, open a **second terminal** in the project folder and run:

```
docker compose exec api python -m app.cli create-superadmin --email you@company.com --name "Your Name"
```

- It asks for a password twice. The password must be at least 10 characters, contain letters and digits, and differ from the email address.
- Then sign in at http://localhost:8080 with that email and password, and create other users from the **Users** page.
- This command creates only the **first** Super Admin. To add another one later, add `--allow-additional`.

### 7. Stop the application

- If it runs in the terminal: press **Ctrl+C**, then run `docker compose down`.
- If it runs in the background: `docker compose down`.

**Your data is kept.**

### 8. Start it again

```
docker compose up -d
```

- Add `--build` after pulling new code (`git pull`), so the images are rebuilt.
- Everything you created before is still there. Any new database migrations are applied automatically.

### 9. View logs

```
docker compose logs -f              # all services (Ctrl+C stops following)
docker compose logs -f api          # only the backend
docker compose logs migrate         # database migration output
docker compose ps                   # status of every service
```

### 10. How your data is kept: `down` vs `down -v`

All data lives in the Docker volume **`invtrack_pgdata`**. It survives stopping, restarting, rebuilding and rebooting.

| Command | Containers | Database data |
|---|---|---|
| `docker compose stop` | Stopped (not removed) | **Kept** |
| `docker compose down` | Removed | **Kept** |
| `docker compose down -v` | Removed | ⚠️ **DELETED PERMANENTLY** |

> ⚠️ **Never run `docker compose down -v` unless you want to erase all InvTrack data**: every user, order, batch and stock record. The `-v` flag deletes the database volume, and there is no undo. Use plain `docker compose down` to stop.

To keep a copy of the database (a backup file) before risky changes:
```
docker compose exec db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/invtrack.dump'
docker compose cp db:/tmp/invtrack.dump ./invtrack.dump
```

### 11. Troubleshooting

| Problem | Fix |
|---|---|
| `required variable POSTGRES_PASSWORD is missing a value` (or `JWT_SECRET`) | You have no `.env` file in the project root, or a value is empty. Repeat step 3. |
| `Bind for 0.0.0.0:8080 failed: port is already allocated` (or 8000 / 54330) | Another program uses that port. Set `WEB_PORT`, `API_PORT` or `DB_PORT` in `.env` to a free port (for example `WEB_PORT=8081`) and start again. Then open `http://localhost:<WEB_PORT>`. |
| `Cannot connect to the Docker daemon` / `error during connect` | Docker Desktop isn't running. Start it and wait until it says it's running. |
| The `migrate` service shows `Exited (1)`, or `api` never starts | Run `docker compose logs migrate`. A `password authentication failed` error usually means you changed `POSTGRES_PASSWORD` **after** the database was first created (see the next row). |
| You changed `POSTGRES_PASSWORD` and now the database rejects it | The password is set only when the database is first created. Put the original password back in `.env`. If the data doesn't matter, `docker compose down -v` (⚠️ deletes all data) followed by `docker compose up --build` starts fresh with the new password. |
| Sign-in says "Invalid email or password" right after setup | Create the first account (step 6). There is no default account. |
| Sign-in works but you're signed out again at once | Open the app at exactly `http://localhost:<WEB_PORT>`, not through port 8000. |
| Sign-in returns "Too many requests" | The sign-in attempt limit was reached. Wait one minute. |
| `create-superadmin`: `the input device is not a TTY` (Git Bash on Windows) | Run the command from PowerShell or Windows Terminal instead. |
| `frontend/src is missing` while building | Your copy of the project is incomplete. Run `git pull`, or clone the repository again. |
| The web page looks outdated after an update | Rebuild with `docker compose up --build -d`, then reload the page with Ctrl+F5. The app is an installable PWA, so the browser may keep the previous version until it reloads. |

## Manual development setup (without Docker for the app)

For working on the code with hot reload. The database still runs in Docker: start only the database service with `docker compose up -d db`. It listens on `localhost:54330`.

Additional prerequisites:
- Node.js 24+
- [uv](https://docs.astral.sh/uv/) (`python -m pip install --user uv`). It provisions Python 3.12 for `backend/` automatically.

### Backend

```bash
cd backend
cp .env.example .env      # set DATABASE_URL and JWT_SECRET (see comments in the file)
python -m uv sync         # creates backend/.venv with Python 3.12
python -m uv run alembic upgrade head
python -m uv run python -m app.cli create-superadmin --email you@company.com --name "Your Name"
python -m uv run uvicorn app.main:app --reload --port 8000
```

- `DATABASE_URL` for the Compose database: `postgresql+psycopg://invtrack:<POSTGRES_PASSWORD>@127.0.0.1:54330/invtrack`
- There is **no default account**. `create-superadmin` prompts for the password, or reads `INVTRACK_BOOTSTRAP_PASSWORD`.
- API docs: http://127.0.0.1:8000/api/docs. Health: `/health`, `/api/v1/health`, `/api/v1/health/ready`.
- Stop the `api` and `web` containers first (`docker compose stop api web`) if you run the backend on port 8000 yourself.

### Tests

The test suite needs its **own, separate** database, because every run rebuilds that database's schema from scratch. **Never point it at a database you care about.** Create one inside the Compose database once:

```bash
docker compose exec db sh -c 'createdb -U "$POSTGRES_USER" invtrack_test'
```

Then run the checks from `backend/`:
```bash
# macOS / Linux:   export TEST_DATABASE_URL=postgresql+psycopg://invtrack:<POSTGRES_PASSWORD>@127.0.0.1:54330/invtrack_test
# PowerShell:      $env:TEST_DATABASE_URL = "postgresql+psycopg://invtrack:<POSTGRES_PASSWORD>@127.0.0.1:54330/invtrack_test"
python -m uv run pytest -q
python -m uv run ruff check . && python -m uv run ruff format --check .
python -m uv run mypy app tests
```

### Frontend

```bash
cd frontend
cp .env.example .env.local    # optional; defaults work for local dev
npm install
npm run dev                   # http://localhost:5173 (/api is proxied to :8000)
npm run check                 # type check + lint + production build
```

## Configuration
- `.env.example` (project root) holds the settings for the Docker setup: database password, JWT secret and ports.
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
