# Staging Environment Setup Plan (for review — do NOT execute yet)

**Date:** 2026-10-30. Prepared for approval. **No infrastructure was created or changed.**
The only things executed were **safe, isolated validations** (syntax + a seed test on an
in-memory SQLite DB). Everything below is a proposal.

## 0. Key recommendation — do NOT run staging on the production host

The production host is **1 vCPU / 3.8 GB RAM with ~120 MB free and swap in use** (verified
2026-10-30). A staging stack (Postgres + Django + a Next.js build) would **contend with live
services and risk the production app**, violating the "no heavy jobs on the shared host"
rule. Therefore:

> **Run staging on a separate machine** — the maintainer's **local clone (Docker, Postgres
> 18)** is the ideal target, or any dev box / small VM. Do **not** co-locate it with prod.

If a separate machine is truly unavailable, the only safe on-host option is an **API-only**
check using the isolated test harness (already used for the 164 acceptance tests + the seed
validation) — but that cannot host the interactive UI, so it does not satisfy interactive
acceptance. Prefer a separate machine.

## 1. Template: model staging on the existing TRAINING stack

`training/compose.training.yaml` already proves the isolation pattern and is the blueprint:
- Dedicated `postgres:18-alpine` (`training-db`) on its **own Docker network**.
- Bridge-networked backend on its **own published loopback port**.
- `BONASO_ENVIRONMENT: TRAINING` stamps backups so the **restore guard blocks cross-env
  restores** — staging must set `BONASO_ENVIRONMENT=STAGING` (never `LIVE`).

A `compose.staging.yaml` can be a near-copy with staging names/ports/DB. (`compose.full-stack.local.yaml`
is the other reference; note its backend build-context default is a Windows dev path.)

## 2. Exact requirements

### Services
| Service | Image/build | Notes |
|---|---|---|
| staging-db | `postgres:18-alpine` | **separate** empty DB; its own volume; never prod data |
| staging-backend | `backend/Dockerfile` | gunicorn; `migrate` then `seed_staging` |
| staging-frontend | `frontend/Dockerfile` | Next.js; points at staging-backend |

### Ports (loopback only; distinct from prod/training to avoid clashes)
| Purpose | Suggested | Bind |
|---|---|---|
| Frontend | `13100` | `127.0.0.1` |
| Backend | `18100` | `127.0.0.1` |
| Postgres | `55433` | `127.0.0.1` (or docker-internal only) |

### Environment variables (staging values — all synthetic)
| Var | Value | Why |
|---|---|---|
| `DATABASE_URL` | `postgres://stg:stg@staging-db:5432/sesigo_staging` | **separate** DB, never prod |
| `DJANGO_SECRET_KEY` / `SECRET_KEY` | fresh random staging key | not the prod secret |
| `DEBUG` | `True` (or `False` + `ALLOWED_HOSTS`) | staging convenience |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1,staging-backend` | — |
| `CORS_ALLOWED_ORIGINS` / `CSRF_TRUSTED_ORIGINS` | staging origin only | — |
| `SECURE_SSL_REDIRECT` | `False` | no TLS locally |
| `BONASO_ENVIRONMENT` | `STAGING` | **must not be `LIVE`** (seed + restore guards) |
| `SESIGO_STAGING` | `1` | unlocks the seed command's guard |
| `SESIGO_STAGING_PASSWORD` | a staging-only password | test-account password |
| `EMAIL_BACKEND` | `django.core.mail.backends.console.EmailBackend` | **no real email sent** |
| `SENTRY_DSN` | unset | no external telemetry from staging |
| (no prod integration keys) | — | keep staging isolated from external services |

### Resource footprint (separate machine)
~1–2 GB RAM for the 3 containers at rest; a Next.js build needs ~2 GB transiently. Trivial
on a laptop/VM; unacceptable on the current prod host (§0).

## 3. Bring-up sequence (operator, on the separate machine — after approval)

```bash
# 1. Build + start the isolated stack (compose.staging.yaml, to be added on approval)
docker compose -f compose.staging.yaml up -d --build
# 2. Migrate the fresh staging DB
docker compose -f compose.staging.yaml exec staging-backend python manage.py migrate
# 3. Seed synthetic data + 5 role accounts (guarded; refuses on prod)
docker compose -f compose.staging.yaml exec -e SESIGO_STAGING=1 \
    staging-backend python manage.py seed_staging --confirm
# Dry run first if you like (writes nothing):
#   ... python manage.py seed_staging --check
```

## 4. The seed command (already written + validated)

`backend/users/management/commands/seed_staging.py` — creates synthetic orgs
(HQ/Funder/Coordinator/Sub-grantee), a global + per-project hierarchy, one active project,
two indicators with per-org targets/assignments, and **five accounts (admin, manager,
officer, collector, client)**. It:
- **Refuses on production** — verified: it declined to run on this host because
  `BONASO_ENVIRONMENT=LIVE` is set. It also requires `SESIGO_STAGING=1`/`DEBUG` and refuses a
  non-sqlite DB without the explicit staging flag.
- Is **idempotent** (re-runnable; keyed on `STG-*` codes / `*@staging.sesigo.test`).
- Uses **only synthetic data** — no real participant information, no copy of prod data.
- Has a **`--check` dry run** (writes nothing).
- **Validated** by `backend/users/tests_staging_seed.py` (5/5 pass on in-memory SQLite),
  which asserts the *effective backend permissions* of each seeded role — not merely that
  the accounts exist.

### Seeded accounts
| Username | Role | Org | Expected capability (assert, don't assume) |
|---|---|---|---|
| `stg_admin` | admin | — | everything; cross-org |
| `stg_manager` | manager | STG BONASO HQ | review **and approve**; own tree |
| `stg_officer` | officer | STG Coordinator A | review, **cannot approve**; own tree |
| `stg_collector` | collector | STG Sub-grantee A1 | submit only; own org |
| `stg_client` | client | STG Funder | read-only; **no PII, no writes, no approve** |

Password = `$SESIGO_STAGING_PASSWORD`. Change it per environment; never reuse a prod password.

## 5. Security considerations
- **Isolation:** separate DB, network, volumes, ports (loopback). Staging never shares prod
  DB/storage/email/integrations. Console email backend = no outbound mail.
- **No prod data / PII:** synthetic only; do not restore a prod backup into staging (the
  `BONASO_ENVIRONMENT` stamp + restore guard also actively block cross-env restores).
- **Credentials:** fresh secret key + staging-only account passwords; no prod secrets.
- **Guard defence-in-depth:** the seed refuses `LIVE`, requires an explicit staging flag,
  and refuses a non-sqlite DB without it — three independent checks.
- **Teardown:** `docker compose -f compose.staging.yaml down -v` removes the staging volume.

## 6. What needs your approval before execution
1. Approve the **target machine** (recommend: local clone / separate box — not prod host).
2. Approve adding **`compose.staging.yaml`** (I'll model it on the training compose).
3. Approve the **ports / env values** above (adjust to taste).
Then the operator runs §3. I will not create compose files or run any stack until approved.
