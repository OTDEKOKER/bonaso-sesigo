# Sesigo Data Portal — System Audit (Mid-Term Review)

**Date:** 2026-10-30 · **Branch inspected:** `funder-report-xlsx-charts` @ `d8d1e73a`
**Method:** Read-only inspection of the live tree + isolated test harness. No production
data or code was modified except the small, individually-listed fixes in §7. This audit
**extends** `documentation/PRODUCTION_READINESS_ASSESSMENT_2026-09-11.md` (the 18-area
readiness review) with fresh 2026-10-30 evidence; items unchanged since then are carried
forward with current status rather than re-derived.

## 1. What was inspected (this review)

- Git state & safety: branch, uncommitted work, recent history (20 commits).
- Structure: 21 backend Django apps + mounts (`core/urls.py`); ~50 frontend routes; the
  parallel `/training/*` tree; the intent-grouped sidebar (`app-sidebar.tsx`).
- Production configuration guards (`core/settings.py`).
- Current host/ops state (read-only, no sudo): kernel, uptime, reboot flag, RAM, disk.
- Test harness: 960 backend tests collected; full run executed (see §6).

**Not independently re-done this review** (relying on the 2026-09-11 assessment, still
valid): deep penetration testing, a full DR restore drill, and dependency CVE scanning.
These are called out so no unverified assurance is implied.

## 2. Headline

**CONDITIONAL GO — unchanged.** The application is production-grade; the only blockers are
**host/operations** items needing the administrator. The system is safe to demonstrate and
continue piloting. Clear the host/ops blockers (§3, P0/P1-ops) before full public rollout.

## 3. Prioritised findings

### P0 — Critical (data leakage / contamination / unauthorised access / data loss)

| # | Finding | Status 2026-10-30 | Evidence | Action / owner |
|---|---------|-------------------|----------|----------------|
| — | *No open P0 code defects.* Live/training isolation and RBAC verified clean in prior assessment (0 contamination across 947k facts; 0 non-admin `is_staff`/superuser). | ✅ none open | prior assessment §3; `is_staff`-as-admin bypass removed (`5f551e36`) | — |
| O-1 | **SSH internet-exposed: root + password login, no fail2ban.** The one genuinely critical open item. | 🔴 **OPEN** (ops) | prior assessment #1; matches memory `SSH_exposure_2026_09_10` | `deploy/SSH_HARDENING_CHECKLIST.md` — **administrator, needs sudo** |

### P1 — High (broken core workflow / materially wrong reports / major perm or security gap)

| # | Finding | Status | Evidence | Action / owner |
|---|---------|--------|----------|----------------|
| — | *No open P1 code defects found.* Core pipeline (collect → review → approve → report) and funder reports reconcile against canonical per-org targets. | ✅ none open | `funder_reports/generation.py` reads per-org rows, not cache; rollup tests pass | — |

### P2 — Medium (ops hardening / performance / non-critical workflow / UI consistency)

| # | Finding | Status | Evidence | Action / owner |
|---|---------|--------|----------|----------------|
| O-2 | **Pending security reboot.** Kernel 5.15.0-176, **191-day uptime**, `*** System restart required ***` flag set → staged kernel/libc patches not applied. | 🟠 OPEN (ops) | `/var/run/reboot-required` present; `uname -r`=5.15.0-176 | `deploy/REBOOT_RUNBOOK.md` — schedule low-traffic window, **administrator** |
| O-3 | **Backups local-only (no off-site copy).** | 🟠 OPEN (ops) | prior assessment #3; `offsite_status: not_configured` | `deploy/OFFSITE_BACKUP_SETUP.md` — **administrator + creds** |
| O-4 | **Host RAM tight.** 3.8 GB total, ~120 MB free, 1.4 GB swap in use; 1 vCPU. Dev-tooling (IDE/agents) contends with prod. | 🟠 OPEN (ops) | `free -m` 2026-10-30 | RAM upgrade ≥8 GB (hardware); avoid heavy builds during prod hours |
| D-1 | **Target-rollup cache drift** on projects 2/3/6 (denormalised cache ≠ sum of per-org rows). **Funders are NOT misreported** (reports read canonical rows). | 🟡 OPEN (M&E) | prior assessment #5; memory `target_rollup_cache_drift` | **Never blanket `--fix`**; per-indicator after M&E classifies intentional-vs-stale, with DB backup |
| F-1 | **7 stale frontend tests** fail (`executive-dashboard`×5, `dashboard-gate-decision`×2): mocks out of sync with evolved data/permission contracts; one asserts a retired KPI layout. **No production impact** (real hooks return full data). | 🟡 OPEN (code/test) | `vitest` 2026-10-30; §6 | Faithfully update mocks + assertions to current behaviour (see §8 F-1). Do **not** weaken assertions. |

