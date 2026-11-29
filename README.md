# Expense Tracker with Monthly Budgets

A small web app for logging everyday expenses and checking them against a
monthly budget per category ("groceries: 300 € a month, how much is left?").
It's built for students who share a flat and want a quick answer to "where did
the money go this month?".

**Live:** https://eragimovieu2024ui.z28.web.core.windows.net (the first request after a quiet period can take up
to a minute while Azure starts the containers and resumes the databases).

In Assignment 1 it was one Flask app with one SQLite file. In Assignment 2 it
is split along the seam from ADR-2 into two services, each with its own SQL
Server database, plus a static UI.

| Part | What it does | Folder | Owns |
|---|---|---|---|
| expenses service | Add / list / delete expenses, totals per category per month | `services/expenses/` | `expenses` database |
| budgets service | Monthly limit per category, % used, ok / warning (≥ 80% by default) / over, spending with no budget | `services/budgets/` | `budgets` database |
| UI | Two static pages that call both services from the browser | `ui/` | nothing |

The only call between the services: the budgets service asks
`GET /api/expenses/totals?month=YYYY-MM` on the expenses service, with a 3 s
timeout. If expenses doesn't answer, budgets still shows the limits and says
spending is unavailable (`ADR.md`, entry 6).

## Run everything locally

You need Docker Desktop. On an Apple Silicon Mac, turn on
*Settings → General → Use Rosetta for x86_64/amd64 emulation*, because SQL
Server only has an amd64 image.

```bash
git clone https://github.com/eragimovieu/expense-tracker
cd expense-tracker
docker compose up --build
```

Then open http://localhost:8080. The first start takes a minute or two (SQL
Server image, then the two service images).

What happens on `docker compose up`:

1. `sqlserver` starts and becomes healthy.
2. `db-init` runs `db/init.sql` once: it creates the `expenses` and `budgets`
   databases and one login per service, then exits.
3. `expenses` and `budgets` start. Each one applies its own migrations from
   `services/<name>/migrations/` and records them in `schema_migrations`.
4. `ui` (stock `nginx:alpine`, no Dockerfile) serves the files in `ui/`.

Data is kept in the `sqldata` volume, so `docker compose down` and `up` again
keeps it. `docker compose down -v` deletes it.

To see what happens when one service is down:

```bash
docker compose stop expenses     # budgets page: limits only, with a notice
docker compose start expenses
```

The passwords in `docker-compose.yml` only exist in this local container.
Azure uses different ones, stored as GitHub secrets.

## Run a single service

With compose (it also starts SQL Server and `db-init`, which it depends on):

```bash
docker compose up --build expenses     # http://localhost:8001/health
docker compose up --build budgets      # works without expenses, see above
```

Without Docker for the service itself (SQL Server still from compose):

```bash
docker compose up -d sqlserver db-init
cd services/expenses
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export DATABASE_URL="mssql://expenses_app:LocalDev-Expenses-1@localhost:1433/expenses"
gunicorn --config gunicorn.conf.py "app:create_app()"
```

## Configuration (environment variables)

expenses service:

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8001` | Port gunicorn listens on |
| `DATABASE_URL` | none (secret) | `mssql://user:password@host:1433/database` |
| `CORS_ORIGINS` | `http://localhost:8080,http://127.0.0.1:8080` | Origins allowed to call it from a browser (the UI) |
| `GIT_SHA` | `dev` | Version shown by `/health` |

budgets service: the same four (default `PORT` is `8002`), plus

| Variable | Default | Meaning |
|---|---|---|
| `EXPENSES_URL` | `http://localhost:8001` | Base URL of the expenses service |
| `EXPENSES_TIMEOUT_S` | `3` | Timeout of the whole call to expenses (including the DNS lookup), in seconds |

The UI reads the two service URLs from `ui/config.js`.

## API

expenses service (`services/expenses`):

| Method | Path | What it does |
|---|---|---|
| GET | `/api/expenses?month=YYYY-MM` | Expenses of the month |
| POST | `/api/expenses` | Add one: `{"amount": "12.50", "category": "groceries", "description": "", "spent_on": "2026-11-25"}` |
| DELETE | `/api/expenses/<id>` | Delete one (204, or 404) |
| GET | `/api/expenses/totals?month=YYYY-MM` | `{category: cents}` for the month (called by budgets) |
| GET | `/api/expenses/categories` | Categories used so far |
| GET | `/health` | 200 `{"status": "ok", "db": "ok", "version": "<sha>"}`, or 503 |

budgets service (`services/budgets`):

| Method | Path | What it does |
|---|---|---|
| GET | `/api/budgets/status?month=YYYY-MM` | Budgets with spent / remaining / status, plus unbudgeted spending |
| POST | `/api/budgets` | Create or update: `{"category": "groceries", "monthly_limit": "300", "warning_percent": 80}` (`warning_percent` optional) |
| DELETE | `/api/budgets/<id>` | Remove one (204, or 404) |
| GET | `/health` | Same as above, for the budgets database |

`month` is optional and defaults to the current month. Amounts in answers are
in cents. Errors come back as `{"error": "message"}` with a 4xx/5xx status.
Every request is logged to stdout as one line: method, path, status, duration.

## Tests and coverage

Each service has its own tests. The ones that need a database use SQL Server;
the compose `sqlserver` works for that:

```bash
docker compose up -d sqlserver
cd services/budgets            # or services/expenses
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
export TEST_DATABASE_URL="mssql://sa:LocalDev-Sa-Password-1@localhost:1433/master"
ruff check .
pytest --cov=. --cov-report=term-missing --cov-fail-under=70
```

