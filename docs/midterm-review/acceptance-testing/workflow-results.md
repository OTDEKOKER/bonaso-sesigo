# Workflow Results — end-to-end business journeys

**Date:** 2026-10-30. Each workflow is assessed at the layer the evidence supports:
**API/logic layer** (automated tests + code) is proven; **interactive click-through** is
BLOCKED (no staging/test accounts). No production data was created, edited, or deleted.

Legend: ✅ PASS (test) · 🟢 VERIFIED (code) · ⛔ BLOCKED (needs staging) · 🟦 PRIOR.

## A. Project & organisational management

| Step | Expected | Result | Evidence |
|---|---|---|---|
| Configure project + participating orgs | Project holds orgs, indicators, periods | 🟢 | `projects` app (19 migrations), serializers; `test_scope` |
| Client/funder → project → BONASO → coordinator → sub-grantee hierarchy | POH drives scope & rollups | ✅ | `organizations/test_rep1_org_scope.py` (project-mode uses POH; sub-grantee sees only self) |
| One org in multiple projects with different indicators | Per-project indicator sets isolated | 🟢/✅ | project-indicator model; `test_hierarchy_scope_parity` |
| District & reporting-period config | Periods gate reporting | 🟢 | `ReportingPeriod`; quarter-completion rule (prior deploys) |
| Interactive create/edit via UI as admin | Forms validate + persist | ⛔ | needs staging |

## B. Indicator & target management

| Step | Expected | Result | Evidence |
|---|---|---|---|
| Indicator definitions / canonicalization / aliases | Aliases roll up to canonical | ✅ | canonical tests; `indicators/canonical.py` |
| Org-specific + period targets | Per-org target rows are the SSoT | ✅/🟢 | `ProjectIndicatorOrganizationTarget`; `analysis/test_coordinator_rollup*` |
| Target roll-ups | Coordinator rollup = SSoT service | ✅ | `coordinator_rollups.py`; rollup API tests |
| Denormalised target cache vs per-org rows | Cache may drift; **reports read rows** | 🟢/🟦 | D-1 in system-audit; funders not misreported |

## C. Data collection & submission

| Step | Expected | Result | Evidence |
|---|---|---|---|
| Respondent → interaction → response | Scoped + IDOR-guarded | ✅/🟢 | respondent viewsets; SEC-2 IDOR guard; training-isolation tests |
| Aggregate submission | Role+scope+indicator-assignment gated | ✅ | `aggregates/test_permissions.py` (collector submits own org; client cannot) |
| Duplicate prevention / idempotency | Offline replay deduped; file-hash dedup | ✅/🟢 | `IdempotentMutationMixin` tests; aggregate dedup (prior) |
| Batch record / uploads / imports | Workbook import validated, KP backward-compat | ✅ | uploads parity/KP tests; import commands |
| Validation + error handling | Bad/missing values rejected | ✅/🟢 | serializer validation; import guards |
| Interactive entry via UI | — | ⛔ | needs staging |

## D. Review & approval

| Step | Expected | Result | Evidence |
|---|---|---|---|
| Submit → review → flag/reject → correct → approve | Status transitions gated per tier | ✅ | `aggregates/test_permissions.py` + flagging/resolution tests |
| Officer may review, not approve | Final sign-off = manager/admin | ✅ | `test_officer_defaults_review_not_approve`, `test_sub_officer_cannot_approve_even_own_org` |
| Cross-org review blocked | No sibling access | ✅ | `test_sub_officer_cannot_act_on_sibling_aggregate` |
| Corrections audited | Actor/timestamp/reason recorded | 🟢 | flag resolution thread + `audit` app |
| Interactive queue walk-through | — | ⛔ | needs staging |

## E. Analysis & reporting (reconciliation)

| Step | Expected | Result | Evidence |
|---|---|---|---|
| Dashboard/exec figures vs source records | Derived from scoped source | ✅/🟢 | analytics group on `canonical_id`; executive hook tests (88 FE) |
| Coordinator roll-ups | SSoT service, cached response | ✅ | rollup API tests; perf index present (prior) |
| Targets vs achievements (RAG) | One classifier everywhere | 🟢 | shared `performance-status` engine (SSoT) |
| Funder reports reconcile | Reads canonical per-org rows, not cache | 🟢 | `funder_reports/generation.py` ("nothing invented") |
| Reporting-period filters | Figures follow period/filter | 🟢/✅ | executive filter-drill (prior deploy) |
| **Export (xlsx/pdf) content == system** | Cell-for-cell match | ⛔ | needs running server + file diff (logic 🟢) |

> **Reporting trust statement:** at the **logic layer**, figures are trustworthy — single
> classifier, canonical-row reads, scoped aggregation, passing rollup/reconciliation tests.
> **Binary export fidelity** (the actual rendered xlsx/pdf) has **not** been diffed this pass
> and should be spot-checked on staging before relying on exported files in the meeting.

## F. Supporting modules

| Module | Result | Evidence / note |
|---|---|---|
| Flags / Data Quality | ✅/🟢 | distinct (manual flags vs nightly DQ); isolation tests |
| Grants | 🟢 (dark) | deny-by-default; module-gated; enable per org only |
| CSO Mapping | 🟢 | public questionnaire + staff read; module-gated |
| Social Media | ⚪ | present; not acceptance-tested here |
| Saved Dashboards / Report Builder | 🟢 | distinct components (DashboardWorkspace / ReportsHub) |
| Support / System Status | 🟢/🟦 | admin-gated; health smoke prior |

## G. Not performed
Interactive UI walk-throughs (A–F), mobile/offline, and export-file diffs are **BLOCKED**
pending a seeded staging environment + role test accounts (see acceptance-test-report §4).
