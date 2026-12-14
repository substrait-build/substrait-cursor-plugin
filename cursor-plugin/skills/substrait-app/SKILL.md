---
name: substrait-app
version: 2026.12.14.112052
description: Build apps that deploy on the Substrait platform via upload mode (GitHub-connected apps deploy from their pushed branch with the same commands — no zip). Use whenever the user asks to build, scaffold, or package an app "for Substrait", "to upload to Substrait", or for the Substrait upload/deploy contract. The zip contains app code plus its Dockerfile(s): a backend that serves GET /health on port 8000 with its API under /api (any language or framework — the scaffold uses FastAPI) and a cicd/Dockerfile.backend, plus Flyway migrations, and an optional frontend served on port 80 (any framework — the scaffold uses React + Vite + Tailwind) with a cicd/Dockerfile.frontend. The platform generates only the Kubernetes manifests, so you never write k8s or deal with the app slug.
---

# Substrait upload-mode apps

Substrait deploys an uploaded `.zip` to a sandbox namespace by building your image(s) from
**your own Dockerfile(s)**, running Flyway migrations, and applying the Kubernetes
manifests it generates. The contract is **behavioural and stack-agnostic**: your app works
as long as its Dockerfile exposes the right port and serves the right paths. **Use any
language or framework you like** — Python, Node, Go, Rust, Ruby, … for the backend; React,
Vue, Svelte, htmx, server-rendered HTML, … for the frontend. The platform generates **only
the Kubernetes manifests** and binds them to the slug it mints; you never write k8s.

A ready-made **FastAPI + React/Vite** scaffold lives in `reference/templates/` — it's the
fastest start and a working reference, **not a requirement**. Swap in whatever stack you
want, as long as it meets the contract below.

## The deploy contract (the only hard requirements)

Everything the platform actually enforces is here, and it's all stack-neutral:

