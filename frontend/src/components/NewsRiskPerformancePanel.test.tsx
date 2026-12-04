import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NewsRiskPerformancePanel } from "./NewsRiskPerformancePanel";
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("NewsRiskPerformancePanel", () => {
  it("loads read-only pair-filtered report and preserves unknown accuracy", async () => {
    const totals = { evaluations: 1, observed: 0, directional: 1, pending: 1, aligned: 0, opposed: 0,
      flat_directional: 0, insufficient_data: 0, scored_directional_sample: 0,
      material_alignment_pct: null, directional_alignment_pct: null, observation_coverage_pct: 0 };
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
      scope: "watch_evaluations_only", execution_authorized: false, totals,
      groups: [{...totals, symbol: "BTCUSDT", market: "spot", timeframe: "1h"}]
    }), {headers: {"content-type": "application/json"}}));
    vi.stubGlobal("fetch", fetchMock);
    render(<NewsRiskPerformancePanel />);
    expect(fetchMock).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("Performance symbol"), {target: {value: "btcusdt"}});
    fireEvent.change(screen.getByLabelText("Observation window"), {target: {value: "7"}});
    fireEvent.click(screen.getByRole("button", {name: "Load performance"}));
    expect(await screen.findByText("BTCUSDT")).toBeInTheDocument();
    expect(screen.getAllByText("Unknown").length).toBeGreaterThan(0);
    expect(fetchMock).toHaveBeenCalledWith("/api/news/risk-performance?days=7&symbol=BTCUSDT", expect.objectContaining({method:"GET"}));
  });
});
