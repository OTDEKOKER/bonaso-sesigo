# Sesigo Data Portal — Authoritative Environment Architecture

**Date:** 2026-10-30 · **Status:** Authoritative. Supersedes scattered references that imply
other "modes". **Evidence-based** (files/commands cited). This document was produced by
read-only investigation plus safe documentation changes; **no production config, container,
database, DNS, or auth/isolation code was changed.**

## 0. The one-paragraph statement (quote this)

> **Sesigo Data Portal has two official operating modes: Live Mode and Training Mode.
> Training Mode is integrated into the main application (the `/training/*` routes) and is
> NOT a separate production deployment. Legacy standalone Training or Demo configurations
> must not be treated as active official environments.** "Demo" is not a mode — it is the
> label for the synthetic practice data shown inside Training Mode, and the name of the
> stakeholder demonstration event.

## 1. Architecture overview

| | Live Mode | Training Mode |
|---|---|---|
| Purpose | Real organisational/project reporting | Practice / onboarding with synthetic data |
| Where | Main app, root routes (`/dashboard`, …) | Main app, `/training/*` routes |
| Deployment | `frontend/compose.server.yaml` (authoritative) | **Same deployment** — integrated |
| Database | Production PostgreSQL | **Same DB**, isolated logically (see §4) |
| Data flag | records are live by default | records stamped `is_training=True` |
| Token | JWT `mode='live'` | JWT `mode='training'` |

There is **no third official mode**. There is **no separate Demo deployment**.

## 2. Live Mode

- **Authoritative deployment:** `frontend/compose.server.yaml` — the live entrypoint used by
  every active runbook (`deploy/REBOOT_RUNBOOK.md`, `documentation/SESIGO_RELEASE_AND_ROLLBACK_RUNBOOK.md`,
  `documentation/SYSTEM_HANDOVER.md`) and the cron job (`deploy/cron/cso-mapping-cleanup.sh`).
- **Topology:** frontend on host port `13000`, backend on `18000`, PostgreSQL, fronted by
  nginx vhost `sesigo.org.bw` (`deploy/nginx/sesigo.org.bw.conf`, ports 80/443).
- **Boot:** `backend/docker-entrypoint.sh` runs migrate → collectstatic → gunicorn.
- **Prod safety guards:** `core/settings.py` refuses to start with `DEBUG=True`+wide CORS or
  on SQLite when `DEBUG=False`.
- **Local-dev note:** the root `README.md`/`start.sh` describe a *developer* run (ports
  3000/8000) — that is **not** the production topology (13000/18000 via compose.server.yaml).

## 3. Training Mode (integrated — the active training path)

- **Routes:** a parallel `/training/*` route tree in the same Next.js app; the sidebar
  rewrites hrefs via `toTrainingHref`/`isSharedLiveRoute` (`frontend/lib/training-mode.ts`).
- **No separate server required.** It runs inside the live deployment.
- **Synthetic ("demo") data only** — the UI banner reads "Demo data only. Not for official
  reporting." (`documentation/user-manual.md`). Training data may be auto-cleared after
  `Project.training_expires_after_days` (default 7).
- **Contamination forbidden:** training records never appear in live dashboards, analytics,
  exports, aggregates, or funder reports — enforced server-side (see §4), not just in the UI.

## 4. Authentication & mode separation

- **JWT `mode` claim is the single source of truth.** `TrainingAwareTokenObtainPairSerializer`
  (`backend/users/views.py:54`) stamps a **tamper-proof** `mode` claim on **every** token;
  default is `mode='live'`; `training` requires an explicit, server-validated request. The
  claim rides the refresh token, so a client query param cannot forge it.
- **Per-user `environment_access`** (`both|live|training`, `users/models.py`) restricts which
  environment an account may obtain a token for (enforced at token issuance).
- **Query-time filtering:** `organizations.access.apply_training_filter` + `is_training`
  flags on projects/facts constrain every scoped queryset to the session's mode.
- **Safe default:** a token with no mode claim is treated as **live**
  (`analysis/test_report_isolation.py::test_no_claim_defaults_to_live`).
- **Verification:** the isolation test suite (respondents, reports, exports, flags, org tree,
  announcements) passes; the 2026-09-11 assessment found **0 contamination across 947,641
  facts**. ⚠️ **Do not modify** this auth/isolation implementation as part of any cleanup.

## 5. Database isolation

- **Active model = logical isolation in the production database.** Integrated Training Mode
  writes `is_training=True` rows into the **same** PostgreSQL instance and isolates them by
  the `mode` claim + `is_training` flags + `apply_training_filter`. There is no second
  database in the live deployment.
