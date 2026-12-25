"use client";

/**
 * Explore workbench — a self-service canvas where a user builds ANY chart from
 * their indicators, laid out to use the full viewport.
 *
 * Every chart is produced by the funder-report engine's ad-hoc endpoint
 * (injected as `generate`), so Explore numbers are IDENTICAL to the funder
 * report and dashboards and NOTHING is hardcoded: pick indicators + a grouping
 * dimension (CSO, coordinator, indicator/message-type, sex, age, category,
 * period) + an optional second split + a chart type, and the same scope-safe,
 * approved-only engine renders it through the shared FigureChart.
 *
 * A top filter bar (coordinator / sex / period) re-scopes every card live; each
 * card can be opened full-screen, downloaded to Excel, and re-styled (chart type
 * / title) via its settings.
 *
 * Presentational + prop-driven so it unit-tests without any network: the page
 * (`app/(dashboard)/explore/page.tsx`) feeds it projects, indicators, the live
 * `generate` function and a `fetchCoordinators` loader.
 */
import { useEffect, useMemo, useState, type Dispatch, type SetStateAction } from "react";
import {
  BarChart3,
  ChevronDown,
  Download,
  Filter,
  Loader2,
  Maximize2,
  Plus,
  Settings2,
  X,
} from "lucide-react";
import * as XLSX from "xlsx-js-style";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { ScrollArea } from "@/components/ui/scroll-area";
import { FigureChart } from "@/components/funder-reports/FigureChart";
import { triggerBlobDownload } from "@/components/analysis/analytics-utils";
import type {
  AdHocFigureQuery,
  ChartType,
  GeneratedFigure,
} from "@/lib/api/services/funderReports";
import type { ExploreIndicator, ExploreProject } from "@/lib/explore/use-explore-data";
import {
  ANALYSIS_PRESETS,
  ANALYSIS_PROJECT_HINT,
  presetToQuery,
  type AnalysisPreset,
} from "@/lib/explore/analysis-presets";

type DimOpt = { value: string; label: string };

// Primary buckets that don't depend on the mapped indicators.
const STRUCTURAL_DIMS: readonly DimOpt[] = [
  { value: "indicator", label: "Indicator / message type" },
  { value: "organization", label: "CSO / organisation" },
  { value: "coordinator", label: "Coordinator" },
  { value: "period", label: "Reporting period (trend)" },
];

const CHART_TYPES: ReadonlyArray<{ value: ChartType; label: string }> = [
  { value: "grouped_bar", label: "Grouped bar" },
  { value: "stacked_bar", label: "Stacked bar" },
  { value: "horizontal_bar", label: "Horizontal ranked bar" },
  { value: "achieved_vs_target", label: "Achieved vs target" },
  { value: "line", label: "Line (trend)" },
  { value: "pie", label: "Pie / donut" },
  { value: "cascade", label: "Cascade / funnel" },
  { value: "table", label: "Table" },
];

const TARGET_MODES: ReadonlyArray<DimOpt> = [
  { value: "none", label: "No target" },
  { value: "org_quarter", label: "Per-CSO quarterly target" },
  { value: "project", label: "Project target" },
];

// Stored sex values on the aggregate facts (what the filter must pass through).
const SEX_OPTIONS: readonly DimOpt[] = [
  { value: "Female", label: "Female" },
  { value: "Male", label: "Male" },
];

const NO_SECONDARY = "none";

export type ExploreGenerate = (spec: AdHocFigureQuery) => Promise<GeneratedFigure>;
export type FetchCoordinators = (projectId: string) => Promise<Array<{ id: string; name: string }>>;

export type ExploreWorkbenchProps = {
  projects: ExploreProject[];
  indicators: ExploreIndicator[];
  generate: ExploreGenerate;
  /** Loads a project's coordinators for the filter bar. Omit to hide that filter. */
  fetchCoordinators?: FetchCoordinators;
  defaultFiscalYear: number;
  /** Whether the user's role may run the chart engine (mirrors the backend gate). */
  canBuild?: boolean;
  isLoading?: boolean;
  error?: boolean;
};

type CardStatus = "loading" | "ready" | "error";

type ExploreCard = {
  id: string;
  /** The chart's identity (indicators + grouping + labels). Global period/filters
   *  are overlaid at generate time via `effectiveSpec`, so re-scoping re-runs this. */
  baseSpec: AdHocFigureQuery;
  title: string;
  chartType: ChartType;
  status: CardStatus;
  figure?: GeneratedFigure;
  errorMsg?: string;
  /** Set while drilled into a coordinator's sub-recipients; restores on "back". */
  parentSpec?: AdHocFigureQuery;
};

type Density = "comfortable" | "compact";

/**
 * The grouping dimensions offered are structural dims plus the disaggregations
 * the SELECTED indicators actually advertise (sex / age / their own category),
 * so the builder only offers breakdowns the data can produce.
 */
export function groupOptionsFor(selected: readonly ExploreIndicator[]): DimOpt[] {
  const opts: DimOpt[] = [...STRUCTURAL_DIMS];
  const seen = new Set(opts.map((o) => o.value));
  const add = (value: string, label: string) => {
    if (!seen.has(value)) {
      seen.add(value);
      opts.push({ value, label });
    }
  };
  for (const indicator of selected) {
    for (const dim of indicator.dimensions) {
      const key = dim.key.toLowerCase();
      const label = dim.label.trim();
      const ll = label.toLowerCase();
      // Match "age" only as a whole token — not the substring in "…mess-age-s".
      if (key === "sex" || ll === "sex") add("sex", label || "Sex");
      else if (/(^|[_\s])age([_\s]|$)/.test(key) || /\bage\b/.test(ll)) add("age", label || "Age range");
      else add("key_population", label || "Category");
    }
  }
  return opts;
}

