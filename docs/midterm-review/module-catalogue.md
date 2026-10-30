# Module Catalogue & Functional Inventory

Derived from the live tree on 2026-10-30: `backend/core/urls.py` (API mounts),
`frontend/app/` (routes), and `frontend/components/layout/app-sidebar.tsx` (navigation).
This extends `documentation/MODULE_SYSTEM_MAP.md` with current status.

## Navigation (as shipped)

The sidebar groups every route into four intent-based sections, all permission-gated
(`useModulePermissions` / `moduleForPath`) and training-mode aware (`toTrainingHref`):

- **Analyze** — Home (dashboard), Executive, Explore, Analytics, Saved Dashboards
- **Record** — Respondents, Aggregates, Events, Social Media, Batch Record, CSO Mapping (dynamic)
- **Report** — Funder Reports, Report Builder, Reporting Periods, Uploads
- **Manage** — Projects, Indicators, Targets, Organizations, Clients, Grants, Users
- **Utility footer** — Training Mode, Support, System Status (admin), Settings, Sign Out

This is coherent, consistently labelled, and already separates day-to-day operation
(Analyze/Record/Report) from administration (Manage + footer). No reorganisation needed.

## Backend app → responsibility → status

Status legend: **V** verified working (evidence cited / covered by passing suite) ·
**I** implemented, not independently re-verified this review · **G** gated/dark.

| App | API mount | Responsibility | Primary users | Status |
|-----|-----------|----------------|---------------|--------|
| `users` | `/api/users/` | JWT auth, users, password reset/expiry, request-access, module permissions | Admin, all | V (auth + module-coverage tests) |
| `profiles` | `/api/profiles/` | User profile + PII | Admin, self | I |
| `organizations` | `/api/organizations/` | Orgs, coordinator/sub-grantee hierarchy, org tree | Admin, coordinators | V (scope tests) |
| `projects` | `/api/manage/` | Projects, project-indicators, per-org targets, target sync | Admin, M&E | V (19 migrations; target-sync tests) |
| `indicators` | `/api/indicators/` | Indicators, canonicalization, aliases, assessments | Admin, M&E | V (canonical tests) |
| `respondents` | `/api/record/` | Respondents → Interactions → Responses; IDOR + training guards | Collectors | V (scope/IDOR tests) |
| `aggregates` | `/api/aggregates/` | Aggregate submissions, review/flag/approve workflow | Collectors, reviewers | V (flagging/resolution tests) |
| `events` | `/api/activities/` | Events + public check-in | Field staff | I |
| `social` | `/api/social/` | Social-media posts | Comms | I |
| `flags` | `/api/flags/` | Data-quality flags + resolution threads | Reviewers | V (recent flag tests) |
| `analysis` | `/api/analysis/` | Dashboards, coordinator rollups, exports | M&E, execs | V (rollup perf + reconciliation) |
| `funder_reports` | `/api/reports/` | Config-driven funder report builder; reads canonical per-org targets | M&E, funders | V/I (tests present; xlsx-charts WIP on branch) |
| `uploads` | `/api/uploads/` | Workbook import/export, file validation, KP backward-compat | Coordinators | V (parity/KP tests) |
| `messaging` | `/api/messages/` | Notifications | All | I |
| `support` | `/api/support/` | Help desk / support tickets | All | I |
| `cso_mapping` | `/api/cso-mapping/` | Public questionnaire + staff read + map + editor | CSOs, M&E | I/G (module-gated) |
| `grants` | `/api/grants/` | Per-org grant/financial accounting | Admin, finance | G (deployed dark, module-gated) |
| `audit` | `/api/audit/` | Audit log of important actions | Admin | I |
| `system_status` | `/api/system/status/` | System health, backups, restore | Admin | V (health smoke) |
| `recovery` | `/api/system/restore/` | Supervised restore | Admin | V (restore --verify passed) |
| `idempotency` | mixin | Offline replay dedup (`X-Idempotency-Key`) | Mobile/offline | V (idempotency tests) |

## Target functional inventory (from the review brief) → where it lives

| Capability | Where | Status |
|---|---|---|
| Overview / dashboards | `/dashboard`, `/executive` | V |
| Projects & configuration | `/projects`, `projects` app | V |
| Clients & funders | `/clients` | I |
| Organisations & hierarchy | `/organizations`, org tree | V |
| Coordinator / sub-grantee mgmt | org hierarchy + targets | V |
| Districts / geo coverage | district fields + CSO map | I |
| Indicators & templates | `/indicators`, workbook layouts | V |
| Data collection & submissions | `/respondents`, `/aggregates`, `/batch-record` | V |
| Data review & approval | `/aggregates` review, `/flags` | V |
| Data-quality management | `/data-quality`, nightly checks | V |
| Reports / analytics / exports | `/analysis/*`, `/funder-reports`, `/explore` | V |
| Users / roles / permissions | `/users`, module permissions | V |
| Audit logs | `audit` app | I |
| Training mode | `/training/*` parallel tree | V (0 contamination, prior assessment) |
| System config / admin | `/settings`, `/system-status` | V |
| Help / support | `/support` | I |

**Note on "I" rows:** "Implemented, not independently re-verified *this* review" is not a
defect claim — most are covered by the passing automated suite (see
[system-audit.md](system-audit.md) §Test evidence). They are flagged only to keep the
verified/unverified line honest for stakeholders.
