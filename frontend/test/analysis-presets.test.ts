import { describe, it, expect } from "vitest";

import {
  ANALYSIS_PRESETS,
  presetToQuery,
  type AnalysisPreset,
} from "@/lib/explore/analysis-presets";

// Valid engine enums (mirrors funder_reports.models Dimension/ChartType/TargetMode).
const DIMENSIONS = new Set([
  "none",
  "organization",
  "coordinator",
  "indicator",
  "sex",
  "age",
  "key_population",
  "district",
  "period",
]);
const CHART_TYPES = new Set([
  "achieved_vs_target",
  "grouped_bar",
  "stacked_bar",
  "horizontal_bar",
  "line",
  "pie",
  "heatmap",
  "cascade",
  "table",
  "compliance",
]);
const TARGET_MODES = new Set(["none", "org_quarter", "project"]);

describe("analysis presets", () => {
  it("covers the whole workbook with unique keys", () => {
    expect(ANALYSIS_PRESETS.length).toBe(31);
    const keys = ANALYSIS_PRESETS.map((p) => p.key);
    expect(new Set(keys).size).toBe(keys.length);
  });

  it("every preset uses valid engine enums and non-empty indicators", () => {
    for (const p of ANALYSIS_PRESETS) {
      expect(DIMENSIONS.has(p.groupBy), `${p.key} groupBy`).toBe(true);
      if (p.secondaryGroupBy) {
        expect(DIMENSIONS.has(p.secondaryGroupBy), `${p.key} secondary`).toBe(true);
        // A secondary split that equals the primary is a no-op mistake.
        expect(p.secondaryGroupBy).not.toBe(p.groupBy);
      }
      expect(CHART_TYPES.has(p.chartType), `${p.key} chartType`).toBe(true);
      if (p.targetMode) expect(TARGET_MODES.has(p.targetMode), `${p.key} targetMode`).toBe(true);
      expect(p.indicatorIds.length, `${p.key} indicators`).toBeGreaterThan(0);
      // Labels, when present, must reference indicators the preset actually pulls.
      for (const id of Object.keys(p.indicatorLabels ?? {})) {
        expect(p.indicatorIds).toContain(Number(id));
      }
    }
  });

  it("only overlays a target when grouping by organization/coordinator", () => {
    // The engine skips the target unless the primary dimension is org/coordinator.
    for (const p of ANALYSIS_PRESETS) {
      if (p.targetMode && p.targetMode !== "none") {
        expect(["organization", "coordinator"]).toContain(p.groupBy);
      }
    }
  });

  it("presetToQuery carries period, order, labels and target through", () => {
    const preset: AnalysisPreset = {
      key: "k",
      figure: "Figure X",
      title: "T",
      chartType: "grouped_bar",
      groupBy: "indicator",
      secondaryGroupBy: "sex",
      indicatorIds: [451, 452, 453],
      indicatorLabels: { 451: "Tested for HIV." },
      valueSeriesLabel: "Achieved",
    };
    const q = presetToQuery(preset, { project: 3, periodType: "quarter", fiscalYear: 2026, quarter: 2 });
    expect(q.project).toBe(3);
    expect(q.period_type).toBe("quarter");
    expect(q.quarter).toBe(2);
    expect(q.fiscal_year).toBe(2026);
    expect(q.indicator_ids).toEqual([451, 452, 453]); // order preserved
    expect(q.group_by).toBe("indicator");
    expect(q.secondary_group_by).toBe("sex");
    expect(q.indicator_labels).toEqual({ "451": "Tested for HIV." });
    expect(q.value_series_label).toBe("Achieved");
    expect(q.target_mode).toBe("none");
  });

  it("presetToQuery omits quarter for an annual period", () => {
    const preset = ANALYSIS_PRESETS[0];
    const q = presetToQuery(preset, { project: 3, periodType: "year", fiscalYear: 2026, quarter: 2 });
    expect(q.quarter).toBeUndefined();
    expect(q.period_type).toBe("year");
  });
});