function sanitizeFilename(name: string): string {
  return (name || "chart").replace(/[^a-z0-9]+/gi, "_").replace(/^_+|_+$/g, "").slice(0, 80) || "chart";
}

const XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

type Cell = string | number;

/** Rows for one figure: title, period, header, then categories × series + target. */
function figureToAoA(figure: GeneratedFigure): Cell[][] {
  const hasTarget = Array.isArray(figure.target) && figure.target.length > 0;
  const hasAch = Array.isArray(figure.achievement_percent) && figure.achievement_percent.length > 0;
  const header: Cell[] = [
    "Category",
    ...figure.series.map((s) => s.name),
    ...(hasTarget ? ["Target"] : []),
    ...(hasAch ? ["Achievement %"] : []),
  ];
  const bodyRows: Cell[][] = figure.categories.map((cat, i) => [
    cat,
    ...figure.series.map((s) => Number(s.data[i] ?? 0)),
    ...(hasTarget ? [Number(figure.target![i] ?? 0)] : []),
    ...(hasAch ? [figure.achievement_percent![i] ?? ""] : []),
  ]);
  return [
    [figure.title || "Visualization"],
    ...(figure.period_label ? [[figure.period_label] as Cell[]] : []),
    [],
    header,
    ...bodyRows,
  ];
}

function colWidthsFor(aoa: Cell[][]): { wch: number }[] {
  const cols = Math.max(1, ...aoa.map((r) => r.length));
  return Array.from({ length: cols }, (_, i) => ({ wch: i === 0 ? 44 : 16 }));
}

function aoaToSheet(aoa: Cell[][]): XLSX.WorkSheet {
  const ws = XLSX.utils.aoa_to_sheet(aoa);
  ws["!cols"] = colWidthsFor(aoa);
  return ws;
}

function workbookToBlob(wb: XLSX.WorkBook): Blob {
  return new Blob([XLSX.write(wb, { bookType: "xlsx", type: "array" })], { type: XLSX_MIME });
}

/** Build a single-sheet .xlsx workbook from one figure. */
function figureToExcel(figure: GeneratedFigure): Blob {
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(wb, aoaToSheet(figureToAoA(figure)), "Data");
  return workbookToBlob(wb);
}

/** Compact multi-select filter (button + checkbox popover). */
function MultiSelectFilter({
  label,
  options,
  selected,
  onToggle,
  onClear,
  emptyHint,
}: {
  label: string;
  options: readonly DimOpt[];
  selected: string[];
  onToggle: (value: string) => void;
  onClear: () => void;
  emptyHint?: string;
}) {
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="outline" size="sm" className="h-8 gap-1">
          {label}
          {selected.length > 0 && (
            <span className="rounded bg-primary/10 px-1 text-xs font-medium text-primary">{selected.length}</span>
          )}
          <ChevronDown className="h-3.5 w-3.5 opacity-60" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-64 p-0">
        <ScrollArea className="max-h-64">
          <div className="p-1">
            {options.length === 0 && (
              <p className="p-2 text-xs text-muted-foreground">{emptyHint ?? "No options."}</p>
            )}
            {options.map((option) => (
              <label
                key={option.value}
                className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-muted"
              >
                <input
                  type="checkbox"
                  checked={selected.includes(option.value)}
                  onChange={() => onToggle(option.value)}
                />
                <span className="truncate">{option.label}</span>
              </label>
            ))}
          </div>
        </ScrollArea>
        {selected.length > 0 && (
          <div className="border-t p-1">
            <Button variant="ghost" size="sm" className="h-7 w-full justify-start text-xs" onClick={onClear}>
              Clear {label.toLowerCase()}
            </Button>
          </div>
        )}
      </PopoverContent>
    </Popover>
  );
}

let cardSeq = 0;

