# Excel / PDF Export Reconciliation Checklist (staging)

Confirms the **rendered export file** matches the on-screen system figures — the one
reconciliation step marked BLOCKED in the earlier pass (needs a running environment). Run on
staging. Pairs with ../reporting-reconciliation.md.

## Pick a like-for-like slice
- One **project** (STG Demo Project FY26/27), one **fully-elapsed quarter** (e.g. Q1), one
  **canonical indicator** (STG HIV tests conducted). Use **approved** data only.

## Compare four points — they should agree on the achieved VOLUME
| # | Source | Where to read | Value |
|---|--------|---------------|-------|
| 1 | Review queue (approved) | sum of approved entries for the slice | ___ |
| 2 | Executive (achieved/volume column, not pace %) | Executive → the indicator row | ___ |
| 3 | Funder report figure | generate for the same indicator/period | ___ |
| 4 | **Excel export** (open the file) | the corresponding cell | ___ |
| 4b | **PDF export** (if offered) | the corresponding figure | ___ |

**Expected:** 1 = 2 = 3 = 4 (= 4b). Record each number.

## Legitimate differences to NOT flag (see reconciliation doc §2)
- RAG **colour** / **pace %** differing from raw annual % — different denominator, same volume.
- "Completeness" vs "organisations submitted" — different measures.
- Different **period/scope** defaults between surfaces — align filters before comparing.
- Explore showing a different number — it's self-service; replicate the official filters.

## Export-specific checks
| Check | Expected |
|---|---|
| Export respects the **current filters** (project/period/org) | figures scoped identically |
| Export respects **permissions** (client export only what they may see) | no over-exposure |
| **Training** data absent from a **live** export | 0 training rows |
| Numeric formatting (rounding, thousands) consistent with UI | no rounding-induced mismatch |
| File opens cleanly (no corruption), headers/labels correct | professional output |

## If a value disagrees
Apply ../reporting-reconciliation.md §3 red-flags (non-approved counted? target cache vs
per-org rows? canonical vs alias? wrong period/scope?). Record the disagreeing sources and
values; do not alter the display to force a match.