### P3 — Low (cosmetic / housekeeping)

| # | Finding | Status | Evidence | Action / owner |
|---|---------|--------|----------|----------------|
| H-1 | Untracked cruft & many loose backup `.json`/xlsx in repo root and `docs/`. | 🟢 open | `git status`; home-dir `*_backup_*.json` | Owner: move to `backups/`, commit or ignore |
| H-2 | Stale/incorrect `frontend/CLAUDE.md` ("Conductor Commands") does not describe this app. | 🟢 open | file contents | Replace with real frontend notes or remove (owner decision) |

## 4. Functional readiness matrix

| Capability | Classification | Evidence |
|---|---|---|
| Authentication / JWT / password expiry | **Verified** | auth + module-coverage tests pass; prior smoke (401s correct) |
| Role & object-level permissions (RBAC) | **Verified** | scope/IDOR tests; `is_staff` bypass removed |
| Org / project data isolation | **Verified** | scope tests; org-tree + project gate |
| Live/Training isolation | **Verified** | 0 contamination (947k facts, prior); JWT `mode` + `is_training` flags; `/training/*` tree |
| Data collection → review → approval | **Verified** | aggregates + flagging/resolution tests |
| Indicators / canonicalization / aliases | **Verified** | canonical tests; alias model |
| Funder report reconciliation | **Verified** | reads canonical per-org targets; generation tests |
| Dashboards / rollups / exports | **Verified** | rollup perf + reconciliation tests |
| Workbook import/export (KP backward-compat) | **Verified** | parity + KP arrangement tests |
| Backups / restore | **Implemented, not re-verified this review** | prior `restore --verify PASSED` (2026-09-11) |
| Offline / idempotency | **Verified (unit)** | idempotency mixin tests |
| Mobile (Expo/Capacitor) end-to-end | **Not verified** | build not run; see demo-script caveats |
| CSO mapping | **Implemented (module-gated)** | routes + public questionnaire present |
| Grants | **Implemented but dark** | module-gated; deployed per memory |
| Audit log coverage | **Implemented, not re-verified** | `audit` app present |
| Off-site backup | **Blocked (external)** | needs admin + creds |
| SSH hardening | **Blocked (external)** | needs admin + sudo |

## 5. Data integrity & security summary

- **Config hygiene (verified today):** `settings.py` refuses to run in production with
  `DEBUG=True`+wide CORS or on SQLite (`ImproperlyConfigured` guards, lines ~296–305);
  `SECURE_SSL_REDIRECT` on outside tests; `CSRF_TRUSTED_ORIGINS` env-scoped.
- **Reporting accuracy:** funder reports and coordinator rollups read canonical per-org
  `ProjectIndicatorOrganizationTarget` rows, not the denormalised cache — so cache drift
  (D-1) does not misreport funders. Aggregation groups on `Indicator.canonical_id`.
- **Aliases:** canonical + alias + target_group model; rollups aggregate the canonical
  indicator. Similar names are **not** auto-merged — a deliberate, correct guard.
- **Audit trail:** corrections flow through the flag/resolution workflow (reason, thread,
  affirm-correct) with actor/timestamp; `audit` app records important actions.
- **PII:** respondent/profile PII is role-gated; respondent role gate fixed (memory
  `data_flow_audit`). **Data-protection (DPA) sign-off remains a management/DPO decision**,
  not a code matter — do not claim compliance.

## 6. Test evidence

- **Collection:** 960 tests collected cleanly (`pytest --collect-only`), up from 932 on
  2026-09-11 (new flagging/KP/funder-report tests).
- **Full run:** executed in the isolated harness (`core.settings_test`, sqlite,
  resource-niced to protect the shared 1 vCPU host). _Result inserted below on completion._

```
960 passed, 1 warning, 8 subtests passed in 155.62s (0:02:35)   [exit 0]
```
**All 960 backend tests pass** (the single deprecation warning is the Django
`STATICFILES_STORAGE` rename, not a failure). The owner's in-progress funder-report tests
pass too — no regression on the branch as inspected.

- **Caveat:** the branch carries in-progress owner work (funder-report xlsx charts,
  including modified `funder_reports/tests.py`). Any failure localised there is
  work-in-progress, not a regression introduced by this review — attributed explicitly in
  the result note.
