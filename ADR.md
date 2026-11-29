# Architecture Decision Records

## 1. Python + Flask for the backend
Date: 2026-10-03
Status: Decided

Context: The app needs two small feature domains, a few HTML pages and SQLite. Python is the language I'm most comfortable explaining without notes.

Decision: Use Python 3 with Flask, Jinja templates for the pages, and the built-in `sqlite3` module instead of an ORM.

Alternatives considered: Django, rejected because its ORM, admin, auth and migrations are far more than two small domains need, and its project layout adds a lot I'd have to explain.

Consequences: Only one runtime dependency (Flask), and blueprints give each domain its own folder. The cost is that I write the SQL and the input validation myself, with no library to help.

## 2. Expenses and budgets as two separate modules with one seam
Date: 2026-10-04
Status: Decided
Context: The brief says each domain should be able to become its own service later. Budgets can't do anything useful without knowing what was spent, so the two domains have to exchange data somehow, and I want that to happen in exactly one place.
Decision: Each domain is its own package (`expenses/`, `budgets/`) with a `service.py` (logic plus SQL for its own table only) and a `routes.py` (a Flask blueprint). The budgets domain gets spending only by calling `expenses.service.totals_by_category(conn, month)`, and the same data is exposed as JSON at `GET /api/expenses/totals?month=YYYY-MM`.
Alternatives considered: One `models.py` and one `routes.py` for the whole app. It's less code today, but budget code would end up querying the expenses table directly, and splitting it later would mean untangling it. I also considered having budgets call the expenses HTTP API even now, but making HTTP calls from the app to itself adds error handling and slowness with no benefit while it's one process.
Consequences: Splitting later means replacing one function call in `budgets/service.py` with an HTTP call to `/api/expenses/totals`; the rest of budgets stays the same. The cost is that helpers both domains need (`utils.py`) will have to be copied into each service.

## 3. Each domain owns one table, linked only by category name
Date: 2026-10-03
Status: Superseded by 7
Context: Budgets need to know how much was spent per category, and that information lives in the expenses data. If the two tables were tied together with foreign keys, the budgets domain could never move to its own service later without dragging the expenses table along.
Decision: `expenses` and `budgets` are two separate tables in the same SQLite file, with no foreign key between them; they relate only through the `category` text, which both domains normalise to lowercase. Money is stored as integer cents (`amount_cents`, `monthly_limit_cents`).
Alternatives considered: A shared `categories` table referenced by a `category_id` foreign key from both tables. It would prevent near-duplicates like "Food" and "food", but it couples both domains to a third table and needs its own create/edit screens. I also rejected storing amounts as `REAL`, because floats give rounding errors on money (0.1 + 0.2 is not exactly 0.3).
Consequences: Either table can later move to its own database without changing the schema. The cost is that SQLite can't check that a budget's category matches real expenses, so a typo just creates a new category; lowercasing and trimming the name, plus a suggestion list in the form, keep that rare.

## 4. Unit-test the service layer hard, smoke-test the routes
Date: 2026-10-04
Status: Superseded by 9
Context: The brief asks for at least 70% coverage of the core business logic, and I had limited time. The logic that can actually get money wrong (parsing amounts, monthly totals, the 80% / over-budget rules) lives in `expenses/service.py`, `budgets/service.py` and `utils.py`, not in the Flask routes.
Decision: Write pytest unit tests that call the service functions directly against a fresh in-memory SQLite database (the `conn` fixture), aiming at full coverage there, including edge cases like exactly 80%, exactly at the limit, and "0.29" not becoming 28 cents. Routes only get a handful of smoke tests through Flask's test client.
Alternatives considered: Testing everything through HTTP requests with the test client. It would cover the routes as well, but every failure would be harder to trace, the tests would be slower, and checking a threshold like 80% through rendered HTML is clumsy. Mocking the database was also rejected: an in-memory SQLite runs the real SQL and is just as fast.
Consequences: Coverage on the services is close to 100% and the tests run in under a second. Thinner areas: templates and the `if __name__ == "__main__"` block aren't tested, and some error branches in the routes (a bad `month` on the HTML pages, an invalid budget form, deleting something that's already gone) are only checked by hand.

