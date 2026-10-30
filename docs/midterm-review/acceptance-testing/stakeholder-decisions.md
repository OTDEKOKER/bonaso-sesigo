# Stakeholder Decisions Required

**Date:** 2026-10-30. Decisions are grouped by owner. Items marked ⛔ block *full rollout*,
not the demo.

## BONASO management
| # | Decision | Why | Blocks |
|---|---|---|---|
| M-1 ⛔ | Authorise **SSH hardening** (key-only, disable root/password, fail2ban) | Internet-exposed root+password SSH is the one critical open risk | Full rollout |
| M-2 ⛔ | Schedule the **security reboot** (kernel/libc patches; 191-day uptime) | Staged patches unapplied | Full rollout |
| M-3 ⛔ | Approve **off-site backup** destination + credentials | Backups are local-only (single-site risk) | Full rollout |
| M-4 | Approve **host RAM upgrade ≥8 GB** | 1 vCPU / 3.8 GB is tight; affects demo + rollout | Performance |
| M-5 | Approve standing up a **seeded staging environment + role test accounts** | Enables real interactive acceptance testing per role | Confidence |
| M-6 | **Least-privilege review** of admin accounts | Reduce standing admin access before rollout | Hygiene |

## M&E
| # | Decision | Why |
|---|---|---|
| ME-1 | Classify **target-rollup cache drift** per indicator (intentional vs stale) | Enables safe correction; **never blanket `--fix`** |
| ME-2 | Confirm **indicator definitions / aliases / target groups** for FY26/27 | Keeps rollups + funder figures correct across projects/years |
| ME-3 | Confirm **approval responsibilities** (officer reviews, manager approves) match policy | The code enforces this split; confirm it's the intended business rule |
| ME-4 | Define which **modules are enabled per project** (e.g. Grants dark/enabled, CSO Mapping) | Avoids showing/enabling features not in scope for a project |

## Coordinators / implementing orgs
| # | Decision | Why |
|---|---|---|
| C-1 | Validate their **org hierarchy position** (coordinator vs sub-grantee) per project | Drives scope and roll-ups |
| C-2 | Confirm **per-coordinator workbook layouts** are current | Layout is the sole download gate |

## Funders / clients
| # | Decision | Why |
|---|---|---|
| F-1 | Confirm **funder report templates/figures** for the current cycle | There is a known duplicate-template hazard (identically-named templates) — confirm the correct one |
| F-2 | Confirm **client (read-only) access scope** is acceptable | Clients can view scoped dashboards/reports; never write or see PII |

## Technical (developer approval before I act)
| # | Decision | Why |
|---|---|---|
| T-1 | Approve/decline the proposed **nav consolidations** (Funder Reports+Builder; DQ+Flags grouping) | UI changes — I report, not auto-apply |
| T-2 | Approve/decline **F-4** (`<Link>` navigation trial) and **god-file decomposition** | Post-review, test-gated |
| T-3 | Approve **shared-aggregation extraction (D-1)** across Analyze surfaces | Behaviour-preserving; needs reconciliation tests |
| T-4 | Approve scope/timing for **interactive + mobile acceptance** on staging | Closes the main acceptance gap |
