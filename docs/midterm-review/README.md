# Sesigo Data Portal — Mid-Term Review Pack

**Prepared:** 2026-10-30 · **Audience:** BONASO management, NAHPA/funder, coordinators, M&E
**Status of system:** Live production, pilot/early-rollout stage.

This pack is an **evidence-based consolidation** prepared for the stakeholder mid-term
review. It deliberately **builds on** the substantial assessment work already in the
repository rather than duplicating it, and distinguishes clearly between what was
*inspected*, *verified*, *changed*, and *not verified*.

> **Scope discipline.** Sesigo is a mature, hardened, live system with a demo imminent.
> This review was conducted read-only except for (a) these documents and (b) small,
> explicitly-listed, low-risk fixes proposed and approved individually. **No module
> reorganisation or UI redesign was performed** — the navigation was already reorganised
> into intent-based sections (Analyze / Record / Report / Manage), and sweeping change on
> a live, already-demoed system a week before review would be reckless. In-progress owner
> work on branch `funder-report-xlsx-charts` was left untouched.

## Contents

| Doc | Purpose |
|-----|---------|
| [system-audit.md](system-audit.md) | Prioritised findings (P0–P3), functional readiness matrix, data-integrity & security summary, test evidence |
| [module-catalogue.md](module-catalogue.md) | Every module: purpose, users, dependencies, implementation status |
| [architecture-assessment.md](architecture-assessment.md) | Object-oriented design & architecture review (backend + frontend), problems, prioritised refactor recommendations |
| [duplication-register.md](duplication-register.md) | Duplicate/overlapping functionality audit — evidence-based register, intentional-vs-redundant classification, consolidation grouping |
| [demo-script.md](demo-script.md) | 15–20 min stakeholder walkthrough, decisions needed, post-review roadmap |
| [acceptance-testing/](acceptance-testing/) | Acceptance test report, role-access matrix, workflow results, live/training verification, demo-readiness, stakeholder decisions, remediation roadmap |

## Existing documentation this pack builds on

These were reviewed and are the authoritative source for their areas; the pack references
them rather than restating them.

- `documentation/PRODUCTION_READINESS_ASSESSMENT_2026-09-11.md` — full 18-area readiness review (**CONDITIONAL GO**).
- `documentation/MODULE_SYSTEM_MAP.md` — backend app → API mount → responsibility map.
- `documentation/NAHPA_DEMO_SCRIPT_2026-07-15.md`, `NAHPA_MEETING_BRIEF_2026-07-15.md`, `DEMO_CHECKLIST_2026-07-15.md` — prior stakeholder demo material.
- `documentation/BACKUP_AND_RECOVERY_REPORT.md`, `BACKUP_ADMIN_GUIDE.md` — backup/restore evidence.
- `documentation/NSF_IV_SESIGO_ALIGNMENT_2026-09-11.md` — alignment to Botswana NSF IV.
- `deploy/SSH_HARDENING_CHECKLIST.md`, `REBOOT_RUNBOOK.md`, `OFFSITE_BACKUP_SETUP.md` — operator runbooks for the open host/ops items.

## One-paragraph status

The **application is production-grade**: hardened Django configuration, strong role- and
object-level access control, clean live/training data separation, a config-driven
indicator/reporting model, a working data-collection → review → approval → reporting
pipeline, funder-report generation that reads canonical per-org targets (not a cache), and
valid, restorable backups. The open risks are **host/operations** items that require the
administrator (SSH hardening, a pending security reboot, off-site backup, host RAM) — not
code defects. The headline recommendation is unchanged from 2026-09-11: **CONDITIONAL GO**
— safe to demonstrate and continue piloting; clear the host/ops blockers before opening to
the full user base.
