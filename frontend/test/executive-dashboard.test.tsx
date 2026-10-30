import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent, within } from "@testing-library/react";

// Mock the data hook so the page renders from a fixture (no API/DB/auth needed).
// The RAG status pills below still exercise the REAL performance-status engine.
vi.mock("@/lib/executive/use-executive-data", () => ({
  DEFAULT_EXECUTIVE_FILTERS: {
    projectId: "all", coordinatorId: "all", organizationId: "all",
    district: "all", indicatorId: "all", dateFrom: "", dateTo: "",
  },
  useExecutiveData: () => ({
    isLoading: false,
    hasError: false,
    // Only `organizations` and `servicePathways` are read from insights today.
    insights: {
      organizations: [
        { label: "MBGE", value: 920, target: 1000, percentage: 92 },
        { label: "BONELA", value: 640, target: 1000, percentage: 64 },
      ],
      servicePathways: [],
    },
    recentSubmissions: [
      { organization: "TEBELOPELE", indicator: "HIV tests", period: "Q1 2026/27", submittedOn: "2026-05-13", status: "approved" },
    ],
    reportedOrganizations: ["MBGE Core", "BOCHAIP"],
    notReportedOrganizations: ["BOFABONETHA"],
    // Status now classifies achieved-vs-EXPECTED-to-date (pace): 850/1000=85% -> On track,
    // 300/1000=30% -> Off track, via the REAL getPerformanceStatusFromValues engine.
    indicatorMetrics: [
      { indicatorId: "1", label: "HIV tests conducted", value: 850, target: 1000, expected: 1000, percentage: 85 },
      { indicatorId: "2", label: "Condoms distributed", value: 300, target: 1000, expected: 1000, percentage: 30 },
    ],
    periodFraction: 0.5,
    // Pace-aware KPI contract (the dashboard moved from raw on-track counts to pace).
    kpis: {
      overallPct: 74,
      overallPaceStatus: { status: "at-risk", label: "At risk", color: "#F59E0B" },
      targetedOverall: true,
      onPace: 2,
      behindPace: 1,
      indicatorsTargeted: 4,
      totalAchieved: 2950,
      totalTarget: 4000,
      dominantShare: 0,
      dominantLabel: "",
    },
    // Reporting = indicator-level completeness + org submission split.
    reportingAnalysis: {
      orgsExpected: 7,
      orgsSubmitted: 7,
      cellsExpected: 150,
      cellsReported: 120,
      completenessPct: 80,
      byCoordinator: [],
      byDistrict: [],
    },
    options: { projects: [], coordinators: [], organizations: [], districts: [], indicators: [] },
  }),
}));

import ExecutiveDashboardPage from "@/app/(dashboard)/executive/page";

describe("ExecutiveDashboardPage", () => {
  it("renders KPI cards from the scoped data", () => {
    render(<ExecutiveDashboardPage />);
    expect(screen.getByText("Executive Dashboard")).toBeTruthy();
    expect(screen.getByText("74%")).toBeTruthy();            // Overall Achievement
    expect(screen.getByText("2 / 4")).toBeTruthy();          // Indicators On Pace (onPace / indicatorsTargeted)
    expect(screen.getByText("7 / 7")).toBeTruthy();          // Organisations Submitted (orgsSubmitted / orgsExpected)
    expect(screen.getByText("2,950")).toBeTruthy();          // Total Achieved
  });

  it("renders the Target-vs-Achieved table with RAG status from the real engine", () => {
    render(<ExecutiveDashboardPage />);
    expect(screen.getAllByText("HIV tests conducted").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Condoms distributed").length).toBeGreaterThan(0);
    // 850/1000 -> On track (from real getPerformanceStatusFromValues); 300/1000 -> Off track
    expect(screen.getAllByText("On track").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Off track").length).toBeGreaterThan(0);
  });

  it("renders the Inc 2/3 panels (top orgs, attention, recent submissions)", () => {
    render(<ExecutiveDashboardPage />);
    expect(screen.getByText("Top Performing Organisations")).toBeTruthy();
    expect(screen.getByText("MBGE")).toBeTruthy();
    // "Indicators Requiring Attention" was renamed to "Indicators Behind Pace" (also a KPI
    // card label), so it appears more than once — assert presence rather than uniqueness.
    expect(screen.getAllByText("Indicators Behind Pace").length).toBeGreaterThan(0);
    expect(screen.getByText("Reporting Compliance")).toBeTruthy();
    expect(screen.getByText("Recent Data Submissions")).toBeTruthy();
    expect(screen.getByText("TEBELOPELE")).toBeTruthy();
  });

  it("renders the Indicator Pace Mix pie (canonical RAG portfolio breakdown)", () => {
    render(<ExecutiveDashboardPage />);
    expect(screen.getByText("Indicator Pace Mix")).toBeTruthy();
    // The center label ("on pace") only renders in the non-empty pie, so its presence
    // confirms the pace analysis ran over the 2 targeted indicators.
    expect(screen.getByText("on pace")).toBeTruthy();
  });

  it("clicking Organisations Submitted opens a dialog listing reported vs not-reported orgs", () => {
    render(<ExecutiveDashboardPage />);
    fireEvent.click(screen.getByRole("button", { name: /Organisations Submitted/ }));
    // Scope to the dialog: a non-reporting org (BOFABONETHA) also shows in the
    // background "Not Yet Submitted" panel, so query within the opened dialog.
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(/Reported \(2\)/)).toBeTruthy();
    expect(within(dialog).getByText(/Not reported \(1\)/)).toBeTruthy();
    expect(within(dialog).getByText("MBGE Core")).toBeTruthy();
    expect(within(dialog).getByText("BOFABONETHA")).toBeTruthy();
  });
});