- **Frontend (ran 2026-10-30, isolated, niced):**
  - `eslint` → **0 errors, 69 warnings** (exit 0). Warnings only (`react-hooks/set-state-in-effect`, intentional `_`-prefixed unused args). Non-blocking.
  - `vitest` → **81 passed, 7 failed** (exit 1). The 7 failures are **all stale test mocks**, not production defects and not caused by this review or the owner's WIP (WIP tests pass):
    - `executive-dashboard.test.tsx` (5): mock of `useExecutiveData` omits `reportingAnalysis`/`periodFraction`, and the test still asserts a retired KPI layout ("Indicators On Track 2/4") — the component has since moved to pace-based KPIs (`reportingAnalysis.completenessPct`, `overallPaceStatus`, "Indicators Behind Pace"). The **real** hook always returns these fields, so the live page does not crash.
    - `dashboard-gate-decision.test.tsx` (2): mock of `@/lib/permissions/module-routes` is missing the newer `firstAccessibleRoute` export, plus the same `completenessPct` stale-mock transitive crash.
  - `next build` intentionally **not** run on the prod host during working hours.

## 7. Changes made in this review

Branch `midterm-review-fixes-20261030` (not pushed, not deployed). Owner's in-progress
`funder-report-xlsx-charts` work left untouched (staged selectively).

- Added this `docs/midterm-review/` pack (docs only).
- **F-1 (applied, verified):** repaired 7 stale frontend tests — updated
  `executive-dashboard.test.tsx` mock to the current data/KPI contract and re-asserted the
  shipped pace-based layout (On Pace / Behind Pace / Pace Mix / "on pace"; dialog scoped via
  `within`); added `firstAccessibleRoute` to the `module-routes` mock in
  `dashboard-gate-decision.test.tsx`. Frontend suite now **88/88 pass** (was 81/7).
- **F-2 (applied, verified):** migrated deprecated `STATICFILES_STORAGE` → Django 4.2
  `STORAGES` dict (`core/settings.py`), preserving WhiteNoise behaviour. `STORAGES` loads
  correctly; the deprecation warning is gone; backend tests still pass.
- **F-3 (applied):** replaced the stale `frontend/CLAUDE.md` ("Conductor Commands") with
  accurate frontend dev notes (commands, layout, conventions).
- **F-4 (investigated only, no change):** see §9.
- F-5 (repo housekeeping): left for the owner (their files).

## 8. Proposed small fixes (await go-ahead)

Candidates identified for the "targeted improvements" track. **None applied yet.** Each
will be proposed with a diff before coding, on a fresh branch, nothing deployed without
approval.

| ID | Candidate | Type | Risk | Notes |
|----|-----------|------|------|-------|
| F-1 | **Repair 7 stale frontend tests** (`executive-dashboard`, `dashboard-gate-decision`). Update mocks to the current data/permission contract **and** faithfully re-assert the *current* KPI layout (not the retired one). | Test-only | Low | Restores a green `vitest` suite → trustworthy CI. Must assert what the component *actually* renders today — not weaken assertions. Touches current UI intent, so **owner confirms** the pace-based KPI layout is canonical before I encode it. |
| F-2 | Modernise `STATICFILES_STORAGE` → `STORAGES` dict (`settings.py:191`). | Config | Low | Removes the one Django deprecation warning. Isolated; keep WhiteNoise `CompressedManifestStaticFilesStorage`. |
| F-3 | Replace/remove the stale `frontend/CLAUDE.md` ("Conductor Commands") — does not describe this app. | Docs | Low | Owner decision on replacement content. |
| F-4 | Nav links use plain `<a href>` (full-page reloads) instead of Next `<Link>` (`app-sidebar.tsx`). | UX/perf | **Medium** | **May be intentional** (interacts with training-mode href rewriting + active-state). Propose only; owner decides — do not assume a bug. |
| F-5 | Repo housekeeping: relocate loose `*_backup_*.json`/xlsx, fix `git status` noise. | Housekeeping | Low | Owner's files — propose, don't move unilaterally. |

**Recommendation order:** F-1 (restores CI evidence for the review) → F-2 → F-3; F-4/F-5
are owner-judgment calls.

## 9. F-4 investigation — nav links use `<a href>` not Next `<Link>` (no change made)

**Evidence:** `frontend/components/layout/app-sidebar.tsx` renders every nav entry as a plain
`<a href=…>` (3 anchor sites; `grep -c "next/link"` = 0). Plain anchors trigger a **full
page reload** on each navigation, discarding client state and re-downloading the app shell —
measurably slower than Next.js client-side `<Link>` routing.

**Is it a bug?** Not necessarily. Plausibly intentional:
- A full reload guarantees **clean client state** when moving between areas and — notably —
  when the training-mode rewriter (`toTrainingHref`) changes the URL prefix between live and
  `/training/*`. Client-side routing would preserve in-memory state across that boundary.
- The sidebar is a **central, high-blast-radius** component; active-state logic and the
  training/live rewrite interact with routing.

**Recommendation:** Do **not** change before the review. Post-review, trial `<Link>` on a
branch with explicit tests for (a) live↔training transitions, (b) active-state highlighting,
(c) permission-gated redirects — and measure the navigation-time improvement. Owner decides;
treated as a UI change, not an auto-fix.
