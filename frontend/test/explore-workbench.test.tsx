import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";

import { ExploreWorkbench, groupOptionsFor } from "@/components/explore/explore-workbench";
import type { GeneratedFigure } from "@/lib/api/services/funderReports";
import type { ExploreIndicator, ExploreProject } from "@/lib/explore/use-explore-data";

// Presentational component — fed fixtures + a fake `generate`, no network/auth.
// Charts render through the REAL FigureChart from a generated-figure payload.
const PROJECTS: ExploreProject[] = [{ id: 3, name: "NAHPA SC 2026/27" }];
const INDICATORS: ExploreIndicator[] = [
  {
    id: "451",
    name: "HIV tests",
    dimensions: [
      { key: "sex", label: "Sex" },
      { key: "age_range", label: "Age range" },
    ],
  },
  { id: "197", name: "STI screening", dimensions: [{ key: "message_type", label: "Message Type" }] },
];

function figureFixture(title: string): GeneratedFigure {
  return {
    figure_id: 0,
    figure_number: "",
    title,
    description: "",
    chart_type: "grouped_bar",
    grouping_dimension: "organization",
    secondary_grouping_dimension: "none",
    categories: ["MBGE", "BONEPWA"],
    series: [{ name: "Value", data: [920, 320] }],
    totals: { total: 1240 },
    completeness: { expected: 0, reporting: 0, missing: 0, missing_organization_ids: [] },
    warnings: [],
    narrative: "",
  };
}

function renderWorkbench(generate = vi.fn().mockResolvedValue(figureFixture("HIV tests"))) {
  const utils = render(
    <ExploreWorkbench
      projects={PROJECTS}
      indicators={INDICATORS}
      generate={generate}
      defaultFiscalYear={2026}
    />,
  );
  return { ...utils, generate };
}

describe("ExploreWorkbench", () => {
  it("shows the empty canvas until a visualization is added", () => {
    renderWorkbench();
    expect(screen.getByText("Explore")).toBeInTheDocument();
    expect(screen.getByText(/Your canvas is empty/i)).toBeInTheDocument();
  });

  it("toggles layout density", () => {
    renderWorkbench();
    const compact = screen.getByRole("button", { name: "Compact" });
    expect(compact).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(compact);
    expect(compact).toHaveAttribute("aria-pressed", "true");
  });

  it("requires an indicator before a chart can be added", () => {
    renderWorkbench();
    fireEvent.click(screen.getByRole("button", { name: /Add your first visualization/i }));
    expect(screen.getByText("New visualization")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add to canvas" })).toBeDisabled();
  });

  it("builds a chart via the ad-hoc engine and renders it on the canvas", async () => {
    const { generate } = renderWorkbench();
    fireEvent.click(screen.getByRole("button", { name: /Add your first visualization/i }));
    fireEvent.click(screen.getByText("HIV tests"));
    fireEvent.click(screen.getByRole("button", { name: "Add to canvas" }));

    // engine called with the assembled spec (project + indicators + defaults)
    expect(generate).toHaveBeenCalledTimes(1);
    expect(generate.mock.calls[0][0]).toMatchObject({
      project: 3,
      indicator_ids: ["451"],
      group_by: "indicator",
      chart_type: "grouped_bar",
      quarter: 1,
      fiscal_year: 2026,
    });

    // dialog closed and the generated figure renders (its title appears)
    expect(screen.queryByText("New visualization")).toBeNull();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Remove HIV tests/i })).toBeInTheDocument(),
    );
  });

  it("surfaces an error on the card when generation fails", async () => {
    const generate = vi.fn().mockRejectedValue(new Error("boom"));
    renderWorkbench(generate);
    fireEvent.click(screen.getByRole("button", { name: /Add your first visualization/i }));
    fireEvent.click(screen.getByText("STI screening"));
    fireEvent.click(screen.getByRole("button", { name: "Add to canvas" }));
    await waitFor(() => expect(screen.getByText("boom")).toBeInTheDocument());
  });

  async function addOneCard() {
    fireEvent.click(screen.getByRole("button", { name: /Add your first visualization/i }));
    fireEvent.click(screen.getByText("HIV tests"));
    fireEvent.click(screen.getByRole("button", { name: "Add to canvas" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Remove HIV tests/i })).toBeInTheDocument(),
    );
  }

  it("re-runs every card through the engine when filters are applied", async () => {
    const { generate } = renderWorkbench();
    await addOneCard();
    expect(generate).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: /Apply to all/i }));
    await waitFor(() => expect(generate).toHaveBeenCalledTimes(2));
    // the re-run carries the (unchanged) card identity — same indicators/grouping
    expect(generate.mock.calls[1][0]).toMatchObject({ indicator_ids: ["451"], group_by: "indicator" });
  });

  it("enables 'Download all' only once charts are on the canvas", async () => {
    renderWorkbench();
    const before = screen.getByRole("button", { name: /Download all/i });
    expect(before).toBeDisabled();
    await addOneCard();
    expect(screen.getByRole("button", { name: /Download all \(1\)/i })).toBeEnabled();
  });

  it("applies chart settings client-side without re-running the engine", async () => {
    const { generate } = renderWorkbench();
    await addOneCard();
    expect(generate).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: /Settings for HIV tests/i }));
    expect(screen.getByText("Chart settings")).toBeInTheDocument();
    const title = screen.getByLabelText("Card title");
    fireEvent.change(title, { target: { value: "Renamed chart" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));

    // title updated, and NO new engine call (chart type/title are presentational)
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Remove Renamed chart/i })).toBeInTheDocument(),
    );
    expect(generate).toHaveBeenCalledTimes(1);
  });

  it("gates chart building when the role may not run the engine", () => {
    render(
      <ExploreWorkbench
        projects={PROJECTS}
        indicators={INDICATORS}
        generate={vi.fn()}
        defaultFiscalYear={2026}
        canBuild={false}
      />,
    );
    expect(screen.getByText(/Chart building isn't available for your role/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Add visualization/i })).toBeDisabled();
    expect(screen.queryByRole("button", { name: /Add your first visualization/i })).toBeNull();
  });

  it("offers only disaggregations the selected indicators advertise", () => {
    // HIV tests advertises sex + age; STI screening advertises a message-type category.
    const opts = groupOptionsFor([INDICATORS[0]]).map((o) => o.value);
    expect(opts).toEqual(expect.arrayContaining(["organization", "coordinator", "indicator", "period", "sex", "age"]));
    expect(opts).not.toContain("key_population");

    const stiOpts = groupOptionsFor([INDICATORS[1]]).map((o) => o.value);
    expect(stiOpts).toContain("key_population"); // "Message Type" → its own category axis
    expect(stiOpts).not.toContain("sex");
  });
});