- **Backups are environment-stamped.** `BONASO_ENVIRONMENT` (`LIVE`/`TRAINING`) stamps
  backups so the restore guard **blocks cross-environment restores** (a training backup can
  never be restored into live).
- (The dormant standalone training stack used a *physically separate* DB — see §9; that is
  legacy, not the active model.)

## 6. Deployment architecture (authoritative)

```
Internet → nginx (sesigo.org.bw, 80/443)
             ├── / and /training/*  → Next.js frontend (host :13000)
             └── /api/*             → Django/gunicorn backend (host :18000)
                                       └── PostgreSQL (production)
compose:  frontend/compose.server.yaml   (THE live file)
build:    backend/Dockerfile, frontend/Dockerfile
entry:    backend/docker-entrypoint.sh → migrate → collectstatic → gunicorn
CI:       .github/workflows/ci.yml  (frontend build + backend byte-compile on
          GitHub runners — never on the memory-constrained prod host)
```

## 7. Backup & recovery

- Backup/restore is admin-gated with a supervised restore and a sha256 manifest; backups are
  stamped with `BONASO_ENVIRONMENT` and the restore guard blocks cross-env restores.
- Open ops item (tracked elsewhere): off-site backup is not yet enabled — see
  `deploy/OFFSITE_BACKUP_SETUP.md`. Not changed here.

## 8. Environment variables (live; values not shown)

Set on the live backend (via compose/`.env`): `DATABASE_URL`, `SECRET_KEY`/`DJANGO_SECRET_KEY`,
`DEBUG` (False in prod), `ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS`,
`SECURE_SSL_REDIRECT`/`SESSION_COOKIE_SECURE`/`CSRF_COOKIE_SECURE`, `USE_X_FORWARDED_PROTO`,
`BONASO_ENVIRONMENT=LIVE`, `GUNICORN_*`. **Legacy** `TRAINING_*` variables live only in
`training/.env.training` and belong to the dormant standalone stack (§9) — they are **not**
part of the live or integrated-Training configuration.

## 9. Legacy components & their disposition (evidence-based)

| Component | What it is | Evidence it's legacy/not-active | Data to preserve? | Disposition |
|---|---|---|---|---|
| `training/` standalone stack (`compose.training.yaml`, `.env.training`, `nginx-training.*.conf`, `scripts/`, `state/`) | A *physically separate* training deployment (own `postgres:18`, own vhost `training.sesigo.org.bw`) | Described only as "optional… if BONASO chooses separate infra later" (`documentation/sesigo-system-map.md:300`, `SESIGO_SYSTEM_ASSESSMENT_2026-06-09.md:391`). **No active runbook/cron/CI references it.** Containers stopped since 2026-08-05; integrated Training Mode is the sole active path. | **YES** — `training/state/postgresql`, `state/backend/uploads`, and a `predeploy_training_20260616_193055.dump`. | **RETAIN AS-IS / ARCHIVE. Do NOT delete.** Not an active mode. Decommission only after operator exports/confirms the data and checks the `training.sesigo.org.bw` DNS/vhost (see §11). |
| `frontend/compose.yaml` | Frontend-only compose, defaults to `sesigo.org.bw/api` | Superseded by `compose.server.yaml` for live; not referenced by active runbooks | No | **CLARIFY or ARCHIVE** (confirm unused first) — propose header comment or move; do not delete unverified. |
| `frontend/compose.full-stack.example.yaml` | Example/template (backend image is a placeholder) | Self-labelled "example only" | No | **RETAIN as example** (optionally move to an `examples/` folder). |
| `frontend/compose.full-stack.local.yaml` | Local dev full stack (`name: bonaso-local-stack`; backend build path is a Windows dev path) | Developer tooling, not prod | No | **RETAIN (dev)** — clarify "local developer use only". |

### Duplicate / overlapping files
- `frontend/compose.yaml` ↔ `frontend/compose.server.yaml` (both frontend; **server is canonical**).
- `frontend/compose.full-stack.example.yaml` ↔ `…local.yaml` (two full-stack variants: template vs local-dev).

## 10. Recommended cleanup actions (proposals — require approval)

