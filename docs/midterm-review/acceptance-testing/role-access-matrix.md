# Role-Access Matrix — verified from code + tests

**Date:** 2026-10-30. Enforcement evidence is **backend** (not "the button is hidden").
Sources: `users/models.py`, `users/permissions.py`, `organizations/access.py`, and the
164-test acceptance subset (all passing this session).

## 1. The real role model (do not invent roles)

**Platform role enum** (`User.ROLE_CHOICES`): exactly five —
`admin`, `manager` (M&E Manager), `officer` (M&E Officer), `collector` (Data Collector),
`client` (Client/funder).

Effective capability is a **composite**, not just the enum:

```
capability = role  ×  org position in the project hierarchy (coordinator vs sub-grantee)
                   ×  project assignments (scope)
                   ×  per-user module permissions (UserModulePermission grants/denies)
                   ×  environment_access (both | live | training)
```

So the brief's "coordinator", "sub-grantee", "reviewer/approver", "funder", "viewer" are
**not** enum roles — they are these composites:
- **Coordinator / sub-grantee** = a `manager`/`officer`/`collector` whose `organization` sits
  at that position in the project's hierarchy (POH). Scope follows position.
- **Reviewer/approver** = capability, not a role: review = admin/manager/officer;
  approve = admin/manager only (`can_review_aggregates` / `can_approve_aggregates`).
- **Funder/client** = the `client` role (external, read-only; never writes data; no PII).
- **Viewer** = a `client`, or any role an admin has module-restricted to `view` only.

## 2. Enforcement primitives (code)

| Primitive | Rule | File |
|---|---|---|
| `is_organization_admin` | superuser **or** role==`admin` (NOT Django `is_staff`) → bypasses org scoping | `organizations/access.py:70` |
| `can_submit_aggregates` | admin/manager/officer/collector; **client denied** | `access.py` |
| `can_review_aggregates` | admin/manager/officer (org-scoped) | `access.py` |
| `can_approve_aggregates` | admin/manager only | `access.py` |
| `is_data_entry_user` (PII) | admin/manager/officer/collector; **client + unknown denied** | `access.py:132` |
| `HasModulePermission` + `required_module` | module + per-action grant; explicit deny honoured; admin bypass | `users/permissions.py` |
| `get_user_organization_ids` / POH scope | org + descendants + project scope; admin → no scoping | `access.py:6` |
| `environment_access` | login restricted to live/training/both at token issuance | `users/views.py` |

## 3. Capability matrix (backend-enforced)

Legend: ✅ allowed · 🔶 allowed **within own org + descendants + assigned projects** ·
❌ denied · ➖ n/a. "Reviewer/approver" shown as capabilities of manager/officer.

| Capability / module | admin | manager (M&E) | officer (M&E) | collector | client | Enforcement evidence |
|---|:--:|:--:|:--:|:--:|:--:|---|
| Log in (env-scoped) | ✅ | ✅ | ✅ | ✅ | ✅ | `environment_access` gate |
| See all orgs/projects (cross-org) | ✅ | ❌ (own tree) | ❌ (own tree) | ❌ (own tree) | ❌ (own tree) | `is_organization_admin` bypass vs POH scope; `test_rep1_org_scope` |
| Dashboards / analytics | ✅ | 🔶 | 🔶 | 🔶 | 🔶 (read) | org-scoped querysets |
| Respondents/interactions (PII) | ✅ | 🔶 | 🔶 | 🔶 | ❌ | `IsDataEntryUser`; `test_client_has_no_data_entry_by_default` |
| Submit aggregates | ✅ | 🔶 | 🔶 | 🔶 | ❌ | `test_collector_can_submit_own_org_aggregate`, `test_client_cannot_create_aggregate` |
| Edit aggregates | ✅ | 🔶 | 🔶 | 🔶 | ❌ | `test_client_cannot_update_aggregate` |
| Review / flag / reject | ✅ | 🔶 | 🔶 | ❌ | ❌ | `test_collector_cannot_review`, `test_client_cannot_review_approve_reject_or_flag` |
| **Approve** (final sign-off) | ✅ | 🔶 | ❌ | ❌ | ❌ | `test_officer_defaults_review_not_approve`, `can_approve_aggregates` |
| Act on another org's record (IDOR) | ✅ | ❌ | ❌ | ❌ | ❌ | `test_sub_officer_cannot_see/act_on_sibling_aggregate` |
| Coordinator approve descendant org | ✅ | 🔶 (coord) | ❌ | ❌ | ❌ | `test_coordinator_can_approve_descendant_aggregate` |
| Exports / reports | ✅ | 🔶 | 🔶 | 🔶 (scope) | 🔶 (read) | module `export` action; export isolation tests |
| Funder reports | ✅ | 🔶 | 🔶 | ➖ | 🔶 (read) | `funder_reports` module + canonical-row generation |
| User management | ✅ | ❌* | ❌* | ❌ | ❌ | `users` module; `test_non_admin_cannot_read_defaults` (*unless admin-granted row) |
| Module-permission admin | ✅ | ❌ | ❌ | ❌ | ❌ | `test_put_replaces_permissions_and_audits` (admin only) |
| System status / backups / restore | ✅ | ❌ | ❌ | ❌ | ❌ | admin-gated views |
| Grants (dark, module-gated) | ✅* | ❌* | ❌* | ❌ | ❌ | `GrantsPermission`, deny-by-default |

\* subject to explicit `UserModulePermission` configuration (admins can grant/deny per user).

## 4. Direct-URL / direct-API protection

- **Direct API to restricted endpoints is denied server-side**, independent of the UI:
  `HasModulePermission` runs on the viewset; scope is enforced in `get_queryset`; PII role
  gate is a separate permission class. Proven by the sibling-aggregate and client-write
  denials above (those are API-level tests, not UI tests).
- **Direct URL to a restricted page**: the frontend route guard + module-permission hook
  hide/redirect, **and** the underlying API still denies — so a hand-typed URL cannot read
  protected data even if the page shell renders. (Frontend guard: VERIFIED code; API denial:
  ✅ test.)

## 5. Not verified here (BLOCKED)

- Interactive login as each role in a browser (needs staging + test accounts).
- Per-role behaviour of every *page* (only the API/permission layer is test-proven).
These are process gaps, not known defects — see acceptance-test-report §4.
