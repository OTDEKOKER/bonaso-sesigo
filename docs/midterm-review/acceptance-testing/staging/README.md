# Staging Acceptance-Testing Kit

Prepared 2026-10-30 for review. **No infrastructure was created or executed.** The seed +
its validation were run only against an **in-memory SQLite** test DB (isolated from prod).

## Contents
| File | Purpose |
|---|---|
| [staging-setup-plan.md](staging-setup-plan.md) | Infra requirements, ports, env vars, DB, security, and the recommendation to run OFF the prod host |
| [role-acceptance-checklist.md](role-acceptance-checklist.md) | Per-role interactive checks — frontend AND backend-API separately |
| [data-to-funder-scenario.md](data-to-funder-scenario.md) | End-to-end: collect → review → approve → analyse → funder report → export |
| [live-training-isolation-scenario.md](live-training-isolation-scenario.md) | Interactive proof training can't contaminate live |
| [export-reconciliation-checklist.md](export-reconciliation-checklist.md) | Rendered xlsx/pdf vs on-screen figures |
| [mobile-offline-checklist.md](mobile-offline-checklist.md) | Mobile capture/offline/sync/dedup (needs a device) |

## Code artefacts (on this branch, not deployed)
- `backend/users/management/commands/seed_staging.py` — guarded, idempotent, synthetic seed
  (admin/manager/officer/collector/client + orgs/hierarchy/project/indicators/targets).
- `backend/users/tests_staging_seed.py` — validates the seed **and each account's effective
  permissions** (5/5 pass on in-memory SQLite).

## Status
- ✅ Scripts + docs ready for review.
- ✅ Seed validated in isolation; **refuses to run on production** (verified: declined on the
  LIVE host because `BONASO_ENVIRONMENT=LIVE`).
- ⛔ Nothing executed as infrastructure. Awaiting approval of the target machine + compose +
  ports/env before any stack is brought up (see setup plan §6).