| Action | File(s) | Type | Risk | Approval |
|---|---|---|---|---|
| Keep as authoritative live file | `compose.server.yaml` | retain | — | none |
| Keep as dev tooling; add "local dev only" header | `compose.full-stack.local.yaml` | clarify | low | T |
| Keep as example; add clearer header / move to `examples/` | `compose.full-stack.example.yaml` | clarify/archive | low | T |
| Confirm unused, then archive or add "superseded by compose.server.yaml" header | `compose.yaml` | archive/clarify | low–med | **T (verify first)** |
| Keep data; mark stack **dormant/legacy**; decide decommission vs retain after data export + DNS check | `training/**` | archive (no delete) | **med** | **Owner + operator** |
| This doc + README statement (done) | docs/README | implemented | none | — |

**None of these were executed** beyond this doc and the README statement (§ "changes
implemented" below). Config files were **not** modified in this pass.

## 11. Remaining risks & decisions for the owner/operator

1. **`training.sesigo.org.bw` DNS/vhost**: a vhost config exists for the dormant stack. Is
   DNS still pointing at it? Operator must verify before any decommission. **Do not change
   DNS/nginx without approval.**
2. **Training stack data**: `training/state/**` + the predeploy dump hold data — **export/
   confirm before any removal.**
3. **`compose.yaml` disposition**: confirm no human/ad-hoc procedure relies on it before
   archiving.
4. Decommissioning the standalone stack is an **owner decision**, not required for the
   two-mode architecture to be authoritative (it already is).

## 12. Changes implemented in this pass
- Added this authoritative document.
- Added the two-mode architecture statement to the root `README.md`.
- **No** config/container/DNS/auth/isolation changes. Cleanup actions in §10 are proposals.

## 13b. Isolation enforcement & testing requirements (developer contract)

**Any new or changed endpoint, service, or job that touches a mode-bearing model
(`is_training` on projects/aggregates, or a direct `mode` field on analysis Report/
ScheduledReport/SavedQuery) MUST honour the boundary:**

- **Reads:** filter via `apply_training_filter(qs, request, <project_lookup>)` (project-scoped
  models) or `apply_mode_field_filter(qs, request)` (direct-mode models). Never return an
  unfiltered queryset over mode-bearing data from a request-scoped endpoint.
- **Writes:** call `assert_project_write_allowed(request, project)` for project-scoped writes;
  stamp direct-mode models with `request_mode_value(request)`. The admin `include_training`
  ("all") read exception **must never** exempt a write.
- **Background jobs** have no JWT: they must derive mode from a **stored** field (e.g.
  `ScheduledReport.mode`) and filter accordingly — never assume live, never leave unfiltered.
- **Caches** of mode-bearing data must key on `(user, mode, query)` via
  `analysis.cache.build_scoped_cache_key` (or include `mode:` as `_build_message_analytics_cache_key` does).
- **Funder/aggregate reports** read `AggregateFact` with `is_training=False` (live) — see
  `funder_reports/generation.py`.

### Regression tests that pin these controls
- Token/mode: `users/tests_token_mode_claim.py` (claim stamping, `environment_access` both
  directions, unknown→live, **refresh+rotation preserve mode**).
- Write/read separation: `organizations/tests_training_separation.py`.
- Admin exception (positive + **escalation-negative**): `organizations/tests_include_training_escalation.py`.
- Funder-report training exclusion: `funder_reports/tests_training_isolation.py`.
- Cache key isolation: `analysis/tests_cache_isolation.py`.
- Reports/exports/scheduled: `analysis/test_report_isolation.py`, `uploads/tests_export_isolation.py`.

### Known improvements (not security-blocking)
- The admin `include_training` read exception is **not audit-logged**; adding a lightweight
  audit entry when `should_include_training()` resolves true would close an observability gap.
- Requiring an **explicit** `mode` at `request-token` (removing the live default) is a
  possible hardening, pending a client-compatibility check (see the gap-closure report).

## 13. Verification performed (2026-10-30)
- **Compose validity:** all 5 compose files YAML-parse cleanly (`frontend/compose.yaml`,
  `compose.server.yaml`, `compose.full-stack.example.yaml`, `compose.full-stack.local.yaml`,
  `training/compose.training.yaml`).
- **Training-mode isolation:** 42 isolation tests passed
  (`respondents/tests_training_isolation.py`, `analysis/test_report_isolation.py`,
  `uploads/tests_export_isolation.py`, `organizations/tests_training_separation.py`,
  `flags/tests_training_isolation.py`, `messaging/tests_announcement_isolation.py`).
- **Obsolete-reference scan:** no active deploy script, cron, or CI references the standalone
  training stack (`compose.training`/`training-*`); only documentation mentions it as optional.
- **Live config unchanged:** this pass modified only `README.md` and added files under
  `docs/`; `compose.server.yaml`, nginx, auth, and training-isolation code are untouched.
