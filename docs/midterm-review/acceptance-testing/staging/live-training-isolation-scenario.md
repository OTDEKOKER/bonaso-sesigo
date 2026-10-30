# Live vs Training Isolation Scenario (staging)

Proves interactively that training activity cannot contaminate live reporting. Run on
staging with synthetic data. The automated proof already exists (see
../live-training-verification.md — all isolation tests pass); this confirms it end-to-end
through the UI + API.

## Setup
- A **live** project (seeded: STG Demo Project FY26/27, `is_training=False`).
- A **training** context (enter Training Mode via the login/toggle). If a training project
  isn't seeded, create one in Training Mode (synthetic).

## Steps

| # | Mode | Action | Expected |
|---|------|--------|----------|
| 1 | Training | Log in to **Training Mode**; note the UI indicates training | Training banner/badge visible |
| 2 | Training | Create an aggregate with a **distinctive value** (e.g. 7777) | Saves in training only |
| 3 | Live | Switch to **Live**; open Home + Executive for the same project/indicator | **7777 does NOT appear** in any live figure |
| 4 | Live | Generate the **Funder report** / **Excel export** | **7777 absent** from report + export |
| 5 | Live | Check analytics / coordinator rollups | **7777 absent** |
| 6 | Training | Return to Training Mode; the 7777 record **is** visible there | Training sees its own data |
| 7 | API | Live session lists aggregates; training record **not** returned | see API check below |

## API check (backend enforcement, cookie-based)
```bash
BASE=http://127.0.0.1:18100
# live session (no training claim) must not see training rows:
curl -s -c live.txt -X POST $BASE/api/users/request-token/ -H 'Content-Type: application/json' \
  -d '{"username":"stg_manager","password":"'"$SESIGO_STAGING_PASSWORD"'"}'
curl -s -b live.txt "$BASE/api/aggregates/?project=<id>" | grep -c 7777   # expect 0
```
(The training session uses the training login path; its token carries the `mode` claim.)

## Safety reminders
- Use **synthetic** values only; never real participant data.
- Do **not** toggle any "include training" admin option while validating live figures.
- Do **not** run training cleanup/reset against anything but staging.
- The default when a session has **no** mode claim is **live** (safe default) — verified in
  `analysis/test_report_isolation.py::test_no_claim_defaults_to_live`.

## Pass criterion
The distinctive training value appears **only** in Training Mode and is **absent** from every
live surface (dashboard, executive, analytics, rollups, funder report, export, API list).
