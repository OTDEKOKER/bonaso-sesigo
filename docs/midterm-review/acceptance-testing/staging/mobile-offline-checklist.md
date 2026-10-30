# Mobile & Offline Acceptance Checklist (staging)

Covers the Capacitor/Android shell + offline capture/sync. **Requires an Android device or
emulator pointed at staging** — all ⛔ until that exists. Code paths are inspected
(idempotency mixin, offline bootstrap, sync) but **not device-verified**; keep that line
honest in the report.

## Environment
- Build the shell against **staging** (`npm run build:mobile-shell`, `npm run mobile:sync`,
  `npm run mobile:run:android`) — never against production.
- Log in as `stg_collector` (the field data role).

## Checks
| # | Area | Action | Expected | Status |
|---|------|--------|----------|--------|
| 1 | Auth | Log in on device against staging | Authenticates; role = collector | ⛔ needs device |
| 2 | Scope | Pick project/org | Only assigned project/org (Sub-grantee A1) visible | ⛔ |
| 3 | Capture (online) | Submit an aggregate/respondent record | Saves; appears on server | ⛔ |
| 4 | Validation | Submit invalid/missing fields | Rejected with clear message | ⛔ |
| 5 | **Offline capture** | Enable airplane mode; create 2–3 records | Stored locally; queued | ⛔ |
| 6 | **Sync** | Re-enable network | Queued records sync to server | ⛔ |
| 7 | **Duplicate prevention** | Force a retry / double-submit | Server dedupes (idempotency key) — **no duplicate** | ⛔ (logic: `IdempotentMutationMixin` ✅ unit) |
| 8 | Retry/interruption | Kill network mid-sync; resume | Resumes; no data loss, no dupes | ⛔ |
| 9 | Integrity after sync | Compare device records vs server | All present exactly once; values intact | ⛔ |
| 10 | Training/live on mobile | Confirm mode behaviour matches web | Training stays isolated | ⛔ |

## What IS already evidenced (code / unit)
- **Idempotent replay**: `IdempotentMutationMixin` (`X-Idempotency-Key`) on the mutation
  viewsets, with passing unit tests — the mechanism that prevents offline-retry duplicates.
- **Offline bootstrap**: `core/tests_offline_bootstrap.py` (passing in the full suite).
- **Offline libs**: `frontend/lib/offline/*`.

## Honest status
Mobile/offline is **implemented and unit-covered** but **not device-tested** in this
programme. It should **not** be demonstrated to stakeholders as "verified" until steps 1–10
pass on a device against staging. Treat as **BLOCKED — needs device + staging**.
