# Remediation Roadmap

**Date:** 2026-10-30. Prioritised; owner in brackets. "Done" = applied on branch
`midterm-review-fixes-20261030` (not pushed/deployed).

## 1. Critical — before the stakeholder review
*Nothing code-blocking.* The demo can proceed on current code. Minimum pre-demo actions:
- [ ] Pre-demo rehearsal + cache pre-warm; reconcile one export file (presenter).
- [ ] (Strongly recommended) Run the demo against a **seeded staging** instance, not prod [M-5].
- [ ] One scripted **interactive live↔training check** on staging for confidence
      (live/training §5).

## 2. Important — before wider / full rollout
- [ ] **SSH hardening** [M-1 ⛔] — `deploy/SSH_HARDENING_CHECKLIST.md`.
- [ ] **Security reboot** in a low-traffic window [M-2 ⛔] — `deploy/REBOOT_RUNBOOK.md`.
- [ ] **Off-site backup** enablement [M-3 ⛔] — `deploy/OFFSITE_BACKUP_SETUP.md`.
- [ ] **Host RAM ≥8 GB** [M-4].
- [ ] **Seeded staging + per-role test accounts** [M-5] → complete **interactive & mobile
      acceptance** (the main gap in this pass).
- [ ] **Target-rollup cache classification** per indicator [ME-1] (never blanket-fix).
- [ ] Confirm **funder report template** (duplicate-template hazard) [F-1].

## 3. Improvements — after the review
- [x] Repair stale frontend tests (F-1) — **done** (88/88).
- [x] `STATICFILES_STORAGE` → `STORAGES` (F-2) — **done**.
- [x] Replace stale `frontend/CLAUDE.md` (F-3) — **done**.
- [ ] Nav consolidations: Funder Reports+Builder, DQ+Flags grouping (propose) [T-1].
- [ ] Repo housekeeping: relocate loose backup files (F-5) [owner].
- [ ] Export-file fidelity spot-check harness (xlsx/pdf vs system).

## 4. Longer-term enhancements
- [ ] Decompose oversized modules incrementally, behaviour-preserving + tested
      (`dashboard-chart-card.tsx`, `aggregates/views.py`, `reports-hub.tsx`) [T-2].
- [ ] Extract shared client-side aggregation into `lib/analytics` (D-1) [T-3].
- [ ] Trial Next `<Link>` navigation with live↔training tests (F-4) [T-2].
- [ ] Retire the `coordinator_rollup` compat shim (D-3).
- [ ] CI additions: `madge --circular` (FE), import-graph lint (BE), export-fidelity test.
- [ ] Broaden automated coverage of "Implemented, not re-verified" modules (events, social,
      messaging, support, audit) to move them to Verified.

## 5. Explicitly NOT doing before the review
- No module merges/deletions, no DB schema/record changes, no permission/reporting-rule
  changes, no big-bang refactor, no deploy/push. All such items require explicit approval
  (see stakeholder-decisions §Technical).
