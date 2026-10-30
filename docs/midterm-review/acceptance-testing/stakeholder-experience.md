# Stakeholder Experience Review (non-technical usability)

**Date:** 2026-10-30. Assesses whether a **non-technical stakeholder** (manager, funder,
coordinator) can understand and use Sesigo. Method: code/heuristic review of routes,
layouts, and UI-state coverage. **Live usability sessions with real users are BLOCKED**
(no participants/test accounts) — findings are heuristic, flagged where live confirmation
is needed. No AI features were added (project no longer uses AI).

## 1. Can a non-technical stakeholder…?

| Goal | Assessment | Evidence / note |
|---|---|---|
| Understand the dashboard | 🟢 Likely | RAG (red/amber/green) status + KPI cards with numerator/denominator; shared status engine |
| Navigate the system | 🟢 Likely | Intent-based sidebar (Analyze / Record / Report / Manage) + utility footer; permission-gated so users see only what they may use |
| Find project information | 🟢 Likely | Projects module; Executive lands on current project/FY automatically |
| Understand indicator performance | 🟡 Mostly | Clear RAG + pace framing, but "pace vs expected-to-date" needs a one-line legend for lay users |
| Identify reporting gaps | 🟢 Good | "Reporting Completeness", "Organisations Submitted", and a "Not Yet Submitted (N)" panel explicitly surface gaps |
| Access relevant reports | 🟢 Likely | Funder Reports + Report Builder + exports, permission-scoped |
| Interpret what's shown | 🟡 Mostly | Some M&E jargon (see §3); otherwise labelled and noted |

## 2. Strengths (professional-grade signals, verified in code)

- **UI-state coverage is broad:** ~72 files with loading states, ~37 with explicit empty
  states (e.g. "Every organisation in scope has submitted 🎉"), ~100 with error handling;
  toast notifications mounted app-wide (`app/layout.tsx`); a dashboard **error boundary**
  (`app/(dashboard)/error.tsx`). This is the hallmark of a mature app, not a prototype.
- **Consistent primitives:** shared Radix-based `components/ui/*`, one RAG status engine,
  consistent KPI cards — layouts and controls look consistent across screens.
- **Role-appropriate views:** the nav and pages hide what a role can't use, so stakeholders
  aren't confronted with irrelevant admin tools (and the backend enforces it anyway).
- **Gap-forward reporting:** completeness and not-submitted panels make "what's missing"
  visible, which is exactly what managers/funders look for.

## 3. Concerns / friction (for a lay audience)

| ID | Issue | Severity | Recommendation |
|----|-------|----------|----------------|
| UX-1 | **M&E terminology** ("Aggregates", "Coordinator rollup", "pace vs expected-to-date", "canonical indicator") is insider language | Medium | Add short tooltips/legends; keep terms (they're correct) but explain on first use. **Copy-only; no nav change.** |
| UX-2 | **Executive / Explore density** — many panels/controls on one screen | Medium | For the demo, rehearse a single clean path; consider a "simple view" later (post-review) |
| UX-3 | **First-load latency** on the 1-vCPU host can read as "broken" to a lay user | Medium | Pre-warm before demo; RAM upgrade (M-4) addresses root cause |
| UX-4 | Pace vs annual-% could confuse ("why is 85% not green?") | Low/Med | One-line legend near the KPI (copy-only) |
| UX-5 | Dense data tables for non-technical viewers | Low | Existing filters/search help; no change needed pre-review |

> All recommendations above are **copy/legend/tooltip** level or post-review — **none change
> navigation, modules, analytics, or permissions** (per your change-control restrictions).

## 4. Broken screens / misleading information?
- **None found** in code review that would mislead a stakeholder. The earlier stale *test*
  mocks (F-1, now fixed) did **not** affect the live pages (the real hooks return full data).
- **Live confirmation still needed** (BLOCKED): a click-through on staging to confirm no
  broken screen, mojibake, or empty panel for a realistic dataset.

## 5. Classification
- **Critical before review:** none (UX is demo-ready; pre-warm the host).
- **Important before wider rollout:** UX-1 (tooltips/legends), UX-3 (RAM), live usability pass.
- **Post-review improvement:** UX-2 simple view, UX-4/UX-5 legends & table affordances.
- **No action required:** nav structure, UI primitives, state coverage.
