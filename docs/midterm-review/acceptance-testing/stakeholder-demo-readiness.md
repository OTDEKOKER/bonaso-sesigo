# Stakeholder Demo Readiness

**Date:** 2026-10-30. Pairs with the existing [demo-script.md](../demo-script.md).

## 1. Ready to demonstrate (confidence: high)

- **Authentication + role identity** (two-step live/training login).
- **Navigation** (Analyze / Record / Report / Manage) — coherent, permission-gated.
- **Dashboards & Executive view** — figures derive from source; FE suite green (88/88).
- **Project → organisation → coordinator → sub-grantee hierarchy** and per-project indicators.
- **Indicators / targets / coordinator roll-ups** (SSoT service).
- **Submission → review → approval** workflow and the **flag/resolution** thread.
- **Funder reports** (reconcile against canonical per-org targets).
- **Live vs Training separation** (toggle; isolation verified at enforcement layer).
- **Permissions & audit** (show that a client/collector cannot approve; show audit trail).

## 2. Demonstrate with care / caveats

- **Exports (xlsx/pdf):** logic verified, but the **rendered file** was not diffed this pass —
  open one export beforehand and confirm it matches the on-screen figures.
- **Explore / Report Builder:** powerful but dense; rehearse a single clean path.
- **"Admin include-training" toggle:** do **not** enable it while presenting live figures.
- **First load is slow** on the 1-vCPU host — pre-warm (log in + open dashboard) 10 min prior.

## 3. Do NOT demonstrate yet (unverified this pass)

- **Mobile / offline sync** on a device — code-inspected only; no device test.
- **Any destructive action** (restore, bulk delete, training reset) — never in a live demo.
- **Raw participant PII** — use Training Mode / synthetic records only.
- Anything requiring the **open host/ops items** (don't showcase SSH/infra).

## 4. Prerequisites (presenter checklist)

- [ ] Confirm `GET /api/health/` = 200; both containers healthy.
- [ ] Pre-warm caches; pick the current project/FY in advance.
- [ ] Decide live-vs-training per step; entry steps → **Training Mode**.
- [ ] Have one export pre-opened and reconciled.
- [ ] Close heavy dev tooling (IDE/agents) on the host — it competes for CPU.
- [ ] Have a coordinator org + sub-grantee org identified for the hierarchy step.
- [ ] **If possible, run the demo against a seeded staging instance, not production.**

## 5. Recommended demonstration sequence (15–20 min)

1. Login + role identity (1 min).
2. Home dashboard + Executive overview (3).
3. Open a project: orgs, periods, indicators, targets (3).
4. Organisation hierarchy: coordinator → sub-grantees (2).
5. A submission → review → approve, with audit trail (4).
6. Funder report / analytics with a period filter; show one reconciled export (3).
7. Toggle Training Mode; show the same screen isolated from live (2).
8. Permissions: show a client cannot approve/see PII (1).
9. Close with limitations + next priorities (1).

## 6. What could go wrong (risk register for the meeting)

| Risk | Likelihood | Mitigation |
|---|---|---|
| Slow first load on 1-vCPU host | Medium | Pre-warm; avoid concurrent heavy tooling |
| Export file figures questioned | Medium | Pre-open + reconcile one export beforehand |
| Presenter leaves "include training" on | Low/High-impact | Checklist; keep toggle off during live figures |
| A role/page behaves unexpectedly (no interactive E2E done) | Medium | Rehearse the exact script; prefer staging |
| Network/cert hiccup | Low | Cert valid to Oct '26 (auto-renew); have health check ready |
| Someone asks for mobile demo | Medium | State honestly: inspected, not device-tested yet |
