/**
 * Analysis-report presets for the Explore workbench.
 *
 * Each entry recreates one figure from the programme analysis workbook
 * ("…Edited (including TWC) ANALYSIS.xlsx") as a LIVE query against the
 * funder-report ad-hoc engine — the SAME scope-safe, approved-only engine the
 * funder report and dashboards use. Nothing here is a hardcoded analysis number:
 * a preset only declares WHICH indicators to pull and HOW to slice/label them
 * (grouping dimension, optional split, chart type, target, short labels). The
 * engine computes every value from current portal data, so a preset always
 * reflects the live figure — it just matches the workbook's chart shape and
 * wording.
 *
 * Indicator ids below are NAHPA Social Contracting 2026/27 (project 3). Labels
 * are passed as presentation-only overrides so bars/series read exactly as the
 * sheet (e.g. "GBV messages") while the numbers stay live. Mappings a reviewer
 * should sanity-check are flagged in `note`.
 *
 * "By CSO" figures group by `coordinator`, not `organization`: the workbook's CSO
 * bars are the 6 NAHPA coordinators with their whole sub-recipient tree rolled up
 * (the engine's coordinator rollup), whereas grouping by organization would list
 * every individual sub-org.
 */
import type { AdHocFigureQuery, ChartType } from "@/lib/api/services/funderReports";

/** The project these presets were mapped against (NAHPA SC 2026/27). */
export const ANALYSIS_PROJECT_HINT = "2026/27";

export interface AnalysisPreset {
  /** Stable key used for selection + card ids. */
  key: string;
  /** Figure number as it appears in the workbook (for grouping/reference). */
  figure: string;
  /** Chart title, verbatim from the workbook. */
  title: string;
  chartType: ChartType;
  /** Primary x-axis dimension (Dimension enum value). */
  groupBy: string;
  /** Optional secondary split → one series per value. */
  secondaryGroupBy?: string;
  /** Target overlay (achieved-vs-target charts only). */
  targetMode?: "none" | "org_quarter" | "project";
  /** Indicator ids, IN THE ORDER they should appear (engine keeps this order). */
  indicatorIds: number[];
  /** Per-indicator short labels → exact workbook wording on bars/series. */
  indicatorLabels?: Record<number, string>;
  /** Rename the single "Value" series on a chart with no secondary split. */
  valueSeriesLabel?: string;
  /** Reviewer note: mapping rationale / anything approximate. */
  note?: string;
}

/**
 * The 30 workbook figures, in sheet order. Grouped loosely by section via the
 * `figure` label. Kept as data (not JSX) so it is trivial to re-map an indicator.
 */
