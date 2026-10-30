# Reporting Reconciliation — do the figures agree, and where they legitimately differ

**Date:** 2026-10-30. Establishes whether Dashboard / Executive / Explore / Analytics /
org summaries / coordinator roll-ups / funder reports / Excel exports **can be trusted to
reconcile**, and explains the differences that are **by design** (not bugs). Evidence is
code + the passing test suite; **numeric cell-by-cell comparison on live data is BLOCKED**
(needs a running/staging environment — no production data was queried or modified).

## 1. The shared contract the official surfaces agree on

The three **authoritative** surfaces compute from the **same basis**, so their numbers
reconcile for the same scope + period:

| Property | Dashboard (`/dashboard`) | Executive (`/executive`) | Funder reports (`/api/reports`) |
|---|---|---|---|
| Status filter | **approved only** (`screening-insights.ts:978` filters `status==="approved"`) | **approved only** (`use-executive-data.ts:133` `status:"approved"`) | **approved only** (`AggregateFact` = approved projection; `generation.py` docstring) |
| Indicator grouping | canonical | **canonical** (`canonicalIndicatorId`) | **canonical** (`canonical_indicator_id`) |
| Targets source | per-org rows | per-org rows (coordinator-target service) | **`ProjectIndicatorOrganizationTarget`** (per-org rows) |
| Training isolation | mode-filtered | `include_training` only in training | mode-filtered source |
| RAG classifier | shared `performance-status` engine | same engine | compatible status rules |

**Conclusion:** for one project + one period, **approved achieved totals per canonical
indicator should match** across Dashboard, Executive and a Funder report, because they read
the same approved facts, grouped the same way, against the same per-org targets. This is the
single most important reconciliation guarantee and it holds **by construction**.

## 2. Legitimate differences (explained — NOT errors)

| # | Surfaces | Difference | Why it's correct |
|---|---|---|---|
| L-1 | Executive vs "% of annual target" views | Status uses **pace** (achieved vs **target × periodFraction** = expected-to-date), not achieved vs full annual target | Mid-year, raw annual % paints on-pace work red; pace is the honest early-year lens. Same achieved value, different denominator (`use-executive-data.ts:99-104`). |
| L-2 | Executive "Reporting Completeness" vs "Organisations Submitted" | Completeness = **indicator-cell** completeness (reported vs expected org×indicator cells); submission = **org-level** split | Two distinct reporting-gap measures on purpose. |
| L-3 | Dashboard vs Executive | Dashboard = **per-org home** overview; Executive = **programme-wide, filter-driven**, lands on current project/FY | Different scope defaults → different headline totals unless filters are aligned. |
| L-4 | Funder report vs live dashboards | Funder report is a **specific configured period/quarter** and a **fixed template**; dashboards default to current FY/filters | Compare like-for-like period before concluding a mismatch. |
| L-5 | Explore vs everything | **Self-service**: the user chooses filters/status/dimensions | Explore can intentionally show pending/all or a custom slice; it is not an "official" number unless the user replicates the official filters. |
| L-6 | Any surface vs denormalised target **cache** | Headline `ProjectIndicator.target_value` cache may drift from the sum of per-org rows | **Official reports read per-org rows, not the cache** — so funders are not misreported. The cache drift (D-1 in system-audit) is a display-cache issue, to be classified by M&E, never blanket-fixed. |
| L-7 | Canonical vs alias | Surfaces group by **canonical** indicator (aliases merged, e.g. 462→539) | A raw per-alias view would split what canonical correctly combines. |
| L-8 | Coordinator roll-up "effective target" | Rollup exposes actual / target / **effective** (derived) | Derived/effective targets are computed at read time by the SSoT service — expected to differ from a raw stored target. |

## 3. Where a difference WOULD indicate a defect (red flags to watch)

If a numeric spot-check ever shows these, investigate — they would be real bugs, not L-items:

- An "official" surface (Dashboard/Executive/Funder) showing **non-approved** data in an
  approved total.
- A surface reading the **target cache** instead of per-org rows for a funder-facing figure.
- A surface **not** grouping on canonical (double-counting alias + canonical).
- **Training data** appearing in a live total (would contradict the isolation tests).
- Export **file** totals ≠ the on-screen totals for the same filters.

## 4. Automated evidence (passing)

- `aggregates/test_facts_rollup.py` — fact rollup consistency (part of full suite, 960 pass).
- `analysis/test_coordinator_rollup*.py` — coordinator rollup actual/target (pass).
- Executive FE hook + board tests (88 FE pass).
- Funder-report generation tests (full suite).
- Isolation tests ensure the "approved + mode" basis is honoured (164-subset pass).

## 5. BLOCKED — numeric spot-check (do on staging before the demo)

Not performed here (would query/seed data on the prod host). Recommended scripted check on a
**seeded staging** instance:

1. Pick **one project + one fully-elapsed quarter + one canonical indicator**.
2. Record the **Executive** approved achieved total (no pace — use the annual/volume column).
3. Generate the **Funder report** for that period/indicator; read the achieved figure.
4. Open the **Excel export**; read the same cell.
5. **Expect all three equal.** If equal → reconciliation demonstrably holds end-to-end.
   If not → apply §3 red-flags to locate the cause.

## 6. Verdict

**Reporting is trustworthy at the definition/logic layer** — the official surfaces share an
approved-only, canonical, per-org-target basis, and differences are explainable by design
(§2). The outstanding step is a **numeric spot-check on staging** (§5) to convert
"reconciles by construction + tests" into "reconciles by observation" for stakeholders.
