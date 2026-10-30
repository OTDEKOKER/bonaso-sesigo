# Object-Oriented Design & Architecture Assessment

**Date:** 2026-10-30 · **Scope:** `backend/` (Django/DRF) + `frontend/` (Next.js/React)
**Method:** Read-only inspection of the live tree + file-size/structure analysis.
**Changes implemented:** none in this assessment (consistent with the review's safe track).
Refactors are **proposed, prioritised, and gated on go-ahead** — never big-bang before a
live demo. Business rules, API contracts, and DB integrity are to be preserved.

## 1. Existing design (as built)

### Backend — pragmatic domain-oriented Django
- **Bounded contexts as apps.** 21 apps, each mounted at one API prefix (`core/urls.py`),
  each owning its models/serializers/views/permissions. Low cross-app coupling.
- **Real service layer for cross-cutting business logic** (not everything crammed in views):
  `analysis/services/{coordinator_rollups,management_intelligence,target_dependencies}.py`,
  `funder_reports/generation.py`, `projects/hierarchy_service.py`, `projects/target_sync.py`,
  `indicators/canonical.py`, `aggregates/rollups.py`, `respondents/rollups.py`,
  `grants/rollups.py`, `support/services.py`.
- **Authorization as a first-class, polymorphic layer.** Dedicated `permissions.py` modules
  (`users`, `funder_reports`, `cso_mapping`, `grants`) with `BasePermission` subclasses
  (`HasModulePermission`, `IsPortalAdmin`, `IsOrganizationAdmin`, `IsAdminRole`,
  `IsDataEntryUser`, `IsReportingAdmin`, `ReportBuilderPermission`, `GrantsPermission`,
  `CanUseCsoMapping`). Viewsets declare a `required_module`; `HasModulePermission` enforces it.
  Adding a gated module needs **no change to the permission engine** — Open/Closed in practice.
- **Composition over inheritance.** Shared behaviour is mixed in, not subclassed deep:
  `IdempotentMutationMixin` (offline replay), scoping helpers (`apply_training_filter`,
  `filter_queryset_by_assigned_projects`, `get_user_organization_ids`), module-permission mixin.
- **Validation** lives in DRF serializers; **presentation** (JSON shaping) in serializers/views.

### Frontend — layered React, logic out of the view tree
- **`lib/` is the logic/service layer**, `app/` + `components/` are presentation:
  - API access: `lib/api/client.ts` (typed `ApiResponse<T>`) + per-domain services
    (`lib/api/services/{aggregates,analytics,funderReports,indicators,…}.ts`) — an adapter layer.
  - Domain logic: `lib/visualization/engine.ts`, `lib/dashboard/*`, `lib/aggregates/*`,
    `lib/executive/use-executive-data.ts`, `lib/analytics/*`, `lib/permissions/*`.
  - **89 custom hooks** compose data/stateful logic for reuse (the idiomatic React analogue
    of composition). Global state is lean: 2 contexts (`auth`, `session-mode`).
- Functional components + hooks throughout — appropriate; **not** force-fit into classes.

## 2. OO / design-principle scorecard

| Principle | Assessment | Evidence |
|---|---|---|
| Encapsulation / SRP | **Good at app & service level; violated by a few god-files** | services isolate logic; but see §3 oversized modules |
| Abstraction / interfaces | **Good** | DRF contracts; `ApiResponse<T>`; typed per-domain services |
| Inheritance (not too deep) | **Good** | 1-level permission subclasses; **no abstract-model towers**; no deep hierarchies |
| Polymorphism | **Good, used where it earns its place** | interchangeable `permission_classes`; SSoT perf-status classifier |
| Composition / reuse | **Strong** | mixins on viewsets; 89 hooks; shared scoping helpers |
| SOLID — OCP | **Strong** | `required_module` + `HasModulePermission` extends without modification |
| SOLID — SRP/DIP | **Mixed** | fat views couple orchestration + query logic in places (no manager layer) |
| Separation of concerns | **Good overall** | presentation/logic/validation/permissions each have a home; fat page-components blur it |
| Low coupling / high cohesion | **Low coupling (good); cohesion hotspots in god-files** | clean app mounts; §3 |
| Design patterns | **Pragmatic, not forced** | Service layer, Strategy (permissions/classifier), Adapter (API services), Mixin/decorator |
| Unit testing / maintainability | **Good coverage; UI-coupled tests drift** | 960 backend tests; `lib/` is testable; 7 stale UI-mock tests (F-1) |

**Bottom line:** the architecture is **sound and appropriately pragmatic** — not
over-engineered, not under-structured. The real maintainability debt is a small number of
**oversized modules**, not a design-pattern deficiency.

## 3. Problems found (evidence-based)

### A. Oversized, low-cohesion modules (top maintainability risk) — P2
Large files mix multiple responsibilities, are hard to unit-test, and raise merge-conflict
and regression risk.

| File | LOC | Why it's a problem |
|---|---:|---|
| `components/analysis/dashboard-chart-card.tsx` | 4281 | One component handling many chart types + config + export |
| `backend/aggregates/views.py` | 3273 | Submission + review + flag + query logic in one module |
| `components/reports/reports-hub.tsx` | 3254 | Many report panels in one component |
| `app/(dashboard)/dashboard/page.tsx` | 2964 | Fetch + derive + present in one page component |
| `backend/analysis/views.py` | 2717 | Many analytics endpoints; some logic belongs in `analysis/services/` |
| `app/(dashboard)/projects/[id]/_PageContent.tsx` | 2731 | Large detail page; many sub-sections inline |
| `app/(dashboard)/aggregates/page.tsx` | 2147 | Entry + grid + review mixed |

### B. Minor structural notes — P3
- **No model manager/queryset layer.** Reused scoped queries are expressed as helper
  functions / inline in views rather than custom `Manager`/`QuerySet` methods. Not a defect;
  a manager layer would improve reuse/testability for the most-repeated scoped queries.
- **UI-coupled tests drift** (F-1 in `system-audit.md`): assertions tied to specific KPI
  layouts break when the UI evolves. Pushing pure derivation into `lib/` (already the pattern
  via `use-executive-data`, `engine.ts`) and testing *that* is more durable than asserting rendered labels.
- **One lint smell**, not architectural: `session-mode-context.tsx:32` calls `setState`
  directly in an effect (`react-hooks/set-state-in-effect`). Cosmetic; leave unless touched.

### C. What is explicitly healthy (do not "fix")
- App-per-domain boundaries, the service layer, and the permission layer are good design —
  **do not restructure them.**
- Functional components + hooks are the right choice — **do not convert to classes.**
- No circular-dependency smells surfaced at the app-boundary level (apps depend inward on
  `indicators`/`organizations`/`projects`; analytics reads, doesn't write). A formal cycle
  scan (e.g. `madge` for FE, import-graph for BE) is a recommended follow-up, not a blocker.

## 4. Recommended improvements (prioritised, non-destructive)

**All are behaviour-preserving, incremental, and post-review unless you say otherwise.**
None change API contracts, DB schema, or business rules.

1. **P2 — Decompose god-files opportunistically.** When a feature next touches one of the §3A
   files, extract *in place* without changing behaviour:
   - `aggregates/views.py` → a `views/` package split by resource (submissions / review /
     flags), moving query/business logic into `aggregates/services.py` (pairs with existing
     `rollups.py`). Keep URLs and serializers identical.
   - `analysis/views.py` → continue migrating endpoint bodies into `analysis/services/`.
   - `dashboard-chart-card.tsx` → pull chart-type renderers + config into `lib/visualization`
     (next to `engine.ts`) and small presentational subcomponents.
   - `reports-hub.tsx`, `dashboard/page.tsx`, `projects/[id]/_PageContent.tsx` → extract each
     panel into a subcomponent + a `use…` hook; the page becomes a thin composition root.
   - **Each extraction lands with unit tests for the extracted pure logic** and a green suite.
2. **P2 — Repair the drift-prone tests (F-1)** and prefer asserting `lib/` outputs over
   rendered labels, to make the UI suite resilient to design tweaks.
3. **P3 — Optional manager/queryset layer** for the 2–3 most-repeated scoped queries
   (e.g. org/project/training scoping) if a future change makes the ROI clear.
4. **P3 — Add an automated cycle/complexity check** to CI (`madge --circular` for FE; a BE
   import-graph lint) so god-files and cycles are caught early.

## 5. Changes implemented & verification

- **Implemented:** none (read-only assessment). Consistent with the safe track; the only
  concrete code change *proposed* is F-1 (stale-test repair), pending your go-ahead.
- **Verification baseline for any future refactor:** `backend` 960/960 pass (155 s, isolated
  sqlite); `frontend` eslint 0 errors; `vitest` 81 pass / 7 stale (F-1). A refactor is
  acceptable only if it leaves backend green and does not *reduce* frontend coverage.

## 6. Guardrails for any refactoring (reiterated)
- Behaviour-preserving only; **no** API-contract, serializer-shape, or DB-schema changes
  without a separate, explicit plan.
- One module at a time, each on its own branch, each with tests, each reviewed.
- **Not before the stakeholder review** — a live, already-demoed system should not absorb
  structural churn days before a demo.
