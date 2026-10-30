# Live / Training Separation — verification

**Date:** 2026-10-30. This is the system's most safety-critical property. No destructive or
production-data tests were run.

## 1. Mechanism (code)

Separation is enforced on multiple independent layers, so a single mistake cannot leak data:

1. **Login/token:** `environment_access` (both/live/training) restricts which environment a
   user may obtain a token for (`users.views.TrainingAwareTokenObtainPairSerializer`); the
   issued JWT carries a **`mode` claim** that is the sole source of the session's environment.
2. **Fact/record flag:** rows carry an `is_training` flag; projects are flagged training vs live.
3. **Query filter:** `apply_training_filter` constrains every scoped queryset to the session's
   mode; live sessions never select training rows and vice-versa.
4. **Routing:** a parallel `/training/*` frontend tree; `toTrainingHref` rewrites nav.
5. **Admin opt-in:** only an explicit admin "include training" path can see both (tested).

## 2. Automated evidence (all PASS this session)

| Test | Proves |
|---|---|
| `respondents/tests_training_isolation.py::test_training_shows_only_training_respondents` | training session sees only training respondents |
| `…::test_live_shows_live_and_uninteracted_respondents` | live session excludes training |
| `analysis/test_report_isolation.py::test_live_report_list_hides_training` | live report list hides training reports |
| `…::test_training_report_list_hides_live` | training report list hides live |
| `…::test_no_claim_defaults_to_live` | missing mode defaults to **live** (safe default) |
| `…::test_live_cannot_retrieve_training_report` / `…_download_training_report` | no cross-mode retrieve/download |
| `…::test_create_in_training_stamps_training` / `…_in_live_stamps_live` | writes stamped with correct env |
| `…::test_scheduled_report_isolated` | background/scheduled reports respect mode |
| `…::test_admin_include_training_sees_both` | only explicit admin opt-in merges |
| `uploads/tests_export_isolation.py::test_training_export_excludes_live_data` | **exports** don't leak live→training |
| `…::test_live_export_excludes_training_data` | exports don't leak training→live |
| `flags/tests_training_isolation.py`, `organizations/tests_training_separation.py`, `messaging/tests_announcement_isolation.py` | flags, org tree, announcements isolated |

**Result: all passing** (part of the 164-test acceptance subset).

## 3. Data-level evidence (prior assessment, 2026-09-11) 🟦

Across **947,641 aggregate facts: 0 training-on-live and 0 live-on-training** contamination;
cross-environment restore is blocked. Not re-counted this pass (would query prod); cited as
the most recent authoritative data-level check.

## 4. Coverage summary

| Surface | Isolation verified? |
|---|---|
| Respondents / interactions | ✅ test |
| Aggregates | ✅ (scope + mode filter) |
| Reports (list/retrieve/download/scheduled) | ✅ test |
| Exports (xlsx) | ✅ test |
| Flags / announcements / org tree | ✅ test |
| Dashboards/analytics | 🟢 code (same `apply_training_filter`) |
| Funder reports | 🟢 code (mode-filtered source) |
| Default when mode absent | ✅ defaults to **live** |

## 5. Contamination risks & limitations (honest)

- **No interactive cross-mode session test** was run in a browser (BLOCKED — needs staging).
  The isolation is proven at the API/query layer, which is where leaks would occur, but a UI
  walk-through (log into training, create a record, confirm it is absent from the live
  dashboard/report/export) should still be done on staging for stakeholder confidence.
- **Mobile** training/live behaviour inspected in code only (not device-tested).
- The "admin include-training" path is powerful by design — ensure demo presenters do **not**
  toggle it while showing "live" figures.

## 6. Verdict
**Live/Training separation is verified at the enforcement layer and historically clean at the
data layer.** Recommended pre-demo confidence step: one scripted interactive cross-mode check
on staging (§5).