Without `TEST_DATABASE_URL` the database tests are skipped and only the pure
ones run. Coverage counts the core logic only (`service.py`, `utils.py`,
`expenses_client.py`, see `.coveragerc`); CI fails below 70% per service.

The cross-seam integration test runs against the whole stack, and stops the
expenses container on purpose:

```bash
docker compose up -d --build
pip install pytest requests
pytest tests/integration -v
```

## How deployment works

```
pull request ──► CI (ci.yml): ruff, pytest + coverage ≥ 70% per service,
                 system.yaml + OpenAPI checks, image builds, cross-seam test
merge to main ─► Deploy (deploy.yml): CI again, then
                 build + push ghcr.io/eragimovieu/expense-tracker-<service>:<commit sha>
                 sign in to Azure with OIDC (managed identity, no password)
                 update both Container Apps (image, env vars, DB URL as a secret)
                 write ui/config.js with the service URLs, upload ui/ to $web
                 wait until both /health answer 200 with the new sha
```

On Azure (resource group `rg-<prefix>`):

| Resource | Name | Notes |
|---|---|---|
| Storage account, static website | `<prefix without hyphens>ui` | the UI, public URL above |
| Container Apps environment | `<prefix>-env` | Consumption plan, with its Log Analytics workspace |
| Container Apps | `<prefix>-expenses`, `<prefix>-budgets` | min 0 / max 1 replica, external HTTPS ingress |
| SQL server | `<prefix>-sql` | firewall: Azure services only |
| SQL databases | `<prefix>-expenses-db`, `<prefix>-budgets-db` | serverless, free offer, auto-pause after 60 min |
| Managed identity | `<prefix>-github` | Contributor on the resource group, trusted only for `main` |

Database changes are numbered files in `services/<name>/migrations/`. Each
service applies the missing ones when it starts and records them in
`schema_migrations` (ADR-7). `002_add_warning_percent.sql` changed the budgets
table on Azure while it held data; existing rows got the default 80.

## Initial Azure setup (once)

Everything after this is done only by `deploy.yml`. In Azure Cloud Shell (Bash):

```bash
az account list -o table
az account set --subscription "<the active Azure for Students ID>"
curl -fsSLO https://raw.githubusercontent.com/eragimovieu/expense-tracker/main/infra/setup.sh
bash setup.sh
```

`infra/setup.sh` follows the steps of the A2 deployment guide and can be run
again if it stops halfway:

1. Reads the IE username from the signed-in account and builds the prefix
   (dots become hyphens); picks a region from the subscription's
   "Allowed resource deployment regions" policy.
2. Registers the providers (`Microsoft.App`, `Microsoft.OperationalInsights`,
   `Microsoft.Sql`, `Microsoft.Storage`, `Microsoft.ManagedIdentity`) and
   creates `rg-<prefix>`.
3. Creates the StorageV2 / Standard_LRS account and turns on the static
   website with `index.html`.
4. Creates the SQL server and the two serverless databases with
   `--use-free-limit true --free-limit-exhaustion-behavior AutoPause` (trying
   the next allowed region if the free offer isn't available), allows Azure
   services through the firewall, opens it to the Cloud Shell's IP only while
   it creates one contained user per database (`db_ddladmin`,
   `db_datareader`, `db_datawriter`), then closes it again.
5. Creates the Container Apps environment and both apps with the placeholder
   image, external ingress, min 0 / max 1 replicas.
6. Creates the managed identity `<prefix>-github`, gives it Contributor on the
   resource group, and adds federated credentials for
   `repo:eragimovieu/expense-tracker:ref:refs/heads/main` (by name and by
   numeric IDs).
7. Logs in with `gh` and sets the GitHub secrets `AZURE_CLIENT_ID`,
   `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `EXPENSES_DB_PASSWORD`,
   `BUDGETS_DB_PASSWORD` and the variables `PREFIX`, `RESOURCE_GROUP`,
   `UI_STORAGE`. The database passwords are generated by the script and only
   exist in GitHub secrets and in the databases; they are never printed.
8. Gives `amartini@faculty.ie.edu` and `bserra@faculty.ie.edu` the Reader role
   on the resource group.

After the first deploy, the two GHCR packages have to be made public once
(GitHub → Packages → package settings → visibility), otherwise Azure can't
pull them.

Logs: `az containerapp logs show -n <prefix>-budgets -g rg-<prefix> --tail 50`
(one line per request, plus the migration lines at startup).

## Secrets

No password or key is in the repository, the workflows or the history. Azure
sign-in uses OIDC; the database passwords are GitHub secrets passed to
Container Apps as secrets (`secretref:`). The passwords in
`docker-compose.yml` belong to the local throwaway SQL Server only. No
credential has leaked so far; if one did, I would rotate it within 24 hours,
update the GitHub secret and record what happened here.

## Project structure

```
services/expenses/   expenses service: app.py, routes.py, service.py, db.py,
                     migrate.py, migrations/, Dockerfile, requirements.txt
services/budgets/    budgets service: same layout, plus expenses_client.py
ui/                  static pages (index.html, budgets.html), config.js
db/init.sql          local only: databases and logins for compose
docker-compose.yml   the whole system locally
tests/integration/   cross-seam test against the compose stack
infra/setup.sh       one-time Azure setup
.github/workflows/   ci.yml (every push and PR), deploy.yml (main only)
system.yaml          machine-readable description of the system
openapi.yaml         one per service, in services/<name>/
ADR.md               architecture decision log
AI_USAGE.md          AI usage log
```

## Known limitations

- No login: anyone who can open the app sees all data (`ADR.md`, entry 5).
