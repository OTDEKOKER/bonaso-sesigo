"use client";

import { useCallback } from "react";

import { ExploreWorkbench } from "@/components/explore/explore-workbench";
import { useExploreData } from "@/lib/explore/use-explore-data";
import { funderReportsService, type AdHocFigureQuery } from "@/lib/api/services/funderReports";
import { coordinatorTargetsService } from "@/lib/api/services/coordinator-targets";
import { useAuth } from "@/lib/contexts/auth-context";

/** Botswana fiscal year starts in April; before April we're still in last FY. */
function currentFiscalStartYear(): number {
  const now = new Date();
  return now.getMonth() + 1 >= 4 ? now.getFullYear() : now.getFullYear() - 1;
}

// Chart building runs the funder-report engine, which is deliberately NOT open to
// data collectors (see funder_reports/permissions.can_use_reports). /explore is
// gated to the broader "dashboard" module, so mirror the engine's role gate here
// to avoid handing collectors a builder that only ever 403s. The backend still
// enforces it regardless.
const REPORT_ROLES = new Set(["admin", "manager", "officer", "coordinator", "client"]);

export default function ExplorePage() {
  const { projects, indicators, isLoading, error } = useExploreData();
  const { user } = useAuth();
  const canBuild = Boolean(user && REPORT_ROLES.has(String(user.role)));

  const generate = useCallback(
    (spec: AdHocFigureQuery) => funderReportsService.adhocGenerate(spec),
    [],
  );

  // Only a project's actual coordinators (cheap endpoint — no rollup actuals),
  // used to populate the top filter bar. Injected so the workbench stays
  // network-free and unit-testable.
  const fetchCoordinators = useCallback(
    (projectId: string) => coordinatorTargetsService.coordinators(projectId),
    [],
  );

  return (
    <ExploreWorkbench
      projects={projects}
      indicators={indicators}
      generate={generate}
      fetchCoordinators={fetchCoordinators}
      defaultFiscalYear={currentFiscalStartYear()}
      canBuild={canBuild}
      isLoading={isLoading}
      error={error}
    />
  );
}
