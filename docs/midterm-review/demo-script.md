# Mid-Term Review — Demonstration Script, Decisions & Roadmap

**Audience:** BONASO management, NAHPA/funder, coordinators, M&E · **Duration:** 15–20 min
Refreshes `documentation/NAHPA_DEMO_SCRIPT_2026-07-15.md` for the current intent-based
navigation and 2026-10-30 state. **Only steps performable in the current environment are
listed.** Prefer **Training Mode** or a demo project for any data entry so live reporting
is never touched.

## Pre-flight (presenter, 10 min before)

- [ ] Confirm `GET /api/health/` → 200 and both containers healthy.
- [ ] Log in once to warm caches (first dashboard load is slowest on the 1 vCPU host).
- [ ] Decide live-vs-training for each step (entry steps → **Training Mode**).
- [ ] Have a coordinator org and a configured project/indicator set in mind.
- [ ] Close heavy dev tooling (IDE/agents) on the host — it competes for CPU.

## Walkthrough

| # | Step | Where | Talking point |
|---|------|-------|---------------|
| 1 | **Log in; show role** | `/login` → header | Two-step Live/Training login; the signed-in role drives what is visible. |
| 2 | **Dashboard / Home** | `/dashboard` | Per-org home overview; RAG status against targets; numbers come from source records. |
| 3 | **Executive view** | `/executive` | Filter-driven programme figures, service pathway, per-CSO compliance — lands on current project. |
| 4 | **Open a project** | `/projects/[id]` | Participating orgs, reporting periods, project-specific indicators & targets. One org can sit in many projects with different indicators. |
| 5 | **Organisation & sub-grantee tree** | `/organizations` | Coordinator → sub-grantee hierarchy; org-level data isolation. |
| 6 | **Indicators & templates** | `/indicators`, workbook layouts | Canonical indicators + aliases + target groups; per-coordinator workbook layouts gate downloads. Names, not numeric IDs. |
| 7 | **A submission & its review** | `/aggregates` → review/flag | Collect → validate → submit → flag (with reason + thread) → correct → approve. Show the audit trail of a correction. |
| 8 | **Reports & filters** | `/funder-reports`, `/explore`, `/analysis/reports` | Funder report builder reads canonical per-org targets; Explore workbench for self-service viz; filters reconcile with source. |
| 9 | **Live vs Training separation** | toggle Training Mode | Same UI, isolated data; training writes cannot touch live (JWT `mode` + `is_training`). |
| 10 | **Permissions & audit** | `/users`, `/audit` | Module-level permissions; a hidden button isn't the control — the backend enforces it. Show audit log of important actions. |
| 11 | **Limitations & next steps** | this pack | Be transparent: host/ops blockers below; mobile not demo'd unless pre-tested. |

### Steps to avoid unless pre-tested
- Mobile (Expo/Capacitor) end-to-end — build/offline sync **not verified this review**.
- Any destructive action (restore, cleanup, bulk operations) — never in a live demo.

## Decisions needed from stakeholders

| # | Decision | Owner | Why it matters |
|---|----------|-------|----------------|
| 1 | **Authorise SSH hardening + security reboot window** (O-1, O-2). | BONASO admin | O-1 is the one critical open risk; reboot applies staged kernel/libc patches (191-day uptime). |
| 2 | **Approve off-site backup destination + credentials** (O-3). | BONASO admin + funder? | Local-only backups are a single-site risk before full rollout. |
| 3 | **Approve host RAM upgrade to ≥8 GB** (O-4). | BONASO admin / procurement | 1 vCPU / 3.8 GB is tight; affects demo and rollout performance. |
| 4 | **Classify target-rollup cache drift** per indicator (D-1). | M&E | Decide intentional headline vs stale cache before any correction; **never blanket-fix**. |
| 5 | **Confirm indicator definitions / aliases / target groups** for FY26/27. | M&E + coordinators | Keeps rollups and funder figures correct across projects/years. |
| 6 | **DPA / data-protection sign-off** for PII handling & retention. | Management / DPO | Compliance is a policy decision, not a code claim. |
| 7 | **Least-privilege user review** (share of admin accounts). | M&E / admin | Reduce standing admin access ahead of full rollout. |

## Post-review roadmap

**Immediate (before full public rollout) — administrator:**
1. SSH hardening (O-1) — `deploy/SSH_HARDENING_CHECKLIST.md`.
2. Security reboot in low-traffic window (O-2) — `deploy/REBOOT_RUNBOOK.md`.
3. Enable off-site backup (O-3) — `deploy/OFFSITE_BACKUP_SETUP.md`.

**Next (weeks):**
4. Host RAM upgrade ≥8 GB (O-4).
5. M&E target-rollup cache classification + per-indicator correction (D-1).
6. Repo housekeeping: relocate loose backup files; fix/remove stale `frontend/CLAUDE.md` (H-1, H-2).

**Later (enhancements, non-blocking):**
7. Mobile end-to-end verification (Expo/Capacitor offline sync) as a formal test pass.
8. Dependency CVE scan + scheduled patch cadence.
9. Broaden automated coverage of the "Implemented, not re-verified" modules (events, social, messaging, support, audit) so they move to **Verified**.

## Honest limits of this review
- Deep pen-test, DR restore drill, dependency CVE scan, and mobile end-to-end were **not**
  re-performed; prior evidence (2026-09-11) is cited where relevant.
- No security audit guarantees a system is secure; findings reflect what was inspected.
- No production data was modified; host/ops blockers require the administrator.
