# Acceptance Test Report — Sesigo Data Portal (Mid-Term Review)

**Date:** 2026-10-30 · **Branch:** `midterm-review-fixes-20261030` · **Prepared for:** BONASO stakeholder mid-term review

## 0. Method, environment & honesty statement

**What acceptance evidence means here.** This environment is the **shared 1-vCPU
production host, during working hours**, with **no isolated staging deployment, no seeded
non-production dataset, and no per-role test accounts**. Per the brief's own rules
(no heavy jobs on the prod host, no touching production data/records, never fabricate
results), I did **not** perform interactive click-through sessions logged in as ten
different live users — doing so would either touch production or be fabricated.

Instead, acceptance was established from three **real, reproducible** evidence sources:

1. **Automated test execution (this session, isolated sqlite, niced):**
   - Full backend suite: **960 passed** (155 s).
   - Frontend unit/component suite: **88 passed** (after F-1 repair).
   - A **targeted acceptance subset of 164 tests** covering permissions, org/project scope,
     training/live isolation and IDOR: **164 passed** (36 s).
2. **Code inspection** of the actual enforcement points (permission classes, `get_queryset`
   scoping, `required_module`, role gates, training filters).
3. **Prior production-readiness assessment (2026-09-11)** for data-level facts that cannot
   be re-derived here (e.g. 0 live/training contamination across 947,641 facts; restore drill).

Every row below is labelled with its evidence class. **Interactive, device, and
binary-export checks that genuinely require a running environment are marked BLOCKED**, not
passed — see §4.

## 1. Overall acceptance status

**CONDITIONALLY READY for a controlled stakeholder demonstration.** Backend authorization,
org/project isolation, and live/training separation are **verified by passing targeted tests
and code**. Reporting reconciles against canonical source rows. The gaps are **(a) the
absence of an interactive staging environment to click through as each role**, and **(b) the
same host/ops blockers** (SSH, reboot, off-site backup, RAM) that remain the administrator's
to close before *full* rollout. None of (a)/(b) should stop a controlled demo.

## 2. Status legend

| Label | Meaning |
|---|---|
| ✅ PASS (test) | Proven by a named automated test executed this session |
| 🟢 VERIFIED (code) | Enforcement confirmed by reading the actual implementation |
| 🟦 PRIOR | Established in the 2026-09-11 assessment (not re-run here) |
| ⛔ BLOCKED | Requires staging/test-accounts/devices/running server — **not** tested |
| ⚪ UNTESTED | Not covered here; no claim made |

## 3. Results by area

| Area | Status | Evidence |
|---|---|---|
| Authentication / JWT / env-access gating | ✅/🟢 | `TrainingAwareTokenObtainPairSerializer` enforces `environment_access`; auth tests pass; prior smoke (401s) 🟦 |
| Role-based access control (5 roles) | ✅ PASS | `users/test_module_permissions.py` (role defaults, overrides, disabled-row deny, audited PUT) |
| Aggregate submit/review/approve gating | ✅ PASS | `aggregates/test_permissions.py` — collector submits-not-reviews; officer reviews-not-approves; **client cannot create/update/review/approve/reject/flag**; coordinator approves descendant; sub-officer blocked on siblings |
| Org/project scope isolation (POH) | ✅ PASS | `organizations/test_rep1_org_scope.py`, `projects/test_scope.py`, `test_runtime_scope.py`, `test_hierarchy_scope_parity.py` |
| PII (respondent) role gate | 🟢 VERIFIED | `IsDataEntryUser` + `is_data_entry_user` exclude clients/unknown; layered over scope |
| IDOR / cross-org object access | ✅ PASS | sub-officer "cannot see/act on sibling aggregate"; respondent IDOR guard (SEC-2) 🟢 |
| Live/Training isolation | ✅ PASS | `respondents/tests_training_isolation.py`, `analysis/test_report_isolation.py`, `uploads/tests_export_isolation.py`, `flags/tests_training_isolation.py`, `organizations/tests_training_separation.py`; 0 contamination 🟦 |
| Indicator canonicalization / aliases | ✅ PASS | canonical tests (full suite) |
| Coordinator rollups / targets | ✅ PASS | `analysis/test_coordinator_rollup*`; SSoT service |
| Funder report reconciliation (reads canonical rows) | 🟢 VERIFIED | `funder_reports/generation.py` reads per-org targets, not cache; generation tests 🟦 |
| Module permission *coverage* of sensitive viewsets | ✅ PASS | `users/tests_required_module_coverage.py` (every sensitive viewset declares + enforces a module) |
| Data-quality (nightly) integrity | 🟦 PRIOR | 0 duplicates/orphans/drift (2026-09-11) |
| Backups / restore | 🟦 PRIOR | `restore --verify` PASSED into scratch DB |
| **Interactive E2E per role (click-through)** | ⛔ BLOCKED | no staging + no test accounts — see §4 |
| **Mobile on-device / offline sync** | ⛔ BLOCKED | no device/emulator; code-inspected only (idempotency mixin ✅ unit) |
| **Binary export content (xlsx/pdf) vs system** | ⛔ BLOCKED | needs running server + rendered file diff; logic 🟢/✅ |
| **Live smoke vs running server (today)** | ⛔ BLOCKED | would run against prod; prior smoke 🟦 |

## 4. Blocked / not-performed (explicit, not hidden)

These are the honest gaps. They are **not** failures — they are untested for lack of a safe
environment, and each has a concrete unblock path:

1. **Interactive acceptance as each role.** Needs a **staging deployment** seeded with
   synthetic (non-participant) data and **one test account per role × org position**
   (admin, M&E manager, M&E officer, collector, client; within a coordinator org and a
   sub-grantee org). Then walk the §C/§D workflows. Est. ½–1 day once staging exists.
2. **Mobile/offline on device.** Needs an Android device/emulator + the built shell against
   staging. Code paths (auth, idempotency, sync) inspected only.
3. **Export fidelity.** Open generated xlsx/pdf and reconcile cell-for-cell against the UI
   figures for one project/period on staging.
4. **Today's live smoke.** Deferred to avoid load/credentials on the prod host during
   working hours; the 2026-09-11 smoke (health 200, bad-creds 401, unauth 401) stands.

## 5. Findings & severity (new this pass)

| ID | Finding | Severity | Impact | Action |
|----|---------|----------|--------|--------|
| A-1 | No staging/test-account environment for interactive acceptance | **High (process)** | Can't demonstrate every role live with confidence; relies on automated+code evidence | Stand up seeded staging + role accounts before wider rollout (demo can use Training Mode) |
| A-2 | (carried) Host/ops blockers still open (SSH, reboot, off-site, RAM) | High (ops) | Rollout, not demo | Admin runbooks in `deploy/` |
| A-3 | Mobile/offline unverified dynamically | Medium | Field workflow unproven E2E | Device test on staging |
| — | No P0/P1 **code** defect surfaced by this pass | — | — | — |

See [role-access-matrix.md](role-access-matrix.md), [workflow-results.md](workflow-results.md),
[reporting-reconciliation.md](reporting-reconciliation.md),
[live-training-verification.md](live-training-verification.md),
[stakeholder-experience.md](stakeholder-experience.md),
[stakeholder-demo-readiness.md](stakeholder-demo-readiness.md),
[stakeholder-decisions.md](stakeholder-decisions.md),
[remediation-roadmap.md](remediation-roadmap.md).