export const ANALYSIS_PRESETS: AnalysisPreset[] = [
  {
    key: "cap-media-platforms",
    figure: "Table 2",
    title: "CSO Capacity Building and Communication (Media Platforms)",
    chartType: "grouped_bar",
    groupBy: "coordinator",
    indicatorIds: [363],
    valueSeriesLabel: "Achieved",
    note: "Media platforms used per quarter (ind 363), by CSO.",
  },
  {
    key: "hiv-prevention-messages-by-type",
    figure: "Figure 1",
    title: "People Reached with HIV Prevention and Control Messages by Message Type",
    chartType: "grouped_bar",
    groupBy: "coordinator",
    secondaryGroupBy: "indicator",
    indicatorIds: [324, 327, 481, 323, 325, 322, 697, 328],
    indicatorLabels: {
      324: "GBV messages",
      327: "ARV-based prevention messages",
      481: "HIV treatment messages",
      323: "PrEP messages",
      325: "Condom use messages",
      322: "PEP messages",
      697: "HIV TESTING Messages",
      328: "EMTCT messages",
    },
    note: "CSO on x, message type as series. 'HIV treatment messages'→ind 481 (treatment literacy) is the closest match; confirm.",
  },
  {
    key: "hiv-prevention-vs-target",
    figure: "Figure 2",
    title: "HIV Prevention Messages Against Targets by CSO",
    chartType: "achieved_vs_target",
    groupBy: "coordinator",
    targetMode: "org_quarter",
    indicatorIds: [558],
    valueSeriesLabel: "Achieved",
    note: "Total reached with HIV prevention & control messages (ind 558) vs per-CSO target.",
  },
  {
    key: "stigma-reduction-messages",
    figure: "Figure 3",
    title: "People Reached with Stigma Reduction Messages",
    chartType: "achieved_vs_target",
    groupBy: "coordinator",
    targetMode: "org_quarter",
    indicatorIds: [330],
    valueSeriesLabel: "Achieved",
  },
  {
    key: "ncd-messages-by-sex",
    figure: "Figure 4",
    title: "NCD Prevention and Control Messages by Sex",
    chartType: "grouped_bar",
    groupBy: "sex",
    indicatorIds: [372],
    valueSeriesLabel: "Achieved",
  },
  {
    key: "ncd-messages-by-type",
    figure: "Figure 5",
    title: "NCD Prevention Messages by Message Type",
    chartType: "grouped_bar",
    groupBy: "key_population",
    indicatorIds: [372],
    valueSeriesLabel: "Achieved",
    note: "Bars are the ncd_prevention_messages disaggregation of ind 372. Vertical bars (workbook drew horizontal) so every message type renders. Cancer-education categories were added to this disaggregation 2026-09-21 and appear once data is captured under them.",
  },
  {
    key: "ncd-cancer-education",
    figure: "Figure 5b",
    title: "NCD Cancer Education Messages",
    chartType: "grouped_bar",
    groupBy: "indicator",
    indicatorIds: [376, 375, 374],
    indicatorLabels: {
      376: "Cervical Cancer Education",
      375: "Prostate Cancer Education",
      374: "Breast Cancer Education",
    },
    valueSeriesLabel: "Achieved",
    note: "Cancer education reached, from the dedicated cervical/prostate/breast indicators (376/375/374) — the source of the workbook's cancer message-type values.",
  },
  {
    key: "ncd-messages-social-media",
    figure: "Figure 6",
    title: "NCD Prevention Messages Through Social Media",
    chartType: "grouped_bar",
    groupBy: "key_population",
    indicatorIds: [373],
    valueSeriesLabel: "Achieved",
    note: "Ind 373 (NCD messages via social media), split by message type.",
  },
  {
    key: "tested-vs-target",
    figure: "Figure 7.1",
    title: "Number Tested Against Set Targets by CSO",
    chartType: "achieved_vs_target",
    groupBy: "coordinator",
    targetMode: "org_quarter",
    indicatorIds: [451],
    valueSeriesLabel: "Achieved",
    note: "Workbook drew this as a line; rendered here as achieved-vs-target to keep the target overlay.",
  },
  {
    key: "tested-by-kvp",
    figure: "Figure 7.2",
    title: "Total Number Tested by Sex, KVPs and Positives",
    chartType: "grouped_bar",
    groupBy: "sex",
    secondaryGroupBy: "indicator",
    indicatorIds: [451, 452],
    indicatorLabels: { 451: "Tested", 452: "Tested Positive" },
    note: "Male/Female bars with tested vs tested-positive. (Engine is 2-dim, so sex is shown here rather than KVP.)",
  },
  {
    key: "hiv-positive-by-sex",
    figure: "Figure 7.3",
    title: "HIV Positive Cases Identified by Sex",
    chartType: "pie",
    groupBy: "sex",
    indicatorIds: [452],
  },
  {
    key: "prep-pep-eligible-referred",
    figure: "Figure 8",
    title: "People Eligible & Referred for PrEP and PEP",
    chartType: "grouped_bar",
    groupBy: "indicator",
    indicatorIds: [336, 337, 338, 446],
    indicatorLabels: {
      336: "Number of people eligible for PrEP",
      337: "Number of people referred for PrEP.",
      338: "Number of people eligible for PEP",
      446: "Number of people referred for PEP.",
    },
    valueSeriesLabel: "Achieved",
  },
  {
    key: "ayp-family-planning",
    figure: "Figure 9",
    title: "AYP Provided with Family Planning Services",
    chartType: "achieved_vs_target",
    groupBy: "coordinator",
    targetMode: "org_quarter",
    indicatorIds: [342],
    valueSeriesLabel: "Achieved",
    note: "Workbook drew a donut of achieved vs target; engine renders it as achieved-vs-target bars.",
  },
  {
    key: "condom-distribution-vs-target",
    figure: "Figure 10",
    title: "Condom Distribution by CSO Against Targets",
    chartType: "achieved_vs_target",
    groupBy: "coordinator",
    targetMode: "org_quarter",
    indicatorIds: [471],
    valueSeriesLabel: "Achieved",
    note: "Ind 471 'Number of condoms distributed'. (Alt canonical: 652.)",
  },
  {
    key: "repeat-condom-by-age-sex",
    figure: "Figure 11",
    title: "Repeat Condom Collection by Age and Sex",
    chartType: "grouped_bar",
    groupBy: "age",
    secondaryGroupBy: "sex",
    indicatorIds: [449],
    note: "Repeat condom collection (ind 449 — the one carrying data; 543/356 are empty), age band on x, sex as series.",
  },
  {
    key: "lubricant-distribution-vs-target",
    figure: "Figure 12",
    title: "Lubricant Distribution by CSO Against Targets",
    chartType: "achieved_vs_target",
    groupBy: "coordinator",
    targetMode: "org_quarter",
    indicatorIds: [472],
    valueSeriesLabel: "Achieved",
    note: "Ind 472 canonical lubricants (357 dup retired).",
  },
  {
    key: "hiv-referrals-art",
    figure: "Figure 13",
    title: "HIV Referrals and ART Initiation",
    chartType: "grouped_bar",
    groupBy: "indicator",
    secondaryGroupBy: "sex",
    indicatorIds: [451, 452, 453],
    indicatorLabels: {
      451: "Tested for HIV.",
      452: "Tested positive for HIV.",
      453: " linked to care.",
    },
  },
  {
    key: "sti-screened-referred",
    figure: "Figure 14",
    title: "People Screened for STIs and Referred for Further Services",
    chartType: "grouped_bar",
    groupBy: "indicator",
    secondaryGroupBy: "sex",
    indicatorIds: [351, 468, 470],
    indicatorLabels: {
      351: "Screened for syndromic STIs",
      468: "Referred for  further Treatment on STI services",
      470: "Referrals completed",
    },
  },
  {
    key: "tb-screened-referred",
    figure: "Figure 15",
    title: "PLHIV Screened for TB and Referred for Further Services",
    chartType: "grouped_bar",
    groupBy: "indicator",
    secondaryGroupBy: "sex",
    indicatorIds: [526, 525, 527, 501],
    indicatorLabels: {
      526: " PLHIV screened for TB",
      525: "PLHIV Tested Positive for TB & on Treatment",
      527: " PLHIV symptomatic for TB referred for testing",
      501: "TB testing referrals completed",
    },
  },
  {
    key: "tb-interrupters-reinitiated",
    figure: "Figure 16",
    title: "PLHIV Interrupting TB Treatment Reinitiated",
    chartType: "grouped_bar",
    groupBy: "indicator",
    secondaryGroupBy: "sex",
    indicatorIds: [528, 529, 530],
    indicatorLabels: {
      528: "PLHIV on TB Treatment",
      529: "PLHIV on TB Treatment Interrupting Treatment ",
      530: "PLHIV on TB Treatment Interrupting Reinitiated",
    },
  },
  {
    key: "gbv-screened",
    figure: "Figure 17",
    title: "People Screened for GBV",
    chartType: "grouped_bar",
    groupBy: "sex",
    indicatorIds: [343],
    valueSeriesLabel: "Screened for GBV",
  },
  {
    key: "gbv-screened-eligible",
    figure: "Figure 18",
    title: "Screened for GBV and Eligible for GBV Services by Sex",
    chartType: "grouped_bar",
    groupBy: "sex",
    secondaryGroupBy: "indicator",
    indicatorIds: [343, 539],
    indicatorLabels: { 343: "Screened for GBV", 539: "Eligible for GBV Services" },
  },
  {
    key: "ltfu-missing-treatment",
    figure: "Figure 19",
    title: "Missing Treatment and Linkages to Treatment",
    chartType: "grouped_bar",
    groupBy: "sex",
    secondaryGroupBy: "indicator",
    indicatorIds: [535, 504, 536],
    indicatorLabels: {
      535: " LTFU(90+ days) ",
      504: "LTFU (90+ days) followed",
      536: " LTFU (90+ days) Re-initiated on ART",
    },
    note: "LTFU(90+): given-for-tracing (535), followed (504), re-initiated on ART (536).",
  },
  {
    key: "mental-health-vs-target",
    figure: "Figure 20",
    title: "People Screened for Mental Health Against Set Targets",
    chartType: "achieved_vs_target",
    groupBy: "coordinator",
    targetMode: "org_quarter",
    indicatorIds: [385],
    valueSeriesLabel: "Achieved",
    note: "Workbook drew a horizontal Achieved/Target bar; rendered as achieved-vs-target.",
  },
  {
    key: "ncd-biological-risk",
    figure: "Figure 16.1",
    title: "People Screened for Biological NCD Risk Factors (Blood Glucose, BP, BMI, Waist)",
    chartType: "grouped_bar",
    groupBy: "key_population",
    secondaryGroupBy: "sex",
    indicatorIds: [486],
    note: "Biological NCD risk factor (ncd_screening disagg of ind 486) on x, Male/Female series — matches the workbook's factor×sex screened figure (BG F63/M54, BP F52/M47). Referred (ind 383, total 3) omitted: engine is 2-dim and the figure is about screening.",
  },
  {
    key: "ncd-behavioural-risk",
    figure: "Figure 22",
    title: "People Screened for NCD Behavioural Risk Factors (Tobacco, Alcohol)",
    chartType: "grouped_bar",
    groupBy: "indicator",
    indicatorIds: [425, 420, 410, 421, 411, 424, 382, 487],
    indicatorLabels: {
      425: "Alcohol — Screened",
      420: "Tobacco — Screened",
      410: "Alcohol — Eligible for Referrals",
      421: "Tobacco — Eligible for Referrals",
      411: "Alcohol — Referred for program",
      424: "Tobacco — Referred for program",
      382: "Alcohol — Initiated on program",
      487: "Tobacco — Initiated on program",
    },
    valueSeriesLabel: "People",
    note: "APPROX: workbook clusters stage×substance; engine can't do a 2-D indicator split, so shown as 8 labelled bars.",
  },
  {
    key: "mental-health-by-category",
    figure: "Figure 23",
    title: "People Screened and Receiving Counselling for Mental Health by Category",
    chartType: "grouped_bar",
    groupBy: "key_population",
    secondaryGroupBy: "indicator",
    indicatorIds: [385, 426, 386],
    indicatorLabels: {
      385: "Screened for mental Health",
      426: "Eligible for Counselling",
      386: "Receiving counselling",
    },
    note: "Mental-health category on x (mental_health_screening disagg).",
  },
  {
    key: "mental-health-mgmt-referred",
    figure: "Figure 24",
    title: "People Eligible and Referred for Mental Health Management/Treatment Services",
    chartType: "grouped_bar",
    groupBy: "key_population",
    secondaryGroupBy: "indicator",
    indicatorIds: [428, 389],
    indicatorLabels: {
      428: "Eligible for mental Health Management/Services",
      389: "Referred for Mental Health Management/Services",
    },
  },
  {
    key: "breast-cancer-screening",
    figure: "Figure 25",
    title: "People Screened for Breast Cancer",
    chartType: "grouped_bar",
    groupBy: "indicator",
    indicatorIds: [409, 380],
    indicatorLabels: {
      409: "Eligible for Breast Cancer Screening",
      380: "Screened for breast Cancer",
    },
    valueSeriesLabel: "People",
  },
  {
    key: "violated-sought-redress",
    figure: "Figure 26",
    title: "Violated and Sought Redress",
    chartType: "grouped_bar",
    groupBy: "coordinator",
    secondaryGroupBy: "indicator",
    indicatorIds: [358, 538],
    indicatorLabels: {
      358: "Sensitized",
      538: "violated & Sort Redress",
    },
    note: "Sensitized on human rights (358) vs reported violation & sought redress (538), by CSO.",
  },
  {
    key: "service-providers-trained",
    figure: "Figure 27",
    title: "Service providers receiving training",
    chartType: "grouped_bar",
    groupBy: "coordinator",
    secondaryGroupBy: "key_population",
    indicatorIds: [370],
    note: "Ind 370, CSO on x, provider type (Community mobilisers / M&E / Program officers / Stakeholders) as series.",
  },
];

/** Context needed to turn a preset into a concrete engine query. */
export interface PresetPeriod {
  project: number;
  periodType: "quarter" | "year";
  fiscalYear: number;
  quarter?: number;
}

/** Build the live ad-hoc engine query for a preset at the chosen period. */
export function presetToQuery(preset: AnalysisPreset, period: PresetPeriod): AdHocFigureQuery {
  const indicatorLabels = preset.indicatorLabels
    ? Object.fromEntries(Object.entries(preset.indicatorLabels).map(([id, label]) => [String(id), label]))
    : undefined;
  return {
    project: period.project,
    period_type: period.periodType,
    fiscal_year: period.fiscalYear,
    quarter: period.periodType === "quarter" ? period.quarter : undefined,
    indicator_ids: [...preset.indicatorIds],
    group_by: preset.groupBy,
    secondary_group_by: preset.secondaryGroupBy,
    chart_type: preset.chartType,
    target_mode: preset.targetMode ?? "none",
    title: preset.title,
    indicator_labels: indicatorLabels,
    value_series_label: preset.valueSeriesLabel,
  };
}
