"use client";

/**
 * Data source for the Explore workbench.
 *
 * Explore builds charts through the funder-report engine's ad-hoc endpoint
 * (funderReportsService.adhocGenerate), so its numbers are IDENTICAL to the
 * funder report and dashboards — nothing is recomputed or hardcoded here. This
 * hook only supplies the pickers: the active projects and the indicators the
 * user can chart, each carrying the disaggregation dimensions (sex / age / its
 * own category) the data can actually be grouped by.
 */
import { useEffect, useMemo, useState } from "react";

import { indicatorsService, projectsService } from "@/lib/api";

export interface ExploreDimension {
  key: string;
  label: string;
}

export interface ExploreIndicator {
  id: string;
  name: string;
  /** Disaggregation dimensions from the indicator's aggregate config. */
  dimensions: ExploreDimension[];
}

export interface ExploreProject {
  id: number;
  name: string;
}

function normalizeDimensions(config: unknown): ExploreDimension[] {
  const dims = (config as { dimensions?: Array<{ key?: string; label?: string }> } | undefined)?.dimensions;
  if (!Array.isArray(dims)) return [];
  return dims
    .map((d) => ({ key: String(d?.key ?? "").trim(), label: String(d?.label ?? "").trim() }))
    .filter((d) => d.key || d.label);
}

export function useExploreData() {
  const [projects, setProjects] = useState<ExploreProject[]>([]);
  const [indicators, setIndicators] = useState<ExploreIndicator[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState(false);

  useEffect(() => {
    // Runs once on mount; initial state is already isLoading:true / error:false.
    let alive = true;
    Promise.all([
      projectsService.list({ status: "active" }),
      indicatorsService.listAll({ is_active: "true" }),
    ])
      .then(([projectsRes, indicatorRows]) => {
        if (!alive) return;
        setProjects(
          (projectsRes.results ?? []).map((p) => ({ id: Number(p.id), name: p.name })),
        );
        setIndicators(
          indicatorRows.map((row) => ({
            id: String(row.id),
            name: row.name,
            dimensions: normalizeDimensions(
              (row as { aggregate_disaggregation_config?: unknown }).aggregate_disaggregation_config,
            ),
          })),
        );
      })
      .catch(() => {
        if (alive) setError(true);
      })
      .finally(() => {
        if (alive) setIsLoading(false);
      });
    return () => {
      alive = false;
    };
  }, []);

  return useMemo(
    () => ({ projects, indicators, isLoading, error }),
    [projects, indicators, isLoading, error],
  );
}
