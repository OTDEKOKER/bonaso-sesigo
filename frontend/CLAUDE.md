# Sesigo Data Portal — Frontend

Next.js (App Router) + React + TypeScript frontend for the Sesigo Data Portal. Tailwind CSS
+ Radix UI primitives (`components/ui/`), Recharts/ECharts for visualisation, Vitest for unit
tests. Packaged for Android via Capacitor.

> The previous version of this file ("Conductor Commands") did not describe this app and has
> been replaced with accurate notes (mid-term review, 2026-10-30).

## Commands

| Task | Command |
|------|---------|
| Dev server (0.0.0.0:3000) | `npm run dev` |
| Production build | `npm run build` (prebuild runs diff-marker + env validation + lint) |
| Start built app | `npm run start` (port `$PORT`, default 13000) |
| Lint | `npm run lint` (`eslint app components hooks lib`) |
| Unit tests | `npm run test` (`vitest run`) · watch: `npm run test:watch` |
| Env sanity check | `npm run check:env` |
| Mobile (Android) | `npm run build:mobile-shell`, `npm run mobile:sync`, `npm run mobile:run:android` |

## Layout

- `app/` — App Router routes. Groups: `(auth)`, `(dashboard)` (main app), `training/`
  (parallel training-mode tree), `api/` (route handlers), plus public `checkin/`, `cso-mapping/`.
- `components/` — presentation. `components/ui/` are shared Radix-based primitives;
  feature folders (`aggregates/`, `analysis/`, `dashboard/`, `cso-mapping/`, …) hold feature UI.
- `lib/` — logic/services layer (keep business logic here, not in components):
  - `lib/api/` — `client.ts` + per-domain services in `lib/api/services/*`.
  - `lib/contexts/` — `auth-context`, `session-mode-context`.
  - `lib/permissions/` — `module-permissions` (`useModulePermissions`), `module-routes`
    (`moduleForPath`, `firstAccessibleRoute`).
  - domain logic: `lib/executive`, `lib/dashboard`, `lib/aggregates`, `lib/visualization`,
    `lib/analytics`, `lib/indicators`, `lib/offline`.
- `hooks/` — shared React hooks. `test/` — Vitest suites. `styles/`, `public/`.

## Conventions that matter

- **Training mode**: the sidebar rewrites hrefs via `toTrainingHref` / `isSharedLiveRoute`
  (`lib/training-mode.ts`); training routes live under `/training/*`. Never let training UI
  write to live endpoints.
- **Permissions**: nav and pages are gated by `useModulePermissions` + `moduleForPath`.
  A hidden button is not security — the backend enforces authorisation.
- **Keep logic testable**: push pure derivation into `lib/` and unit-test it there; prefer
  asserting `lib/` outputs over brittle rendered-label assertions in component tests.
- `prebuild` fails the build on leftover merge/diff markers or invalid env — don't bypass it.