## 5. No login or user accounts (for now)
Date: 2026-10-04
Status: Decided
Context: Realistically, several flatmates would each want their own expenses. But adding accounts means a `users` table, password hashing, sessions, and a `user_id` column on both `expenses` and `budgets`, which would tie both domains to a third one before the first version works.
Decision: Don't build authentication. The first version is a single-user app that each person runs for themselves.
Alternatives considered: Flask-Login with a simple users table, rejected because it adds dependencies, a third domain both others would depend on, and security work (password storage, CSRF on every form) that I couldn't do properly in this assignment. HTTP basic auth through one environment variable password, rejected because it protects the app but still doesn't separate one flatmate's data from another's.
Consequences: Anyone who can reach the app can see and change all data, so it must not be exposed publicly until auth exists. Adding it later means a `user_id` column on both tables and a users service; I'd probably do that once the domains are split in Assignment 2.

## 6. The split: two services along the ADR-2 seam
Date: 2026-11-25

Status: Decided

Context: Assignment 2 turns the monolith into two services, each with its own container and its own database, talking over HTTP. In A1 (ADR-2) I put the seam at one function, `expenses.service.totals_by_category(conn, month)`, and already exposed the same data at `GET /api/expenses/totals`. The question was whether that seam still works once the two sides are separate processes, and what the budgets page should do when expenses is down.

Decision: Split exactly along ADR-2. The expenses service owns the `expenses` table and the budgets service owns the `budgets` table; each has its own database. The only thing that crosses the seam is one call from the budgets service to `GET {EXPENSES_URL}/api/expenses/totals?month=YYYY-MM`, which returns `{"month": ..., "totals": {category: cents}}`. This flow is server side: the browser asks budgets for the status, and budgets asks expenses for the spending (`expenses_client.py`). The call has a 3 second timeout (`EXPENSES_TIMEOUT_S`). If it fails or times out, budgets still answers 200 with the limits, `spending_available: false` and no spending figures, and the UI shows a notice with a "Try again" link. The UI calls each service directly for that service's own data (add/list/delete), with both URLs from `ui/config.js`. The seam held: the endpoint, its path and its response shape are the same as in A1, and inside budgets the function call became `fetch_totals()`.

Alternatives considered: Doing the combination in the browser (UI fetches totals from expenses and budgets from budgets, then works out the status), rejected because the 80% / over rules would move into JavaScript, and the brief wants at least one flow to cross the seam on the server. Returning 503 for the whole budgets status when expenses is down, rejected because the limits are budgets' own data and still useful on their own. Retrying the call to expenses inside budgets, rejected for now: with scale to zero the first call can take much longer than a few retries would cover, and the UI already retries GETs while a service is waking up. Keeping a copy of the expenses totals in the budgets database, rejected because it needs some way to keep the copy up to date (events or a broker, out of scope) and two copies that can disagree.

Consequences: The budgets page shows spending only when both services are up; with expenses stopped it degrades instead of failing. Each status request now costs one extra HTTP call. Nothing checks across the seam that a budget's category matches real expenses, as in A1 (ADR-3), because the two databases can't have a foreign key between them. `utils.py` is now copied into both services, which ADR-2 predicted; each copy keeps only the helpers that service uses. The money and month formatting moved from Jinja filters to `ui/api.js`, since the services only return JSON now.

## 7. Data and migrations: one SQL Server database per service
Date: 2026-11-26

Status: Decided

Context: In A1 both tables lived in one SQLite file and `schema.sql` ran with `CREATE TABLE IF NOT EXISTS` on every start (ADR-3). A2 needs one serverless Azure SQL database per service, each service reaching only its own, and a schema that changes in place once it holds data. This replaces ADR-3: the "two tables, one file" part no longer holds, while integer cents and the category-text link stay.

