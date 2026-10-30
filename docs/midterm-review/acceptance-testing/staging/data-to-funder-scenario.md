# Data → Funder Report Demonstration Scenario (staging)

A single end-to-end thread proving the reporting lifecycle on synthetic data. Uses the
seeded project **STG Demo Project FY26/27**, indicator **STG HIV tests conducted**, orgs
**Coordinator A** / **Sub-grantee A1**. Record ✅/❌ at each step; note actual vs expected.

## Preconditions
- `seed_staging` has run on staging.
- You can log in as `stg_collector`, `stg_officer`, `stg_manager`, `stg_client`.

## Steps

| # | As role | Action | Expected result |
|---|---------|--------|-----------------|
| 1 | collector | Enter an aggregate for **Sub-grantee A1**, STG HIV tests conducted, a known number (e.g. **30** for Q1) | Saves; status **pending/submitted**; appears in own org's list |
| 2 | collector | Try to **approve** your own entry | **Blocked** (collector cannot review/approve) |
| 3 | officer | Open the review queue for Coordinator A's tree; find A1's entry | Visible (own tree) |
| 4 | officer | **Flag** it with a reason, then the collector **corrects** and resubmits | Flag thread records actor/timestamp/reason; status returns to submitted |
| 5 | officer | **Review** (mark reviewed); try to **approve** | Review ✅; **approve blocked** (officer cannot approve) |
| 6 | manager | **Approve** the entry | Status **approved**; audit records the approval |
| 7 | — | Note the **approved achieved** value entered (e.g. 30) | Baseline for reconciliation below |
| 8 | manager | Open **Executive** (project = STG Demo, period = Q1) | The approved value contributes to the indicator's achieved total |
| 9 | manager | Open the **Home dashboard** for the org | Same approved value reflected (approved-only basis) |
| 10 | manager | Generate a **Funder report** figure for STG HIV tests conducted, Q1 | Achieved figure **equals** the approved value(s) — reads canonical per-org rows |
| 11 | manager | **Export** the figure to Excel (and PDF if offered) | Exported cell **equals** the on-screen figure |
| 12 | client | Log in; view the dashboard/report | Can **see** the figures; **cannot** edit/approve or see PII |

## Expected reconciliation (the point of the scenario)
The **same approved number** should appear in: the review queue (approved), the Executive
achieved column, the Home dashboard, the Funder report figure, and the Excel export — because
all read **approved data, grouped by canonical indicator, against per-org targets**
(see ../reporting-reconciliation.md). Pace/% framing may differ (that doc, §2) — compare the
**achieved volume**, not the RAG colour.

## If a number does NOT match
Do not "fix the display". Use ../reporting-reconciliation.md §3 red-flags to locate the cause
(non-approved data counted? cache instead of per-org rows? canonical vs alias? wrong period?)
and report it. Record the exact surfaces + values that disagreed.

## Multi-project isolation (optional extension)
If a second project is seeded later, confirm an org in both projects reports **different
indicators/targets** per project and that figures don't bleed across projects.