export function ExploreWorkbench({
  projects,
  indicators,
  generate,
  fetchCoordinators,
  defaultFiscalYear,
  canBuild = true,
  isLoading = false,
  error = false,
}: ExploreWorkbenchProps) {
  const indicatorsById = useMemo(() => {
    const map = new Map<string, ExploreIndicator>();
    for (const indicator of indicators) map.set(indicator.id, indicator);
    return map;
  }, [indicators]);

  const [cards, setCards] = useState<ExploreCard[]>([]);
  const [density, setDensity] = useState<Density>("comfortable");
  const [builderOpen, setBuilderOpen] = useState(false);
  const [galleryOpen, setGalleryOpen] = useState(false);
  const [selectedPresetKeys, setSelectedPresetKeys] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);

  const [projectId, setProjectId] = useState<string>("");
  const [periodType, setPeriodType] = useState<"quarter" | "year">("quarter");
  const [quarter, setQuarter] = useState<string>("1");
  const [fiscalYear, setFiscalYear] = useState<string>(String(defaultFiscalYear));

  // Global filters (applied to every card on Apply).
  const [filterCoordinators, setFilterCoordinators] = useState<string[]>([]);
  const [filterSex, setFilterSex] = useState<string[]>([]);
  const [coordinatorOptions, setCoordinatorOptions] = useState<DimOpt[]>([]);

  // Per-card overlays.
  const [expandedCardId, setExpandedCardId] = useState<string | null>(null);
  const [settingsCardId, setSettingsCardId] = useState<string | null>(null);
  const [settingChartType, setSettingChartType] = useState<ChartType>("grouped_bar");
  const [settingTitle, setSettingTitle] = useState("");
  const [settingGroupBy, setSettingGroupBy] = useState<string>("indicator");
  const [settingIndicatorIds, setSettingIndicatorIds] = useState<string[]>([]);
  const [settingSearch, setSettingSearch] = useState("");

  const [draftType, setDraftType] = useState<ChartType>("grouped_bar");
  const [draftGroupBy, setDraftGroupBy] = useState<string>("indicator");
  const [draftSecondary, setDraftSecondary] = useState<string>(NO_SECONDARY);
  const [draftTargetMode, setDraftTargetMode] = useState<string>("none");
  const [draftIndicatorIds, setDraftIndicatorIds] = useState<string[]>([]);
  const [draftTitle, setDraftTitle] = useState("");
  const [search, setSearch] = useState("");

  // Default the project to the first once loaded.
  const effectiveProjectId = projectId || (projects[0] ? String(projects[0].id) : "");

  // Load the coordinator filter options for the active project (injected loader).
  useEffect(() => {
    if (!fetchCoordinators || !effectiveProjectId) {
      setCoordinatorOptions([]);
      return;
    }
    let alive = true;
    fetchCoordinators(effectiveProjectId)
      .then((rows) => {
        if (alive) setCoordinatorOptions(rows.map((r) => ({ value: String(r.id), label: r.name })));
      })
      .catch(() => {
        if (alive) setCoordinatorOptions([]);
      });
    return () => {
      alive = false;
    };
  }, [fetchCoordinators, effectiveProjectId]);

  const selectedIndicators = useMemo(
    () => draftIndicatorIds.map((id) => indicatorsById.get(id)).filter(Boolean) as ExploreIndicator[],
    [draftIndicatorIds, indicatorsById],
  );

  const groupOptions = useMemo(() => groupOptionsFor(selectedIndicators), [selectedIndicators]);
  const secondaryOptions = useMemo<DimOpt[]>(
    () => [{ value: NO_SECONDARY, label: "None" }, ...groupOptions.filter((o) => o.value !== draftGroupBy)],
    [groupOptions, draftGroupBy],
  );

  const pickable = useMemo(() => {
    const query = search.trim().toLowerCase();
    return indicators
      .map((indicator) => ({ id: indicator.id, label: indicator.name }))
      .filter((option) => !query || option.label.toLowerCase().includes(query));
  }, [indicators, search]);

  const toggleDraftIndicator = (id: string) =>
    setDraftIndicatorIds((prev) => (prev.includes(id) ? prev.filter((existing) => existing !== id) : [...prev, id]));

  const canAddCard = Boolean(effectiveProjectId) && draftIndicatorIds.length > 0;
  const filtersActive = filterCoordinators.length > 0 || filterSex.length > 0;

  const resetDraft = () => {
    setDraftIndicatorIds([]);
    setDraftTitle("");
    setDraftSecondary(NO_SECONDARY);
    setSearch("");
  };

  const autoTitleFor = (): string => {
    const dimLabel = groupOptions.find((o) => o.value === draftGroupBy)?.label ?? "Value";
    if (draftIndicatorIds.length === 1) return indicatorsById.get(draftIndicatorIds[0])?.name ?? "Visualization";
    return `${draftIndicatorIds.length} indicators by ${dimLabel.toLowerCase()}`;
  };

  // Overlay the CURRENT global period + filters onto a card's identity spec.
  // Keeps each card re-scopable: change a filter, re-run the same base spec.
  const effectiveSpec = (base: AdHocFigureQuery): AdHocFigureQuery => ({
    ...base,
    period_type: periodType,
    fiscal_year: Number(fiscalYear),
    quarter: periodType === "quarter" ? Number(quarter) : undefined,
    // Global filters win; otherwise keep any per-card scope baked into the spec
    // (e.g. a drill-down that pins one coordinator's sub-recipients).
    coordinator: filterCoordinators.length ? filterCoordinators : base.coordinator,
    sex: filterSex.length ? filterSex : base.sex,
  });

  const applyResult = (id: string) => ({
    ok: (figure: GeneratedFigure) =>
      setCards((prev) => prev.map((c) => (c.id === id ? { ...c, status: "ready" as const, figure, errorMsg: undefined } : c))),
    fail: (err: unknown) =>
      setCards((prev) =>
        prev.map((c) =>
          c.id === id
            ? { ...c, status: "error" as const, errorMsg: err instanceof Error ? err.message : "Could not generate this chart." }
            : c,
        ),
      ),
  });

  // Add a new loading card and resolve it through the live engine.
  const launchCard = (baseSpec: AdHocFigureQuery): Promise<void> => {
    cardSeq += 1;
    const id = `card-${cardSeq}`;
    const title = (baseSpec.title as string) || "Visualization";
    const chartType = baseSpec.chart_type ?? "grouped_bar";
    setCards((prev) => [...prev, { id, baseSpec, title, chartType, status: "loading" }]);
    const { ok, fail } = applyResult(id);
    return generate(effectiveSpec(baseSpec)).then(ok).catch(fail);
  };

  // Re-run an existing card against the current period + filters.
  const regenerateCard = (card: ExploreCard): Promise<void> => {
    setCards((prev) => prev.map((c) => (c.id === card.id ? { ...c, status: "loading", errorMsg: undefined } : c)));
    const { ok, fail } = applyResult(card.id);
    return generate(effectiveSpec(card.baseSpec)).then(ok).catch(fail);
  };

  // Match a coordinator bar's label back to its org id.
  const coordinatorIdFor = (name: string): string | undefined => {
    const key = name.trim().toLowerCase();
    return coordinatorOptions.find((o) => o.label.trim().toLowerCase() === key)?.value;
  };

  // Only coordinator-grouped charts (not already drilled) can drill, and only
  // once we know the coordinator ids to filter by.
  const canDrill = (card: ExploreCard) =>
    coordinatorOptions.length > 0 && !card.parentSpec && String(card.baseSpec.group_by) === "coordinator";

  // Click a coordinator bar → show that coordinator's sub-recipients (group by
  // organisation, scoped to its subtree). Keeps the original spec for "back".
  const drillIntoSubs = (card: ExploreCard, coordinatorName: string) => {
    const coordId = coordinatorIdFor(coordinatorName);
    if (!coordId) return;
    const drilled: AdHocFigureQuery = {
      ...card.baseSpec,
      group_by: "organization",
      coordinator: [coordId],
      title: `${card.baseSpec.title ?? card.title} — ${coordinatorName}`,
    };
    setCards((prev) =>
      prev.map((c) =>
        c.id === card.id
          ? { ...c, parentSpec: card.baseSpec, baseSpec: drilled, title: drilled.title as string, status: "loading" }
          : c,
      ),
    );
    const { ok, fail } = applyResult(card.id);
    generate(effectiveSpec(drilled)).then(ok).catch(fail);
  };

  const isOrgGrouped = (card: ExploreCard) => String(card.baseSpec.group_by) === "organization";

  // Coverage view: include assigned-but-not-reporting orgs as zero bars.
  const toggleNonReporting = (card: ExploreCard) => {
    const next = !card.baseSpec.include_non_reporting;
    const newBase: AdHocFigureQuery = { ...card.baseSpec, include_non_reporting: next };
    setCards((prev) => prev.map((c) => (c.id === card.id ? { ...c, baseSpec: newBase } : c)));
    void regenerateCard({ ...card, baseSpec: newBase });
  };

  const drillBack = (card: ExploreCard) => {
    if (!card.parentSpec) return;
    const restored = card.parentSpec;
    setCards((prev) =>
      prev.map((c) =>
        c.id === card.id
          ? { ...c, baseSpec: restored, parentSpec: undefined, title: (restored.title as string) ?? c.title, status: "loading" }
          : c,
      ),
    );
    const { ok, fail } = applyResult(card.id);
    generate(effectiveSpec(restored)).then(ok).catch(fail);
  };

  const addCard = () => {
    if (!canAddCard) return;
    // Keep only a secondary that still makes sense for the chosen primary.
    const secondary = draftSecondary !== NO_SECONDARY && draftSecondary !== draftGroupBy ? draftSecondary : undefined;
    const spec: AdHocFigureQuery = {
      project: Number(effectiveProjectId),
      period_type: periodType,
      fiscal_year: Number(fiscalYear),
      quarter: periodType === "quarter" ? Number(quarter) : undefined,
      indicator_ids: [...draftIndicatorIds],
      group_by: draftGroupBy,
      secondary_group_by: secondary,
      chart_type: draftType,
      target_mode: draftTargetMode,
      title: draftTitle.trim() || autoTitleFor(),
    };
    setBuilderOpen(false);
    resetDraft();
    void launchCard(spec);
  };

  const openGallery = () => {
    // Pre-select the project these presets were mapped against (NAHPA 2026/27) and
    // default to the annual (programme-to-date) window, which is what the analysis
    // workbook reports. Both stay user-editable in the dialog.
    const target = projects.find((p) => p.name.includes(ANALYSIS_PROJECT_HINT));
    if (target) setProjectId(String(target.id));
    setPeriodType("year");
    setSelectedPresetKeys(new Set(ANALYSIS_PRESETS.map((p) => p.key)));
    setGalleryOpen(true);
  };

  const togglePreset = (key: string) =>
    setSelectedPresetKeys((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  // Sequential on purpose: the prod host is single-vCPU and each figure runs the
  // aggregation engine, so we never fire dozens of heavy calls at once.
  const runSequentially = async (specs: AdHocFigureQuery[]) => {
    setBusy(true);
    try {
      for (const spec of specs) {
        await launchCard(spec);
      }
    } finally {
      setBusy(false);
    }
  };

  const addSelectedPresets = async () => {
    if (!effectiveProjectId || selectedPresetKeys.size === 0) return;
    const chosen: AnalysisPreset[] = ANALYSIS_PRESETS.filter((p) => selectedPresetKeys.has(p.key));
    const period = {
      project: Number(effectiveProjectId),
      periodType,
      fiscalYear: Number(fiscalYear),
      quarter: Number(quarter),
    } as const;
    setGalleryOpen(false);
    await runSequentially(chosen.map((preset) => presetToQuery(preset, period)));
  };

  const applyFilters = async () => {
    const snapshot = cards;
    if (snapshot.length === 0) return;
    setBusy(true);
    try {
      for (const card of snapshot) {
        await regenerateCard(card);
      }
    } finally {
      setBusy(false);
    }
  };

  const clearFilters = () => {
    setFilterCoordinators([]);
    setFilterSex([]);
  };

  const toggleFrom = (setter: Dispatch<SetStateAction<string[]>>) => (value: string) =>
    setter((prev) => (prev.includes(value) ? prev.filter((v) => v !== value) : [...prev, value]));

  const removeCard = (id: string) => setCards((prev) => prev.filter((card) => card.id !== id));

  const downloadCard = (card: ExploreCard) => {
    if (!card.figure) return;
    triggerBlobDownload(figureToExcel(card.figure), `${sanitizeFilename(card.title)}.xlsx`);
  };

  // Every chart currently on the canvas → ONE worksheet, each chart's data block
  // stacked with two blank rows between them.
  const readyCards = cards.filter((c) => c.status === "ready" && c.figure);
  const downloadAll = () => {
    if (readyCards.length === 0) return;
    const rows: (string | number)[][] = [];
    readyCards.forEach((card, i) => {
      if (i > 0) rows.push([], []);
      for (const row of figureToAoA(card.figure!)) rows.push(row);
    });
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, aoaToSheet(rows), "Charts");
    triggerBlobDownload(workbookToBlob(wb), "explore-charts.xlsx");
  };

  const openSettings = (card: ExploreCard) => {
    setSettingChartType(card.chartType);
    setSettingTitle(card.title);
    setSettingGroupBy(String(card.baseSpec.group_by ?? "indicator"));
    setSettingIndicatorIds((card.baseSpec.indicator_ids ?? []).map(String));
    setSettingSearch("");
    setSettingsCardId(card.id);
  };

  const toggleSettingIndicator = (id: string) =>
    setSettingIndicatorIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));

  const settingIndicators = useMemo(
    () => settingIndicatorIds.map((id) => indicatorsById.get(id)).filter(Boolean) as ExploreIndicator[],
    [settingIndicatorIds, indicatorsById],
  );
  const settingGroupOptions = useMemo(() => groupOptionsFor(settingIndicators), [settingIndicators]);
  const settingPickable = useMemo(() => {
    const query = settingSearch.trim().toLowerCase();
    return indicators
      .map((indicator) => ({ id: indicator.id, label: indicator.name }))
      .filter((option) => !query || option.label.toLowerCase().includes(query));
  }, [indicators, settingSearch]);

  // Chart type + title are presentation-only (FigureChart renders from the same
  // payload), so they apply instantly. Changing the indicators or grouping needs
  // the engine, so re-run that card when either actually changed.
  const applySettings = () => {
    if (!settingsCardId) return;
    const card = cards.find((c) => c.id === settingsCardId);
    if (!card) {
      setSettingsCardId(null);
      return;
    }
    const prevIds = (card.baseSpec.indicator_ids ?? []).map(String);
    const idsChanged =
      settingIndicatorIds.length !== prevIds.length || settingIndicatorIds.some((id, i) => id !== prevIds[i]);
    const groupChanged = String(card.baseSpec.group_by ?? "indicator") !== settingGroupBy;
    const needsRerun = (idsChanged || groupChanged) && settingIndicatorIds.length > 0;

    // Drop a secondary split that no longer differs from the (possibly new) primary.
    const secondary =
      card.baseSpec.secondary_group_by && card.baseSpec.secondary_group_by !== settingGroupBy
        ? card.baseSpec.secondary_group_by
        : undefined;
    const newBaseSpec: AdHocFigureQuery = {
      ...card.baseSpec,
      chart_type: settingChartType,
      title: settingTitle,
      group_by: settingGroupBy,
      secondary_group_by: secondary,
      indicator_ids: needsRerun ? [...settingIndicatorIds] : card.baseSpec.indicator_ids,
    };

    setSettingsCardId(null);
    if (needsRerun) {
      // Re-run through the engine with the edited indicators/grouping.
      setCards((prev) =>
        prev.map((c) =>
          c.id === card.id ? { ...c, baseSpec: newBaseSpec, chartType: settingChartType, title: settingTitle } : c,
        ),
      );
      void regenerateCard({ ...card, baseSpec: newBaseSpec });
    } else {
      // Presentational-only change — patch in place, no engine call.
      setCards((prev) =>
        prev.map((c) =>
          c.id === card.id
            ? {
                ...c,
                chartType: settingChartType,
                title: settingTitle,
                baseSpec: newBaseSpec,
                figure: c.figure ? { ...c.figure, chart_type: settingChartType, title: settingTitle } : c.figure,
              }
            : c,
        ),
      );
    }
  };

  const expandedCard = cards.find((c) => c.id === expandedCardId);
  const cardMinHeight = density === "compact" ? "min-h-[280px]" : "min-h-[380px]";
  const gridGap = density === "compact" ? "gap-3" : "gap-4";

  const periodControls = (idPrefix: string) => (
    <>
      <Select value={periodType} onValueChange={(value) => setPeriodType(value as "quarter" | "year")}>
        <SelectTrigger className="h-8 w-[110px]" aria-label={`${idPrefix} period type`}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="quarter">Quarter</SelectItem>
          <SelectItem value="year">Annual</SelectItem>
        </SelectContent>
      </Select>
      {periodType === "quarter" && (
        <Select value={quarter} onValueChange={setQuarter}>
          <SelectTrigger className="h-8 w-[80px]" aria-label={`${idPrefix} quarter`}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {[1, 2, 3, 4].map((q) => (
              <SelectItem key={q} value={String(q)}>
                Q{q}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )}
      <input
        value={fiscalYear}
        onChange={(event) => setFiscalYear(event.target.value)}
        inputMode="numeric"
        aria-label={`${idPrefix} fiscal year`}
        className="h-8 w-[72px] rounded-md border border-border bg-background px-2 text-sm"
      />
    </>
  );

  return (
    <div className="flex h-[calc(100vh-3.5rem)] flex-col gap-3 p-3 sm:p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-semibold">Explore</h1>
          <p className="text-xs text-muted-foreground">
            Build any chart from your indicators — same live data as the funder report, nothing hardcoded.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <div className="inline-flex rounded-md border border-border p-0.5" role="group" aria-label="Card density">
            <Button
              variant={density === "comfortable" ? "secondary" : "ghost"}
              size="sm"
              className="h-7 px-2 text-xs"
              aria-pressed={density === "comfortable"}
              onClick={() => setDensity("comfortable")}
            >
              Comfortable
            </Button>
            <Button
              variant={density === "compact" ? "secondary" : "ghost"}
              size="sm"
              className="h-7 px-2 text-xs"
              aria-pressed={density === "compact"}
              onClick={() => setDensity("compact")}
            >
              Compact
            </Button>
          </div>
          <Button
            variant="outline"
            size="sm"
            onClick={downloadAll}
            disabled={readyCards.length === 0}
            title="Download every chart on the canvas into one Excel sheet"
          >
            <Download className="mr-1 h-4 w-4" />
            Download all{readyCards.length > 0 ? ` (${readyCards.length})` : ""}
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={openGallery}
            disabled={isLoading || error || !canBuild || busy}
          >
            <BarChart3 className="mr-1 h-4 w-4" />
            Analysis figures
          </Button>
          <Button size="sm" onClick={() => setBuilderOpen(true)} disabled={isLoading || error || !canBuild}>
            <Plus className="mr-1 h-4 w-4" />
            Add visualization
          </Button>
        </div>
      </div>

      {/* Filter bar — re-scopes every card on Apply. */}
      {canBuild && !isLoading && !error && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-muted/30 px-2 py-1.5">
          <span className="flex items-center gap-1 text-xs font-medium text-muted-foreground">
            <Filter className="h-3.5 w-3.5" /> Filters
          </span>
          <MultiSelectFilter
            label="Coordinator"
            options={coordinatorOptions}
            selected={filterCoordinators}
            onToggle={toggleFrom(setFilterCoordinators)}
            onClear={() => setFilterCoordinators([])}
            emptyHint="No coordinators for this project."
          />
          <MultiSelectFilter
            label="Sex"
            options={SEX_OPTIONS}
            selected={filterSex}
            onToggle={toggleFrom(setFilterSex)}
            onClear={() => setFilterSex([])}
          />
          <span className="mx-1 h-5 w-px bg-border" aria-hidden />
          {periodControls("Filter")}
          <span className="ml-auto flex items-center gap-2">
            {filtersActive && (
              <Button variant="ghost" size="sm" className="h-8 text-xs" onClick={clearFilters}>
                Clear
              </Button>
            )}
            <Button size="sm" className="h-8" onClick={applyFilters} disabled={busy || cards.length === 0}>
              {busy ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : null}
              Apply to all
            </Button>
          </span>
        </div>
      )}

      <div className="min-h-0 flex-1 overflow-auto">
        {isLoading ? (
          <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
            Loading your data…
          </div>
        ) : error ? (
          <div className="flex h-full items-center justify-center text-sm text-destructive">
            Could not load your data.
          </div>
        ) : !canBuild ? (
          <div className="flex h-full flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border px-6 text-center">
            <p className="text-sm font-medium text-foreground">Chart building isn&apos;t available for your role</p>
            <p className="max-w-md text-xs text-muted-foreground">
              Building visualizations here runs the reporting engine, which is limited to M&amp;E and
              programme roles. Ask an administrator if you need access.
            </p>
          </div>
        ) : cards.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center gap-3 rounded-xl border border-dashed border-border text-center">
            <p className="text-sm text-muted-foreground">
              Your canvas is empty. Build any chart from your indicators, or load the
              analysis figures.
            </p>
            <div className="flex flex-wrap items-center justify-center gap-2">
              <Button size="sm" variant="outline" onClick={openGallery} disabled={busy}>
                <BarChart3 className="mr-1 h-4 w-4" />
                Analysis figures
              </Button>
              <Button size="sm" onClick={() => setBuilderOpen(true)}>
                <Plus className="mr-1 h-4 w-4" />
                Add your first visualization
              </Button>
            </div>
          </div>
        ) : (
          <div className={`grid ${gridGap} grid-cols-1 lg:grid-cols-2 2xl:grid-cols-3`}>
            {cards.map((card) => (
              <div
                key={card.id}
                className={`flex ${cardMinHeight} flex-col rounded-xl border border-border bg-card p-3 shadow-sm`}
              >
                <div className="mb-2 flex items-center justify-between gap-2">
                  <div className="min-w-0">
                    <span className="block truncate text-sm font-medium" title={card.title}>
                      {card.title}
                    </span>
                    {card.parentSpec ? (
                      <button
                        type="button"
                        onClick={() => drillBack(card)}
                        className="text-xs font-medium text-primary hover:underline"
                      >
                        ← Back to coordinators
                      </button>
                    ) : canDrill(card) && card.status === "ready" && card.figure ? (
                      <Popover>
                        <PopoverTrigger asChild>
                          <button type="button" className="text-xs font-medium text-primary hover:underline">
                            ↳ Sub-recipients ▾
                          </button>
                        </PopoverTrigger>
                        <PopoverContent align="start" className="w-60 p-1">
                          <p className="px-2 py-1 text-[11px] text-muted-foreground">
                            Drill into a coordinator&apos;s sub-recipients (or click its bar):
                          </p>
                          <ScrollArea className="max-h-56">
                            {card.figure.categories.filter((c) => coordinatorIdFor(c)).map((c) => (
                              <button
                                key={c}
                                type="button"
                                onClick={() => drillIntoSubs(card, c)}
                                className="block w-full truncate rounded px-2 py-1 text-left text-sm hover:bg-muted"
                              >
                                {c}
                              </button>
                            ))}
                          </ScrollArea>
                        </PopoverContent>
                      </Popover>
                    ) : null}
                    {isOrgGrouped(card) && card.status === "ready" && (
                      <label className="mt-0.5 flex items-center gap-1 text-[11px] text-muted-foreground">
                        <input
                          type="checkbox"
                          checked={Boolean(card.baseSpec.include_non_reporting)}
                          onChange={() => toggleNonReporting(card)}
                        />
                        Show non-reporting subs
                      </label>
                    )}
                  </div>
                  <div className="flex shrink-0 items-center gap-0.5">
                    {card.status === "ready" && card.figure && (
                      <>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-6 w-6 p-0"
                          aria-label={`Settings for ${card.title}`}
                          onClick={() => openSettings(card)}
                        >
                          <Settings2 className="h-3.5 w-3.5" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-6 w-6 p-0"
                          aria-label={`Expand ${card.title}`}
                          onClick={() => setExpandedCardId(card.id)}
                        >
                          <Maximize2 className="h-3.5 w-3.5" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-6 w-6 p-0"
                          aria-label={`Download ${card.title} as Excel`}
                          onClick={() => downloadCard(card)}
                        >
                          <Download className="h-3.5 w-3.5" />
                        </Button>
                      </>
                    )}
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-6 w-6 p-0"
                      aria-label={`Remove ${card.title}`}
                      onClick={() => removeCard(card.id)}
                    >
                      <X className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
                <div className="min-h-0 flex-1 overflow-auto">
                  {card.status === "loading" ? (
                    <div className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground">
                      <Loader2 className="h-4 w-4 animate-spin" /> Generating…
                    </div>
                  ) : card.status === "error" ? (
                    <div className="flex h-full items-center justify-center px-4 text-center text-sm text-destructive">
                      {card.errorMsg}
                    </div>
                  ) : card.figure ? (
                    <FigureChart
                      figure={card.figure}
                      height={density === "compact" ? 220 : 300}
                      colorByCategory
                      onCategoryClick={canDrill(card) ? (name) => drillIntoSubs(card, name) : undefined}
                    />
                  ) : null}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Full-screen view of one chart. The DialogContent default caps at
          sm:max-w-lg, so override the sm breakpoint too or it stays narrow. */}
      <Dialog open={Boolean(expandedCard)} onOpenChange={(open) => !open && setExpandedCardId(null)}>
        <DialogContent className="max-h-[95vh] w-[95vw] max-w-[95vw] overflow-y-auto sm:max-w-[95vw]">
          <DialogHeader>
            <DialogTitle className="flex items-center justify-between gap-2 pr-8">
              <span className="truncate">{expandedCard?.title}</span>
              <span className="flex shrink-0 items-center gap-2">
                {expandedCard?.parentSpec && (
                  <Button variant="ghost" size="sm" className="h-8" onClick={() => expandedCard && drillBack(expandedCard)}>
                    ← Coordinators
                  </Button>
                )}
                {expandedCard?.figure && (
                  <Button variant="outline" size="sm" className="h-8" onClick={() => expandedCard && downloadCard(expandedCard)}>
                    <Download className="mr-1 h-4 w-4" /> Excel
                  </Button>
                )}
              </span>
            </DialogTitle>
          </DialogHeader>
          {expandedCard?.figure && (
            <FigureChart
              figure={expandedCard.figure}
              height={Math.round(typeof window !== "undefined" ? window.innerHeight * 0.7 : 620)}
              colorByCategory
              onCategoryClick={expandedCard && canDrill(expandedCard) ? (name) => drillIntoSubs(expandedCard, name) : undefined}
            />
          )}
        </DialogContent>
      </Dialog>

      {/* Per-chart settings — edit chart type, title, grouping and indicators. */}
      <Dialog open={Boolean(settingsCardId)} onOpenChange={(open) => !open && setSettingsCardId(null)}>
        <DialogContent className="max-h-[90vh] max-w-lg overflow-y-auto">
          <DialogHeader>
            <DialogTitle>Chart settings</DialogTitle>
          </DialogHeader>
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-muted-foreground">Chart type</label>
                <Select value={settingChartType} onValueChange={(value) => setSettingChartType(value as ChartType)}>
                  <SelectTrigger aria-label="Card chart type">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {CHART_TYPES.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-muted-foreground">Group by</label>
                <Select value={settingGroupBy} onValueChange={setSettingGroupBy}>
                  <SelectTrigger aria-label="Card group by">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {settingGroupOptions.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-muted-foreground">Title</label>
              <input
                value={settingTitle}
                onChange={(event) => setSettingTitle(event.target.value)}
                aria-label="Card title"
                className="w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
              />
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-muted-foreground">
                Indicators ({settingIndicatorIds.length} selected)
              </label>
              <input
                value={settingSearch}
                onChange={(event) => setSettingSearch(event.target.value)}
                placeholder="Search indicators…"
                aria-label="Search chart indicators"
                className="w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
              />
              <ScrollArea className="h-44 rounded-md border border-border">
                <div className="p-1">
                  {settingPickable.map((option) => (
                    <label
                      key={option.id}
                      className="flex cursor-pointer items-center gap-2 rounded px-2 py-1 text-sm hover:bg-muted"
                    >
                      <input
                        type="checkbox"
                        checked={settingIndicatorIds.includes(option.id)}
                        onChange={() => toggleSettingIndicator(option.id)}
                      />
                      <span className="truncate">{option.label}</span>
                    </label>
                  ))}
                  {settingPickable.length === 0 && (
                    <p className="p-2 text-xs text-muted-foreground">No indicators match your search.</p>
                  )}
                </div>
              </ScrollArea>
              <p className="text-xs text-muted-foreground">
                Changing indicators or grouping re-runs the chart from live data; chart type and title apply instantly.
              </p>
            </div>

            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={() => setSettingsCardId(null)}>
                Cancel
              </Button>
              <Button onClick={applySettings} disabled={settingIndicatorIds.length === 0}>
                Apply
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={galleryOpen} onOpenChange={setGalleryOpen}>
        <DialogContent className="max-h-[90vh] max-w-2xl overflow-y-auto">
          <DialogHeader>
            <DialogTitle>Analysis figures</DialogTitle>
          </DialogHeader>
          <div className="space-y-3">
            <p className="text-xs text-muted-foreground">
              The programme analysis figures, rendered from live portal data — same
              scope-safe, approved-only engine as the funder report. Pick a project and
              period, choose the figures, and add them to your canvas.
            </p>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-muted-foreground">Project</label>
                <Select value={effectiveProjectId} onValueChange={setProjectId}>
                  <SelectTrigger aria-label="Analysis project">
                    <SelectValue placeholder="Select project" />
                  </SelectTrigger>
                  <SelectContent>
                    {projects.map((project) => (
                      <SelectItem key={project.id} value={String(project.id)}>
                        {project.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-muted-foreground">Period</label>
                <div className="flex items-center gap-2">{periodControls("Analysis")}</div>
              </div>
            </div>

            <div className="flex items-center justify-between">
              <label className="text-xs font-medium text-muted-foreground">
                Figures ({selectedPresetKeys.size} of {ANALYSIS_PRESETS.length} selected)
              </label>
              <div className="flex gap-2">
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-6 px-2 text-xs"
                  onClick={() => setSelectedPresetKeys(new Set(ANALYSIS_PRESETS.map((p) => p.key)))}
                >
                  Select all
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-6 px-2 text-xs"
                  onClick={() => setSelectedPresetKeys(new Set())}
                >
                  Clear
                </Button>
              </div>
            </div>

            <ScrollArea className="h-72 rounded-md border border-border">
              <div className="p-1">
                {ANALYSIS_PRESETS.map((preset) => (
                  <label
                    key={preset.key}
                    className="flex cursor-pointer items-start gap-2 rounded px-2 py-1.5 text-sm hover:bg-muted"
                  >
                    <input
                      type="checkbox"
                      className="mt-1"
                      checked={selectedPresetKeys.has(preset.key)}
                      onChange={() => togglePreset(preset.key)}
                    />
                    <span className="min-w-0">
                      <span className="block truncate font-medium">{preset.title}</span>
                      <span className="block truncate text-xs text-muted-foreground">
                        {preset.figure} · {CHART_TYPES.find((c) => c.value === preset.chartType)?.label ?? preset.chartType}
                      </span>
                    </span>
                  </label>
                ))}
              </div>
            </ScrollArea>

            <div className="flex items-center justify-between gap-2">
              <p className="text-xs text-muted-foreground">Loaded one at a time to keep the server responsive.</p>
              <div className="flex gap-2">
                <Button variant="ghost" onClick={() => setGalleryOpen(false)}>
                  Cancel
                </Button>
                <Button onClick={addSelectedPresets} disabled={!effectiveProjectId || selectedPresetKeys.size === 0}>
                  Add {selectedPresetKeys.size} figure{selectedPresetKeys.size === 1 ? "" : "s"}
                </Button>
              </div>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={builderOpen} onOpenChange={setBuilderOpen}>
        <DialogContent className="max-h-[90vh] max-w-lg overflow-y-auto">
          <DialogHeader>
            <DialogTitle>New visualization</DialogTitle>
          </DialogHeader>
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-muted-foreground">Project</label>
                <Select value={effectiveProjectId} onValueChange={setProjectId}>
                  <SelectTrigger aria-label="Project">
                    <SelectValue placeholder="Select project" />
                  </SelectTrigger>
                  <SelectContent>
                    {projects.map((project) => (
                      <SelectItem key={project.id} value={String(project.id)}>
                        {project.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-muted-foreground">Period</label>
                <div className="flex items-center gap-2">{periodControls("Builder")}</div>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-muted-foreground">Group by</label>
                <Select value={draftGroupBy} onValueChange={setDraftGroupBy}>
                  <SelectTrigger aria-label="Group by">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {groupOptions.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-muted-foreground">Then split by (optional)</label>
                <Select value={draftSecondary} onValueChange={setDraftSecondary}>
                  <SelectTrigger aria-label="Secondary group by">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {secondaryOptions.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-muted-foreground">Chart type</label>
                <Select value={draftType} onValueChange={(value) => setDraftType(value as ChartType)}>
                  <SelectTrigger aria-label="Chart type">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {CHART_TYPES.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-muted-foreground">Target</label>
                <Select value={draftTargetMode} onValueChange={setDraftTargetMode}>
                  <SelectTrigger aria-label="Target mode">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {TARGET_MODES.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-muted-foreground">
                Indicators ({draftIndicatorIds.length} selected)
              </label>
              <input
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="Search indicators…"
                aria-label="Search indicators"
                className="w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
              />
              <ScrollArea className="h-44 rounded-md border border-border">
                <div className="p-1">
                  {pickable.map((option) => (
                    <label
                      key={option.id}
                      className="flex cursor-pointer items-center gap-2 rounded px-2 py-1 text-sm hover:bg-muted"
                    >
                      <input
                        type="checkbox"
                        checked={draftIndicatorIds.includes(option.id)}
                        onChange={() => toggleDraftIndicator(option.id)}
                      />
                      <span className="truncate">{option.label}</span>
                    </label>
                  ))}
                  {pickable.length === 0 && (
                    <p className="p-2 text-xs text-muted-foreground">No indicators match your search.</p>
                  )}
                </div>
              </ScrollArea>
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-muted-foreground">Title (optional)</label>
              <input
                value={draftTitle}
                onChange={(event) => setDraftTitle(event.target.value)}
                placeholder="Auto from selection"
                aria-label="Visualization title"
                className="w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
              />
            </div>

            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={() => setBuilderOpen(false)}>
                Cancel
              </Button>
              <Button onClick={addCard} disabled={!canAddCard}>
                Add to canvas
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