Decision: Each service has its own database (`expenses`, `budgets`) and its own login, which is a user in that database only. The schema is a folder of numbered SQL files per service (`services/<name>/migrations/001_init.sql`, ...), applied by my own small runner (`migrate.py`) when the service starts: it creates `schema_migrations` if needed, runs every file that isn't recorded there in name order, each file in one transaction, and records the file name. Applied files are never edited; a fix is a new file. The SQLite types were ported by hand: `INTEGER PRIMARY KEY` to `INT IDENTITY`, `TEXT` to `NVARCHAR(n)`, the ISO date text to `DATE`, so a month is now a date range instead of `substr()`. I did not import the A1 data: it was only test data in a SQLite file on my laptop, and there was no seed data. If there had been real data, I'd have exported each table and loaded it through each service's own POST endpoint, so the validation runs again. Recovery plan for a bad migration in production: migrations are forward-only. A file that fails is rolled back and not recorded, the new container doesn't start, and the CD health check fails the run, so I fix it in a new commit. A migration that ran but is wrong gets a corrective migration (the next number). If data was lost, Azure SQL keeps automatic backups, so I'd restore a copy of the database to a point in time just before the deploy and copy the rows back. To keep rolling back the image safe, migrations only add things (a new column with a default, a new table) and never drop or rename in the same release as the code that stops using them.

Alternatives considered: Alembic, rejected because it brings SQLAlchemy and an ORM-style setup to two services that use raw SQL with pymssql (ADR-1), and my runner is about 50 lines I can explain line by line. Recreating the tables on every deploy, rejected because it loses data, which the brief forbids. One shared database with two schemas, rejected because the brief requires a database per service and a login that can't see the other service's data. A foreign key from budgets to a categories table, rejected for the same reason as in ADR-3: it can't cross two databases.

Consequences: Referential integrity across the seam is gone completely. Nothing stops a budget for a category that has no expenses, or an expense in a category with no budget, and deleting every expense of a category leaves its budget in place. This is compensated in code rather than enforced: both services normalise the category the same way (`normalize_category()`), the expense form suggests existing categories, and the budgets page lists "spending without a budget" so mismatches are visible. Migrations run at startup, so a container that can't reach the database doesn't start (connections retry while a paused database resumes). Two copies of the runner must never run at once; that holds because each service runs with one gunicorn worker and at most one replica (ADR-8).

## 8. Serverless hosting on Azure
Date: 2026-11-29

Status: Decided

Context: The system has to run in my Azure for Students subscription, cost nothing while idle, and be deployed only by the pipeline. The brief fixes most of the shape (Container Apps Consumption, serverless Azure SQL, a storage static website), so the decisions left were how to define the infrastructure, which registry to use, and how the code copes with everything scaling to zero.

Decision: Everything lives in `rg-<prefix>`: a storage account with a static website for the UI, one Container Apps environment (with the Log Analytics workspace Azure creates for it) and two Container Apps, one logical SQL server with two serverless databases on the free offer (General Purpose, Gen5, 0.5 to 1 vCore, auto-pause after 60 minutes), and a user-assigned managed identity that GitHub Actions signs in as through OIDC, with Contributor on the resource group only. The infrastructure is defined by Azure CLI commands: `infra/setup.sh` runs once in Cloud Shell and creates the resources, the contained database users and the GitHub secrets; after that `deploy.yml` changes the apps on every merge. Images go to GitHub Container Registry. Each app runs with min 0 and max 1 replica. Cost model: Container Apps bills per vCPU-second and GiB-second while a replica runs, and has a monthly free grant; the databases cost nothing under the free offer; storage bills cents per GB; GHCR is free for public images; Log Analytics is free up to 5 GB a month. Idle, the system costs about nothing.

Alternatives considered: Bicep, which would be credited and would make the setup repeatable as one file, rejected for time: the setup runs once and I can explain the CLI commands one by one, while Bicep would be one more language to learn this week. Azure Container Registry, rejected because it has a fixed monthly cost and GHCR is free. Keeping one replica always on (min 1), rejected because it bills all day for an app nobody uses at night, and the brief asks for scale to zero.

Consequences: Scale to zero means cold starts on both layers. The first request after a quiet period starts the container (seconds) and may find the database paused (up to about a minute to resume, error 40613 or a pymssql 20002/20003 timeout). The code handles it: `db.connect()` retries with a growing wait (8 tries at startup, 3 per request, then a 503 "starting up" answer); the UI retries GETs up to 3 times and says the service is waking up; each page pings the other service's `/health` so both containers and databases wake together; and the deploy workflow keeps polling `/health` for about 6 minutes. Because budgets gives expenses only 3 seconds, the first budgets page after a long idle often shows "spending isn't available" until expenses is up, which is the designed degraded answer, and "Try again" fixes it. Migrations run at startup, which is safe only because there is at most one replica and one gunicorn worker (`preload_app`), so two runners can never race. ADR-5 still holds: the app is now public with no login, so I only put made-up data in it. Two risks I accept: the setup script and the portal can drift apart if someone changes things by hand, and when the free monthly vCore seconds run out the databases pause until the next month. At 100x traffic I'd change: max replicas above 1, which means moving migrations out of startup into a pipeline step before the new revision (or taking a lock in the database); a connection pool instead of one connection per request; min replicas 1 at least during the day to avoid cold starts; leaving the free offer for a provisioned or larger serverless tier; and caching the expenses totals in budgets for a short time, so one budgets page isn't always one extra call.