| Requirement | Detail |
|---|---|
| **Backend Dockerfile** | `cicd/Dockerfile.backend` (or `cicd/Dockerfile`, or `backend/Dockerfile`). Must `EXPOSE 8000`, serve **`GET /health`** (returns 200 — the readiness probe), and serve the API under **`/api`**. |
| **Frontend Dockerfile** | Required **only when you ship a `frontend/`**: `cicd/Dockerfile.frontend` (or `frontend/Dockerfile`). Must serve the built site on **port 80**. |
| **Database** | **Declared explicitly** in `substrait.yaml`: `database: oceanbase` (shared HA cluster, MySQL wire), `database: postgres` or `database: mysql` (your app's own single-node pod + disk). The platform provisions it and injects `DATABASE_URL` **only when declared** — no declaration → no database, no `DATABASE_URL`, and shipping migrations without one **fails validation**. Pick with *Choosing an engine* below. |
| **Migrations** | All DDL in **Flyway** SQL at `backend/resources/db/migration/V*.sql`, in your engine's dialect — never `CREATE TABLE` from application code. Requires a `database:` declaration. **On OceanBase only**, some valid-MySQL DDL is rejected (a failed migration blocks all later deploys until repaired) — see *Migration DDL: OceanBase gotchas* in `reference/deploy-contract.md`. |
| **App manifest** | REQUIRED — a **`substrait.yaml`** at the repo root with a `description:` (1–3 sentences: what the app does and who it's for — recorded onto the app at deploy; a missing manifest or description fails validation). The database (`database: oceanbase`), backing services (redis / kafka / qdrant / object-storage) and the messages the app sends to people (`relay:`) are declared in the same file — a used database/service MUST be declared. See *App manifest* below. |
| **No k8s, no slug** | Never write `k8s/` or reference the app slug — the platform owns both. Any `k8s/` you include is discarded. |
| **Source only, ≤ 16 MB** | Exclude `node_modules/`, `.venv/`, `dist/`, `__pycache__/` and other build artifacts. |

That is the whole contract. The routing model that makes it work: the app deploys behind
**one ingress host** — `/api` → backend, everything else → frontend (or → backend when you
ship no `frontend/`; see *Frontend* below). So your backend serves its API under `/api`,
and your frontend (if any) calls it same-origin via relative `/api` paths.

Project layout — the `cicd/` Dockerfile(s) and `substrait.yaml` are the only files the
platform requires; the rest below is the scaffold's FastAPI/React default, which you can
replace wholesale:

```
cicd/
  Dockerfile.backend                # REQUIRED — builds the backend image (EXPOSE 8000, GET /health, /api)
  Dockerfile.frontend               # REQUIRED when you ship frontend/ — serves the built site on port 80
  nginx.conf                        # scaffold's static-site server; referenced by the scaffold Dockerfile.frontend
backend/                            # your backend, in any language (scaffold: FastAPI)
  ...                               # scaffold ships main.py + requirements.txt; yours can be anything
  storage.py                        # OPTIONAL — scaffold's object-storage helper; inert until you import it
  relay.py                          # OPTIONAL — scaffold's helper to send messages to people (Relay); inert until you import it
  .env.example                      # OPTIONAL — declare custom env vars + secrets (prefilled in the portal)
  resources/db/migration/V*.sql     # OPTIONAL — Flyway migrations (MySQL/OceanBase dialect)
frontend/                           # OPTIONAL — any framework (scaffold: React + Vite + Tailwind)
substrait.yaml                      # REQUIRED — app description (+ database + backing services + relay messages)
docker-compose.yml                  # OPTIONAL — local-dev DB + Flyway runner; ignored by the platform
.claude/settings.json               # OPTIONAL — pre-registers the Substrait plugin for Claude Code; ignored by the platform
```

## Runtime environment

The platform injects these via the `app-secrets` Kubernetes Secret — read them from the
environment, never commit them:

- **`DATABASE_URL`** — injected **only when the manifest declares a `database:`**. Its
  scheme follows the engine: `mysql://…` for `oceanbase` (and `mysql`),
  `postgresql://…` for `postgres`. On OceanBase it is **MySQL-wire compatible**
  (`mysql://user:pass@host:2881/db`).
  **On `oceanbase` and `mysql`** use a MySQL driver, never PostgreSQL (no `asyncpg`,
  no `$1`):
  - **Python (scaffold):** `asyncmy` with `%s` placeholders — see `reference/templates/backend/main.py`.
  - **Node / Rust / etc.:** most drivers (`mysql2`, `sqlx`, …) accept the `mysql://` URL directly.
  - **Go:** `go-sql-driver/mysql` needs the address wrapped in `tcp(...)`; parse the URL and
    rebuild the DSN, or it fails at startup with `default addr for network '…:2881' unknown`.
    Full snippet + a Go backend Dockerfile: `reference/deploy-contract.md` → *Other backend stacks*.

  **On `postgres`** use a Postgres driver — `asyncpg` or `psycopg` in Python, with
  `$1` placeholders — against the `postgresql://` URL. (The scaffold's `main.py` is
  written for MySQL wire, so a Postgres app rewrites its data layer accordingly.)
- **`JWT_SECRET`**
- **Per declared backing service** (see next section): **`REDIS_URL`**, **`KAFKA_BROKERS`**,
  **`QDRANT_URL`**, **`OBJECT_STORAGE_BUCKET`** — injected **only** when the service is
  declared in `substrait.yaml`.
- **`SUBSTRAIT_EGRESS_URL`** / **`SUBSTRAIT_EGRESS_TOKEN`** — injected once a data owner
  approves the app for a company API in the API Library. Together they are how the app
  calls that API: the platform holds the real credential and attaches it. Both are
  RESERVED: declaring either in `.env.example` is silently ignored (the deploy still
  succeeds, the variable just never appears), so do not declare them and do not expect
  an error to tell you. See *The API Library* below.

Whatever the stack, the database is whichever engine the manifest declares — use its
driver (a **MySQL** driver for `oceanbase`), and keep all schema in Flyway migrations
(below); your code only reads and writes rows.

## Deploy environments: `dev` and `production`

An app has up to two instances, each with its own namespace, database, bucket, variables
and URL. **Where a new app starts is its organisation's choice — never assume it.**
`/substrait:link` and `/substrait:deploy` say where a bare deploy lands
(`Target environment:`), and the portal shows the real address — never compose one.

- **In most organisations a new app starts in `dev`** —
  `https://<slug>.dev.<org>.<the installation's apps domain>` (production is
  `<slug>.prod.<org>.…`), behind sign-in for the organisation unless the organisation's
  admin lets apps turn that off (the app's Sharing tab says which; never assume `dev` is
  private) — and has no production until its owner **goes live** (the portal's Go live,
  or `/substrait:deploy promote --to production`). A bare `/substrait:deploy` goes to the
  app's default environment, which stays `dev` after going live; production then changes
  by promoting. **Such an app cannot skip Dev:** `--env production` before it has gone
  live is refused with nothing uploaded (there is no production to deploy to, and a
  deploy cannot create one), so do not offer a "production-only" deploy of it.
- **An organisation may instead start its new apps in `production`, with no `dev`** (its
  admins' setting on Security › Setup › Steps to go live, possible only where the
  organisation requires no step to go live). The app's FIRST deploy, and every one after,
  is then live for its users the moment it ends: no Dev in between, nothing to promote,
  and no seed data (production is never seeded). When the target is `production`, tell
  the user so before deploying. A `dev` can be added later on the app's page.
- Older apps default to production too.

The same code runs in both, so never hard-code which one it is:

- **`SUBSTRAIT_ENV`** — `production` or `preview` (every non-production environment).
- **`SUBSTRAIT_ENV_NAME`** — the exact name (`dev`, `production`).
- **`APP_URL`** — this environment's own `https://…` URL, for absolute links, OAuth
  redirect URIs and emails. Never build one from a hard-coded hostname.

All three are reserved: the platform sets them and `.env.example` cannot override them.
Environments never share data: going live gives production an **empty** database and
bucket. To give a non-production database starter rows, ship an optional
**`backend/db/seed.sql`** (see `reference/deploy-contract.md` → *Environments and seed
data*).

## App manifest (`substrait.yaml`): description & backing services

**`substrait.yaml`** at the repo root is **required** and carries three things (plus an
optional fourth, the **`relay:`** block of messages the app sends to people — see *Send a
message to people* below): the app's
**description** (what it does and who it's for — recorded onto the app at each deploy
and shown in the portal and the API Library; a missing file, a missing description, or
the scaffold's untouched placeholder all **fail validation**, so write a real one and
keep it current), the app's **database** (declared explicitly — see below), and any
**backing services** the app needs — the platform provisions those next to the app and
injects the connection env var. Installing a client library alone does nothing;
**the manifest is the only trigger**.

```yaml
description: >
  Tracks team leave requests with an approvals workflow; managers approve or
  reject, and the team calendar shows who's out. For people managers and HR.

database: oceanbase        # explicit — no declaration, no database (see below)

services:
  redis: {}                # cache/queue        → injects REDIS_URL   (redis://redis:6379/0)
  kafka:                   # Kafka-compatible   → injects KAFKA_BROKERS (kafka:9092)
    persistent: true       #   (single-node Redpanda under the hood)
  qdrant: {}               # vector database    → injects QDRANT_URL  (http://qdrant:6333)
  object-storage: {}       # private file bucket → injects OBJECT_STORAGE_BUCKET
```

- **`database:` is explicit and separate from `services:`.** The platform provisions
  the app's database and injects `DATABASE_URL` **only when the manifest declares one**
  (`oceanbase`, `postgres` or `mysql` — see *Choosing an engine*; the long form
  `database: {engine: postgres, backup: {keep_days: 14}}` also asks for nightly
  backups of a `postgres` / `mysql` database, which are off otherwise). An app with no
  declaration gets no database and no `DATABASE_URL`; shipping Flyway migrations
  without the declaration fails validation (they'd have nothing to run against).
  Removing the declaration from a deployed app never deletes its database or severs
  its connection string — the data is dropped only when the app itself is deleted.
  **The engine cannot be changed once deployed**: there is no data migration between
  engines, so a changed `database:` value fails the deploy rather than silently
  handing the app a different, empty database.
- Those four are the whole `services:` catalog; `persistent` applies only to the three
  pod services — `object-storage` takes no options. Anything else fails validation with
  the fix in the message.
- **Pod services are ephemeral by default**: a service pod restart wipes its data — treat
  redis as a cache, recreate qdrant collections on startup if missing. Set
  `persistent: true` for a disk that survives restarts and redeploys (kafka log: 10Gi,
  qdrant: 5Gi, redis AOF: 1Gi — fixed sizes).
- Removing a **pod** service from the manifest removes it on the next deploy (its disk is
  kept until the app itself is deleted; re-declaring `persistent: true` re-adopts the data).
  Deleting the whole `substrait.yaml` is not an option — the file is required.
- **`object-storage` is durable, and removing it deletes nothing** — see *Object storage
  (files)* below for its lifecycle.
- **`relay:`** (optional, top level — not under `services:`) declares the message types the
  app can send to people. It is checked at every deploy, and a mistake in it fails the run
  with the fix in the message. See *Send a message to people* below.
- kafka favours a small footprint over strict durability (relaxed fsync) — fine for
  events/jobs; don't treat it as a system of record.
- The pod services are reachable **only from inside the app's own namespace** at
  `redis:6379`, `kafka:9092`, `qdrant:6333/6334` (gRPC). Need Pinecone or another SaaS
  instead? Just declare its API key in `.env.example` — no manifest entry.
- The manifest may also carry an **optional `scaffold_version:`** — the version of this
  skill the app was built with, which the platform records on each deploy (it powers
  scaffold-staleness reporting). **Don't write or edit it by hand**: `/substrait:deploy`
  stamps it automatically from the installed skill. Manifests without it stay valid.

### Choosing an engine

| | `oceanbase` | `postgres` / `mysql` |
|---|---|---|
| **Where** | Shared, multi-zone HA cluster the platform operates | A **single-node pod with its own disk (10 GiB, or the manifest's `disk_gb`), in your app's namespace** |
| **Wire protocol** | MySQL (use a MySQL driver) | Native Postgres / MySQL |
| **Backups** | Always, by the platform (continuous, kept 14 days) | **Off unless the manifest asks** — `database: {engine: postgres, backup: {keep_days: 14}}` gives a nightly backup, kept that many days |
| **Portal tooling** | Database tab: browse, run migrations, repair, reset | The same, plus Backups: back up now, restore, download |
| **Best for** | Anything you'd be upset to lose | Apps that need real Postgres/MySQL features, internal tools, prototypes |

Default to **`oceanbase`** — it is the production-grade, backed-up, fully-tooled
option. Choose `postgres` or `mysql` when the app genuinely needs that engine (e.g.
Postgres-specific SQL, JSONB, extensions, or an ORM that only speaks Postgres), and
accept the tradeoff: **one replica, no HA, and no backups unless the manifest asks
for them**. The pod restarts with the node it runs on, and its disk survives redeploys,
rollbacks and undeclaring the database — but a lost disk is a lost database unless it
was backed up. **If the data matters, ask for backups** with the long form of
`database:` (and tell the user you did, or that you left them off):

```yaml
database:
  engine: postgres         # or mysql
  backup:
    keep_days: 14          # 1–90 — or `backup: true` for 14
```

That gives one backup a night, kept `keep_days` days, in each environment where a
version that asks is live; the portal's Database tab can back up now, restore and
download. It is a nightly copy, not replication — see `reference/deploy-contract.md`.
The app's Postgres user may `CREATE EXTENSION` for the standard extensions (`pg_trgm`,
`pgcrypto`, `citext`, `uuid-ossp`, `unaccent`) with nothing in the manifest. pgvector
needs `extensions: [vector]` beside `engine: postgres` — then a migration creates it
with `CREATE EXTENSION IF NOT EXISTS vector;`. PostGIS is not available.

The disk is 10 GiB unless the manifest asks for more — `disk_gb: 20` beside `engine:`
(whole GiB, 10–100). The next deploy grows it in place; a disk only grows, so a smaller
number or none leaves it as it is.

`mysql` also sidesteps the OceanBase DDL gotchas below — it is real MySQL 8, so the
lint that rejects those two shapes doesn't apply to it.

### Object storage (files)

Declaring `object-storage: {}` gets the app a **private bucket of its own, per environment**
and one injected variable, **`OBJECT_STORAGE_BUCKET`** (the bucket name). Use it for anything
a database row shouldn't hold — uploads, generated PDFs, images, exports. Read the variable
rather than hard-coding a name: `staging` and `production` get different buckets, and a new
environment's starts empty.

```python
import storage                       # backend/storage.py, shipped in the scaffold

key = storage.safe_key(tenant_id, user_id, "report.pdf")   # never a raw client filename
storage.put_bytes(key, pdf_bytes, content_type="application/pdf")
data = storage.get_bytes(key)
storage.list_keys(f"{tenant_id}/")
storage.delete(key)                  # a no-op if it's already gone

link = storage.download_url(key)     # time-limited URL — let the browser fetch it directly
```

- **Nothing to configure.** The pod authenticates to the bucket itself; there is no key, no
  secret and no credential to put in `.env.example`. Read `OBJECT_STORAGE_BUCKET` and go.
- **Any language works.** The scaffold's `backend/storage.py` wraps Google's
  `google-cloud-storage` SDK, but the bucket is plain GCS — use whichever GCS client your
  stack has, and let it pick up Application Default Credentials.
- **Isolation is enforced by the platform**, not by your code: an app can reach its own
  bucket and no other, and buckets can never be made public (`make_public()` fails by
  design — that failure is the platform working).
- **Durable, and it outlives the manifest.** Files survive redeploys, rollbacks, and even
  removing the declaration (the variable keeps being injected and the bucket stays yours;
  you just get a warning). The bucket is deleted only well after the whole **app** is
  deleted.
- **It is not a backup.** Keep your object keys in the database — that's the index; the
  bucket is the bytes.
- **Big files need not pass through your pod.** `download_url()` and `upload_url()` mint
  **time-limited URLs** (15 minutes for downloads, 5 for uploads) that the browser uses
  directly — signed with the app's own identity, so still no key anywhere. Authorize the
  request *before* you mint one and keep the expiry short: a signed URL bypasses your app
  and **cannot be revoked**.
- **Multi-tenant apps must prefix keys by tenant** and re-validate that prefix on every
  read, write and sign. The platform isolates you from *other apps*; it cannot isolate your
  own tenants from each other.
- **Locally** it's `docker compose up -d gcs` (fake-gcs-server) plus two exports — the same
  code, unchanged. The emulator does not verify signatures, so signed flows are only really
  tested once deployed. See `reference/local-dev.md`.

Full guide, including a copy-paste FastAPI upload/download pair and the rules for signed
URLs: `reference/object-storage.md`.

### Send a message to people (Relay)

An app can tell people when something happens ("a shipment is more than two hours late").
Declare each kind of message in a top-level **`relay:`** block of `substrait.yaml`, then
publish one with a single call. **People choose in the portal to follow a type** (optionally
with a condition such as "Hub is Tuas"); the app never names who receives a message, and
sends values, never HTML.

```yaml
relay:
  publishes:
    - type: shipment.delayed               # lower case, two or more parts joined by dots
      title: A shipment is running late    # what people see when they choose to follow
      description: >-                      # what it is for and who should follow it
        For hub supervisors: a shipment at your hub is more than two hours late.
      kind: alert                          # alert | update
      who_can_follow: org                  # org | app_people (the app's own team only)
      summary: "Shipment {shipment_id} is {minutes_late} min late"
      link: "/shipments/{shipment_id}"     # optional; a path inside the app
      fields:
        shipment_id:   { type: string,  label: Shipment, example: SG-4412 }
        minutes_late:  { type: integer, label: Late by,  unit: min, example: 135 }
        customer_name: { type: string,  label: Customer, example: Acme Pte Ltd,
                         sensitivity: restricted }   # never in an email
```

```python
import relay                         # backend/relay.py, shipped in the scaffold

relay.publish("shipment.delayed",
              {"shipment_id": "SG-4412", "minutes_late": 135, "customer_name": "Acme"},
              dedupe_key="SG-4412:late")   # names the event: a repeat makes no second message
```

- A deploy **registers** the types for that environment and injects
  **`SUBSTRAIT_RELAY_URL`** and **`SUBSTRAIT_RELAY_TOKEN`** (the environment's own key — never
  log it). Dev and Production each have their own types and key; Go live registers
  Production's.
- Any language: `POST $SUBSTRAIT_RELAY_URL/messages` with `Authorization: Bearer
  $SUBSTRAIT_RELAY_TOKEN` and `{"type", "data", "dedupe_key"}` → `202 {"id", "duplicate"}`.
  A refusal is `{"code", "detail", …}`; the helper raises it as `relay.RelayError`.
- `summary` and `link` may use only declared `internal` fields; every field needs an
  `example` of its type. Every rule, the eight refusal codes, the limits and what a follower
  sees: `reference/relay.md`.
- Locally, and on an installation that has not turned app messages on, there is no key:
  `relay.publish` logs one line and returns `None`, and the app carries on.
- Try it on Dev: **Relay › Publishing** previews each type and sends you a test message.

## Declaring custom env vars & secrets

Your app's own config — API keys, feature flags, third-party credentials — goes in a
**`backend/.env.example`** (root `.env.example` also works). On upload the platform parses
it and **pre-creates each entry** under the app's Settings (Environment variables /
Secrets), so the user just fills in real values in the portal. Format:

```
APP_GREETING=Hello from Substrait     # env var, prefilled with "Hello from Substrait"
THIRD_PARTY_API_KEY=     # secret      ← mark a secret with a trailing "# secret"
```

- One `NAME=value` per line; the value is the prefilled placeholder (may be empty).
- Add a trailing `# secret` to store it write-only (masked in the portal).
- Do **not** list `DATABASE_URL`, `JWT_SECRET`, the backing-service vars
  (`REDIS_URL`, `KAFKA_BROKERS`, `QDRANT_URL`, `OBJECT_STORAGE_BUCKET`) or the Relay vars
  (`SUBSTRAIT_RELAY_URL`, `SUBSTRAIT_RELAY_TOKEN`) — the platform injects those.
- Read them at runtime from the environment; never commit real secret values.
- Re-uploading only adds new keys — it never overwrites a value the user has set in the portal.
- Real values are set either on the app's Settings page in the portal or from the linked
  project with **`/substrait:env`** (list / set / unset — secrets write-only; live-applies
  to a running app in seconds).

## User identity (Google SSO)

If the app owner enables **Google single sign-on** (the portal's Access tab), the
platform's auth proxy injects the signed-in user's identity into every gated backend
request — **`X-Forwarded-Email`** (plus `X-Forwarded-User`) — so an app that needs to
know who's using it needs no OAuth flow or login page of its own: read the header and
key user data on the email. Three rules:

- Trustworthy **only while SSO is enabled** (the proxy strips client-sent values; with
  SSO off, anyone can send these headers) — and absent on public paths and in local dev,
  so degrade gracefully (anonymous mode) when the header is missing.
- The **browser never sees the headers** — expose a backend endpoint (e.g. `/api/me`,
  the scaffold ships one) for the frontend to ask "who am I?".
- SSO answers *who*; anything finer (roles, per-user rows) is your app's logic.

See `reference/deploy-contract.md` → *User identity under Google SSO* for the full trust
model and snippet.

## Frontend (full-stack)

A frontend is optional but, when present, is **deployed alongside the backend** in the same
sandbox namespace behind **one ingress host**: `/api` → backend, everything else →
frontend. **Use any framework** — the scaffold uses **React + Vite + Tailwind** (start from
`reference/templates/frontend/`), but anything that builds to a site served on **port 80**
works (Vue, Svelte, Astro, plain static HTML, a server-rendered app, …). Whatever you pick:

- **Call the backend same-origin via relative `/api` paths** (`fetch("/api/...")`). Don't
  hardcode an absolute API URL — the ingress routes `/api` to the backend on the same host.
- **Serve the built output on port 80** (the scaffold serves the static bundle via nginx in
  `cicd/Dockerfile.frontend`).
- **Never proxy `/api` from the frontend's nginx config.** `/api` is routed by the ingress
  and never reaches nginx, and nginx refuses to start when a `proxy_pass`/`upstream`
  hostname does not resolve — a compose-style `proxy_pass http://backend:8000` crash-loops
  the frontend and fails the deploy. Keep the scaffold's `cicd/nginx.conf` proxy-free; for
  local compose use `npm run dev` (Vite proxies `/api`) or a separate compose-only config.

If you ship **no `frontend/`**, the platform routes *all* traffic (including `/`) to the
backend, so a backend-only app must serve its own root/pages itself — a pure-API backend
will return its own 404 on `/` (the app is reachable, just rootless). No frontend Dockerfile
is needed in that case.

### Build-time frontend env vars

This applies if your frontend is a **bundled SPA** (Vite, CRA, etc.) that inlines env vars
at build time — skip it for server-rendered or runtime-configured frontends. Bundlers inline
`import.meta.env.VITE_*` (or equivalent) at **build time**, but the portal's env vars are
injected into the **backend at runtime only** — they never reach the frontend build. To set
build-time frontend vars (e.g. an OAuth client ID), commit a **`frontend/.env.production`**
(Vite auto-loads it during `npm run build`). Three rules:

- ⚠️ **Public, non-secret values only.** It's committed to git *and* baked into the JS bundle
  every visitor downloads. Secrets (API keys, client *secrets*) → `backend/.env.example`.
- **Never set `VITE_API_URL`** — the scaffold forces it to `""`; use relative `/api` paths.
- If your `.gitignore` ignores `.env*`, un-ignore this file: add `!.env.production`.

See `reference/deploy-contract.md` → *Build-time frontend env vars* for the full rationale.

## Container images and the security scan

The platform scans the **OS packages of the images you ship** (the backend, plus the
frontend when you ship one) for known CVEs, and the result gates **promotion to
production**. The rule that decides whether a CVE costs you anything: a finding the distro
has **published a fix for** is *blocking* — it fails the check that go-live waits on —
while a finding with **no fix available** is recorded as advisory and never blocks. You are
not graded on "does this base image have CVEs" (every general-purpose base has dozens);
you are graded on **"is this image running the patches its distro has already shipped"**.

Two habits carry the whole thing, in the **final stage** of every Dockerfile you write:

**1. Put the runtime on a base tag the vendor still rebuilds.** A pinned minor freezes you
on the distro branch it was cut against and is never rebuilt forward, so its fixable-CVE
count only climbs. Measured on the same day: `nginx:1.27-alpine` (Alpine 3.21) = 39
blocking, `nginx:1.29-alpine` (Alpine 3.23) = 37 blocking, **`nginx:stable-alpine`**
(Alpine 3.24) = **0**. Prefer the floating tag — `nginx:stable-alpine`,
`python:3.12-slim`, `node:22-bookworm-slim` — and pin an exact minor only when you need a
specific runtime version.

**2. Apply the distro's security updates**, which covers the window between a distro
advisory and the vendor's next rebuild of that tag:

```dockerfile
RUN apk upgrade --no-cache                                              # Alpine
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/* # Debian / Ubuntu
```

The scaffold's `cicd/Dockerfile.backend` and `cicd/Dockerfile.frontend` already do both,
which is why they scan clean. Three more things to know when you write your own:

- **Only the final stage ships.** A multi-stage build's compile stages are thrown away and
  never scanned — upgrade the runtime stage, not the builder.
- **Put the upgrade directly under the `FROM`.** Its build-cache key is the base image
  digest, so it re-runs exactly when the base moves and stays cached otherwise.
- **A `scratch` or distroless runtime has nothing to upgrade** and scans clean by
  construction — a good default for compiled backends (Go, Rust). See *Other backend
  stacks* in `reference/deploy-contract.md`.

Your **language** dependencies (pip, npm, Go modules) are a separate scan with its own
findings — keep them on current releases too, but that is not what this section covers.

## If you use the Python/FastAPI scaffold

These are conveniences of the **default scaffold**, not contract requirements — they don't
apply if you pick another stack:

- **Typed responses on every endpoint.** Declare a Pydantic `response_model` (or typed
  return annotation) on every `/api` route — the scaffold's endpoints show the pattern.
  This is what makes the app **self-describing**: FastAPI's `/openapi.json` then carries
  real field names and types, which feed the portal's API tab and the **API Library**
  other builders design against. A bare `return {...}` publishes "object, any fields" —
  an API nobody can build on. (Any stack can instead ship an authored **`openapi.json`
  at the repo root** — the platform records it at deploy as the app's published API
  description, taking precedence over the runtime-harvested spec. `/substrait:deploy`
  authors one automatically; connect-mode repos can commit one by hand.)
- **Wheels-only installs.** The scaffold's `cicd/Dockerfile.backend` uses
  `pip install --only-binary=:all:` on a compiler-less `python:3.12-slim` base, so a dep with
  no wheel fails fast and legibly instead of dying in a cryptic source build. Need a source
  build? Pin a version that ships a wheel, or add the toolchain and drop the flag.
- **Heavy deps / GPU torch.** The platform's shared builders are sized for lean images;
  pin CPU-only `torch` (the cluster has no GPUs). See `reference/deploy-contract.md` →
  *Build resource ceiling*.

## Running locally

Local dev is **not** part of the deploy contract, but the scaffold is locally runnable.
Run a local database of the **same engine you declared** so the driver, placeholders and
Flyway migrations all run unchanged (`oceanbase` → a local **MySQL/MariaDB**) — **not SQLite** (different
driver, placeholders and dialect; the migrations won't apply). The scaffold ships a root
`docker-compose.yml` (a `db` + one-shot `migrate` service); for the FastAPI/Vite default:

```bash
docker compose up -d db && docker compose run --rm migrate   # MySQL + migrations
cd backend  && DATABASE_URL="mysql://root:root@localhost:3306/app" uvicorn main:app --reload
cd frontend && npm install && npm run dev                     # Vite proxies /api -> :8000
```

On another stack, run the backend however that stack runs (still on `:8000`, reading
`DATABASE_URL`) — just keep a MySQL-wire DB. The platform ignores `docker-compose.yml` on
upload. Already have a MySQL-wire DB (e.g. a local TiDB on `:4000`)? Skip the compose file
and point `DATABASE_URL` at it. See `reference/local-dev.md` for the full guide.

## Workflow

1. Pick a stack (or start from `reference/templates/` for the FastAPI + React default).
2. Write the backend so it listens on **port 8000**, serves **`GET /health`**, and serves its
   API under **`/api`**. Ship a `cicd/Dockerfile.backend` that builds it and `EXPOSE`s 8000. Patch
   its final stage (`apt-get upgrade` / `apk upgrade`) — see *Container images and the
   security scan*.
3. (Optional) Build a frontend in `frontend/` calling the API via relative `/api` paths, and
   ship a `cicd/Dockerfile.frontend` that serves it on **port 80**.
4. Using a database? Declare it in `substrait.yaml` (`database: oceanbase` unless the
   app needs real Postgres/MySQL — see *Choosing an engine*) and put every schema
   change in a new `backend/resources/db/migration/V*.sql`, in that engine's dialect
   (on OceanBase, mind the DDL gotchas in `reference/deploy-contract.md`). No
   database? Omit the key and ship no migration files.
5. List any custom config the app reads from env in `backend/.env.example` (mark secrets `# secret`).
6. Do **not** create `k8s/` — the platform generates only that, and the slug.
7. Record the deploy contract in the project's memory file: copy
   `reference/claude-md-snippet.md` **verbatim** (markers and version tag included) into
   `CLAUDE.md` (`AGENTS.md` in Cursor) — create the file, or append if it exists —
   replacing the `__SUBSTRAIT_APP_LINK__` placeholder with
   `not linked yet — run /substrait:link`. If the file already contains the
   `substrait-app contract` block, leave that block untouched (the plugin's link/deploy
   scripts own its updates).
8. When asked to package: zip the project root, source only, ≤ 16 MB.
9. After a deploy reports success, **verify the app actually works** — a green deploy
   only means the image built and the pods started. If anything misbehaves, read the
   runtime logs: see *When a deployed app misbehaves* below.

> **GitHub-connected apps** (created in the portal via *Connect to GitHub*) never ship
> a zip: `/substrait:deploy` *triggers* Substrait to pull the app's connected branch.
> Everything above still applies, but the artifacts (`openapi.json`, `substrait.yaml`,
> migrations, Dockerfiles) must be **committed and pushed** before deploying — the
> deploy script refuses a dirty tree, the wrong branch, or an unpushed HEAD, and the
> server verifies the pushed commit SHA. Pushing alone does **not** deploy unless the
> app's auto-deploy toggle is enabled in the portal.

See `reference/deploy-contract.md` for the full spec, `reference/local-dev.md` for running
locally, `reference/object-storage.md` for the file bucket, `reference/relay.md` for messages
to people, and `reference/templates/` for the copy-paste-ready FastAPI + React scaffold.

## When a deployed app misbehaves

A successful deploy is not a working app. `PREVIEW_LIVE` means the image built, the
migrations ran and the pods came up — it says nothing about whether requests succeed. When
the user reports 500s, a blank page, a hanging request, or "my change didn't show up",
**read the runtime logs before theorising**:

```
/substrait:logs                        # backend — where a 500 always originates
/substrait:logs --component frontend   # the page itself: blank, 502, stale
/substrait:logs --tail 300             # a traceback cut off at the default 100
```

This is a different tool from `/substrait:deploy --watch`. `--watch` follows a run and
stops the moment it goes green, so it can only ever explain a *failed deploy*. Runtime
faults happen after that, and are invisible to it.

**Work the problem in this order.**

1. **Check pod health first, before reading a single log line.** A pod marked
   `NOT READY (CrashLoopBackOff)` alongside a `ready` one means the rollout is WEDGED: the
   old ReplicaSet is still serving while the new one crashes on startup. The app looks
   alive, the deploy reported success, and the user's latest code is **not live**. Say so
   explicitly — it is the single most misleading state on the platform, and the user will
   otherwise keep debugging code that was never deployed. `--- previous (terminated)
   instance ---` means you are reading the log from just before the container died, which
   is where a startup crash actually lives; a crashed container's current log is empty.
2. **Read the traceback to the deepest frame inside the app** — a file under your own
   source tree, not one inside FastAPI, uvicorn, Starlette or nginx. The top of a Python
   traceback is always framework plumbing and tells you nothing. A 500 is virtually never
   the framework's fault.
3. **Open that file and line in the repo** and understand the actual failure before
   proposing anything. Match the log's line numbers against the deployed code, not against
   uncommitted local edits.
4. **Fix the cause, then redeploy** with `/substrait:deploy`, and read the logs again to
   confirm the error is gone rather than assuming it is.

**Do not guess.** If the pods are healthy and the log shows nothing at the time of the
failure, the request never reached the app — look at the caller, the path (is it under
`/api`?), or the frontend's network tab instead of inventing a backend cause. Reporting
"the logs show nothing at that time" is a real and useful answer.

Two failure shapes worth recognising on sight:

- **`host not found in upstream "backend"`** (nginx) — the frontend's nginx config is
  proxying to a docker-compose service name. On the platform `/api` is routed by the
  ingress and never reaches nginx, so that `proxy_pass`/`upstream` block must not be there
  at all. A literal compose hostname is rejected at VALIDATING before anything builds; a
  frontend that still cannot start for this reason fails the deploy with *frontend failed
  to start* carrying this line. See *Frontend* above. Remove the block and redeploy — no
  other change is needed.
- **A `TypeError` comparing values that came out of the database** (deploys green, fails at
  request time) — anything serialised through JSON comes back as a string, including
  datetimes. Revive it before comparing, and keep timezone-awareness consistent on both
  sides.

Logs need an **account** credential, so `/substrait:logs` requires `/substrait:login`
(a 401 here is not fixed by `/substrait:link`), and you can only read logs for an app you
own or collaborate on.

## The API Library (designing against existing APIs)

The portal keeps a design-time **API Library**: admin-registered company APIs (with
full OpenAPI specs and access notes) plus deployed Substrait apps' endpoint
inventories — and, once an app has deployed with a servable spec, its full OpenAPI doc
too (`spec app <slug>`; works even for SSO-gated apps, whose public `/openapi.json`
is unreachable). What an account sees is governed by the org's **data groups**: an
operation in no group the account holds is absent, so an org that hasn't grouped
anything shows an empty catalog to ordinary accounts — an admin publishes endpoints
by grouping and granting them; an empty list is not an outage. Browse it with `/substrait:library` (or `substrait-library.sh
list|show|spec`) to discover what data already exists and design an app that consumes
it. Company APIs are **brokered**: once a data owner approves the app, it calls them
through the platform gateway at `$SUBSTRAIT_EGRESS_URL/<entry-slug>/…` with
`$SUBSTRAIT_EGRESS_TOKEN`, and the platform attaches the real credential — so never
design an env var to hold one. Other Substrait apps are still called directly. While
building, you can also see a company API's **real responses** from the editor —
`substrait-library.sh call <slug> GET <path>` — once the data owner has granted the
USER development access (`… request <slug> --reason "…"`; read-only, time-boxed). Full
guide: `reference/api-library.md`.

## Project memory (CLAUDE.md)

Substrait projects carry a marker-delimited **"Substrait deployment" block** in their
`CLAUDE.md` (`AGENTS.md` in Cursor) with the contract essentials, so sessions that never
load this skill still build compliant changes. The content is this skill's
`reference/claude-md-snippet.md`. Scaffolding writes it (Workflow step 7, with a
"not linked yet" placeholder), and the plugin's link/deploy scripts then maintain it
deterministically: `link` adds or updates it (filling in the linked app), `deploy`
refreshes an outdated one. Don't hand-edit inside the block — it's replaced on update —
and treat a user's deletion of the block as an opt-out.

## Updating this skill

This skill ships inside the **`substrait` Cursor plugin** (it's the plugin's bundled
skill, alongside the `/substrait:link` and `/substrait:deploy` commands). Update it the
way you update any Cursor plugin — from the marketplace you installed it from (the
`substrait` plugin in the `substrait-build/substrait-cursor-plugin` marketplace).

The plugin doesn't self-update, but a `sessionStart` hook checks once a day (fail-silent)
whether a newer version is published and, if so, nudges you to update — it never changes
any files itself.
