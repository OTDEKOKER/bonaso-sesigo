# Duplicate-Functionality Detection & Consolidation Register

**Date:** 2026-10-30 · **Method:** Read-only investigation (routes, API mounts, services,
models, component data sources). **Nothing was merged or deleted.** Findings are classified
and recommended; risky consolidations are proposed for approval, not executed.

> Guiding rule applied: *similar names ≠ identical functionality*. Several pairs that look
> like duplicates are deliberately separated by role, data source, or business purpose. The
> genuinely actionable items are few and small.

## 1. Headline

Sesigo shows **low true duplication**. The intent-based nav (Analyze / Record / Report /
Manage) already gives modules distinct responsibilities, and core calculations use shared
single-sources-of-truth (the RAG `performance-status` engine; the certified
`coordinator_rollups` service). The real, modest opportunities are:

- **D-1 (logical):** client-side aggregation re-implemented across several *Analyze* surfaces.
- **D-2 (presentation/nav):** "Funder Reports" + "Report Builder" are two nav entries for one app.
- **D-3 (code):** a documented backward-compat rollup **shim** that could eventually retire.
- Everything else inspected is **intentional separation** (documented below so it isn't "fixed").

## 2. Duplication register

| ID | Module A | Module B | Feature | Evidence | Type | Impact | Recommendation | Risk | Priority | Approval |
|----|----------|----------|---------|----------|------|--------|----------------|------|----------|----------|
| D-1 | Dashboard (`/dashboard`) | Executive (`/executive`) (+ Explore, Analytics) | Client-side aggregation / completeness / rollup computed per-surface | `dashboard/page.tsx`→`lib/dashboard/screening-insights.ts` (1696 LOC) + `lib/aggregates/aggregate-helpers.ts` (1535); `executive/page.tsx`→`lib/executive/use-executive-data.ts` (computes `reportingAnalysis`, pace rollups); `explore`→`lib/explore/use-explore-data.ts` | Logical (same *kind* of calc, separate impls) | Maintenance; risk of figures diverging between surfaces | **Share**: extract the common org×indicator completeness + rollup helpers into `lib/analytics/*` and have each surface consume them (RAG engine is already shared — extend that pattern). Do **not** merge the pages. | Medium | Medium | Group B (test-gated) |
| D-2 | Funder Reports (`/funder-reports`) | Report Builder (`/funder-reports/builder`) | Two top-level nav entries, one app/service (`lib/api/services/funderReports.ts`, `funder_reports` app) | both pages import `funderReports`; builder = configure, page = view/generate | Presentation / nav | Minor nav redundancy; may also be deliberate (build vs consume, different permissions) | **Keep both routes**; optionally collapse to one nav entry with "Reports / Builder" tabs. Verify permission split first. | Low | Low | Group A (nav) — propose |
| D-3 | `analysis/coordinator_rollup.py` | `analysis/services/coordinator_rollups.py` | Coordinator rollup engine | singular file (28 LOC) is a **documented shim** re-exporting the SSoT; only 2 tests import it | Code (intentional facade) | None (by design) | **Keep for now**; retire later by repointing the 2 test imports to the service, then deleting the shim. | Low | Low | Group A — propose |
| D-4 | Data Quality (`/data-quality`) | Flags (`/flags`) | "Data quality" surfaces | DQ page → `lib/api/services/reports` (automated nightly DQ); Flags page → `flagsService` (manual review flags). **Different data sources.** | Logical overlap in *concept* only | Possible user confusion about where to look | **Keep both** (automated vs manual are distinct); optionally group under one "Data Quality" nav parent for discoverability. | Low | Low | Group A — propose |
| D-5 | Organizations (`/organizations`) | Clients (`/clients`) | Org/entity management | **No separate `Client` model** (grep) and no `/api/clients` mount; Clients page uses `lib/api` over org/project data | Shared data, different lens | None — different business role (implementers vs funders/clients) | **Keep both.** Clarify labels; no change. | Low | — | Not required |
| D-6 | Reporting Periods (`/reporting-periods`) | Project reporting config (`/projects/[id]`) | Reporting windows | `ReportingPeriod` model (admin windows) vs per-project settings | Shared concept, different scope | None — global windows vs project config | **Keep both.** Cross-link for clarity. | Low | — | Not required |
| D-7 | Respondents (`/respondents`) | Aggregates (`/aggregates`) + Batch Record (`/batch-record`) | Data capture | individual records (`/api/record/`) vs aggregate facts (`/api/aggregates/`) vs bulk entry | Not duplicated — different granularity | None | **Keep all.** Distinct capture modes. | Low | — | Not required |
| D-8 | Events (`/events`) | Respondent Interactions (`/respondents/interactions`) | Activity vs interaction | `events` app (activities + public check-in) vs respondent-level interactions | Not duplicated — different entities | None | **Keep both.** | Low | — | Not required |
| D-9 | Saved Dashboards (`/analysis/dashboards`) | Home Dashboard (`/dashboard`) | Dashboards | `DashboardWorkspace` (user-built) vs per-org home overview | Not duplicated — build-your-own vs fixed home | None | **Keep both.** | Low | — | Not required |
| D-10 | Training (`/training/*`) | Live (`/*`) | Whole app | parallel route tree + `toTrainingHref` + `is_training` isolation | **Intentional isolation** | Removing would break safety | **Never merge.** Required for live/training separation. | — | — | Not required |
| D-11 | `aggregates/rollups.py` | `respondents/rollups.py`, `grants/rollups.py` | "rollups" modules | same filename, different apps/domains (aggregate facts vs respondent vs grant finance) | Similar name, different domain | None | **Keep.** Not duplication. | Low | — | Not required |

## 3. What is shared correctly (do NOT "deduplicate")

- **RAG performance status**: one engine `components/dashboard/engine/performance-status.ts`
  reused by ≥9 widgets + exports + executive — a correct SSoT.
- **Coordinator rollups**: `analysis/services/coordinator_rollups.py` is the certified SSoT
  used by Targets, analytics, dashboards, exports (the shim D-3 just re-exports it).
- **Funder reporting** reads canonical per-org targets, not a cached copy.
- **Idempotency / scoping / permission** logic is shared via mixins and helpers, not copied.

## 4. Consolidation grouping (per the audit brief)

- **Group A (safe, reversible — proposed, not yet applied):** D-2 nav collapse, D-3 shim
  retirement, D-4 nav grouping. Each is a small, behaviour-neutral change but touches
  **navigation/UI**, which per project policy I **report and propose**, not auto-apply.
- **Group B (test-gated):** D-1 — extract shared aggregation helpers into `lib/analytics`.
  Behaviour-preserving; requires reconciliation tests proving each surface's figures are
  unchanged before/after. Post-review.
- **Group C (explicit approval):** none identified. No model/field removal, record merge,
  workflow, permission, or reporting-definition change is warranted by this audit.

## 5. Changes made in this audit

**None** (read-only). All items above are recommendations. No page, route, model, endpoint,
or nav entry was added, removed, or merged.

## 6. Open questions for the owner / M&E

1. D-2: Is the Funder Reports / Report Builder split a deliberate permission boundary (build
   vs consume)? If yes, keep two entries; if not, one tabbed entry is tidier.
2. D-1: Confirm the per-surface figures are expected to match exactly (they should); if so,
   the shared-helper extraction is worth scheduling post-review.
3. D-4: Would a single "Data Quality" nav parent (automated + manual children) reduce
   confusion, or are the audiences distinct enough to keep separate?