## 9. Pipeline and testing
Date: 2026-11-29

Status: Decided

Context: Every push has to be tested, and every merge to `main` deployed with no manual steps, but only if CI passed on the same commit. The A1 tests (ADR-4) used in-memory SQLite, which no longer matches production, and the split adds a network call that unit tests alone can't prove. This replaces ADR-4.

Decision: `ci.yml` runs on every push to a branch, on every pull request, and from `deploy.yml` (`workflow_call`). It gates on: ruff lint per service; pytest per service against a throwaway SQL Server container with a random sa password (never Azure SQL, which would wake up and bill); coverage of at least 70% per service on the core logic (`service.py`, `utils.py`, `expenses_client.py`, set in `.coveragerc`); `system.yaml` validated against `system.schema.json`; both OpenAPI documents validated; both images built through `docker compose`; and a cross-seam integration test. `deploy.yml` runs on push to `main` only (so only after a merged PR), calls CI first and deploys only if it passed (`needs: ci`). It pushes images tagged with the commit SHA, updates both Container Apps, uploads the UI with a generated `config.js`, and fails unless both `/health` endpoints answer 200 with the new SHA. The cross-seam test (`tests/integration/test_seam.py`) runs against the real compose stack: it adds expenses through the expenses API, sets a budget through the budgets API, and checks that the budgets status shows that spending. Then it stops the expenses container and checks that budgets answers 200 with `spending_available: false` in under 6 seconds. Inside the budgets unit tests, the expenses service is replaced by a stub (a monkeypatched `fetch_totals` or a fake `requests.get`) to cover every failure type quickly. The migration test replays 001, inserts rows, then applies 002 and checks the rows survived with `warning_percent` 80.

Alternatives considered: Only a stubbed expenses service for the seam test, rejected as the main test because the bug I actually hit (the DNS lookup of a stopped container hanging past the timeout) only shows up with real containers and a real network. A SQL Server "services:" container in the workflow, rejected because its password would have to be written in the workflow file or stored as a secret; starting it in a step lets me generate a random one. Running the integration test after deploy against Azure, rejected because it would write test data into the real databases and wake them on every run.

Consequences: CI takes a few minutes, because it starts SQL Server three times (once per service job, once in compose). The 70% gate counts only core logic, so a route without a test doesn't fail the build; the API tests cover the main routes anyway. Deliberately not tested: the UI JavaScript (checked by hand in the browser), anything specific to Azure (cold starts, OIDC, the real Azure SQL login), which only the post-deploy health check covers, and load or performance. A broken migration would be caught by CI (it runs every migration against a fresh database), but not a migration that is slow on a large table.

## 10. Not built: a gateway in front of the two services
Date: 2026-11-29

Status: Decided

Context: The browser calls two services on two different addresses, and both have to allow the UI's origin through CORS. A common answer is a third container, a gateway or reverse proxy, so the UI and both APIs share one address. The brief lists it as out of scope and limits the system to two service containers.

Decision: Don't build it. The UI gets both service URLs from `config.js`, and each service allows only the UI's origin through `CORS_ORIGINS`.

Alternatives considered: An nginx or Azure API Management gateway serving `/api/expenses/*` and `/api/budgets/*` under one host. That would remove CORS completely, hide the two Container App addresses, and give one place for logging, rate limiting and, later, login (ADR-5). It would also be a third container to build, deploy and keep warm, one more hop with its own cold start on every request, and a fixed cost if it were API Management.

Consequences: The two service addresses are public, and CORS has to stay right in both services, but the system has one moving part less and no extra cold start. It would be worth building once login exists (ADR-5), because checking the session in one place is simpler than in every service; once there are more than two or three services; or if the app needs one public domain or rate limiting against abuse.
