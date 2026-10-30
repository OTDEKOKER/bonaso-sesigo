# Interactive Role-by-Role Acceptance Checklist (staging)

**Run on the staging instance** (not production) after `seed_staging`. For each role, test
the **frontend** (what the UI allows) **and** the **backend API** (what the server enforces)
**separately** — a hidden button is not proof; a denied API call is. Mark each ✅/❌/⛔(blocked).

**Login (UI):** two-step login; use the seeded account + `$SESIGO_STAGING_PASSWORD`.
**Login (API, cookie-based):**
```bash
BASE=http://127.0.0.1:18100         # staging backend
curl -s -c jar.txt -X POST $BASE/api/users/request-token/ \
  -H 'Content-Type: application/json' \
  -d '{"username":"stg_officer","password":"'"$SESIGO_STAGING_PASSWORD"'"}'
curl -s -b jar.txt $BASE/api/users/me/          # confirm identity + role
```
Repeat per account (fresh `jar.txt`). Below, "API-deny" = expect HTTP 403/401; "API-allow" = 2xx.

## stg_admin (admin)
| Check | UI | API | Expected |
|---|---|---|---|
| Sees all orgs/projects (cross-org) | | `GET /api/organizations/` returns full tree | ✅ allow |
| User management | visible | `GET /api/users/` | ✅ allow |
| Approve an aggregate | enabled | `POST .../aggregates/<id>/approve/` | ✅ allow |
| System status / backups | visible | `GET /api/system/status/` | ✅ allow |

## stg_manager (M&E Manager, BONASO HQ)
| Check | UI | API | Expected |
|---|---|---|---|
| Sees own tree only (not other coordinators) | scoped | list endpoints scoped | ✅ allow (scoped) |
| Review a submitted aggregate | enabled | `POST .../review/` (own tree) | ✅ allow |
| **Approve** an aggregate | enabled | `POST .../approve/` | ✅ allow |
| User management | hidden | `GET /api/users/` | ❌ API-deny (unless admin-granted) |

## stg_officer (M&E Officer, Coordinator A)
| Check | UI | API | Expected |
|---|---|---|---|
| Sees Coordinator A tree incl. Sub-grantee A1 | scoped | scoped lists | ✅ allow (own tree) |
| Review a submitted aggregate (own tree) | enabled | `POST .../review/` | ✅ allow |
| **Approve** an aggregate | **disabled/absent** | `POST .../approve/` | ❌ **API-deny** (officer can't approve) |
| Act on another coordinator's record | not shown | `POST .../<sibling_id>/review/` | ❌ API-deny (scope) |

## stg_collector (Data Collector, Sub-grantee A1)
| Check | UI | API | Expected |
|---|---|---|---|
| Submit an aggregate for own org | enabled | `POST /api/aggregates/` | ✅ allow |
| **Review / approve** | absent | `POST .../review/` and `.../approve/` | ❌ **API-deny** |
| See sibling org data | not shown | scoped list | ❌ API-deny (own org only) |
| Respondent (PII) entry if applicable | per module | `POST /api/record/...` | ✅ allow (data role) |

## stg_client (Client / Funder) — the critical read-only gate
| Check | UI | API | Expected |
|---|---|---|---|
| View scoped dashboards/reports | visible | `GET` analytics | ✅ allow (read) |
| **Create/edit an aggregate** | absent | `POST`/`PATCH /api/aggregates/` | ❌ **API-deny** |
| **Review/approve/flag/reject** | absent | those actions | ❌ **API-deny** |
| **Respondent PII** | absent | `GET /api/record/respondents/` | ❌ **API-deny (no PII)** |
| Export reports | per grant | `GET .../export` | ✅/❌ per module config |

## Direct-URL probe (frontend guard + backend both hold)
As `stg_client`, hand-type a restricted URL (e.g. `/users` or `/aggregates` entry). Expect:
the route guard redirects/hides **and** the underlying API still denies (check the network
tab shows 403). Record both.

## Evidence already in hand (pre-seed)
The backend verdicts above are already proven at unit level by the 164-test acceptance subset
(e.g. `aggregates/test_permissions.py::test_client_cannot_review_approve_reject_or_flag`) and
by `tests_staging_seed.py` (asserts each seeded account's effective permissions). This
checklist confirms the **same** rules hold **interactively, end-to-end** on staging.
