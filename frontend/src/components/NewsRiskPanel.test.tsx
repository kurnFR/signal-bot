import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NewsRiskPanel } from "./NewsRiskPanel";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("NewsRiskPanel", () => {
  it("loads read-only history, expands evidence, filters, and paginates", async () => {
    const response = { evaluations: [{ id: 42, symbol: "BTCUSDT", market: "futures", timeframe: "1h",
      status: "watch_only", evaluated_at: "2026-12-03T12:00:00Z", candle_close_ms: null,
      evidence: { verification: "unverified", market_context: { return_1_candle_pct: -4, oi_change_1h_pct: null },
        fusion: {ruleset:"news_evidence_fusion_v1", market_state:"price_and_volume_shock", price_direction:"down", observations:["material_price_move"]},
        whale_evidence: {asset:"BTC", status:"partial_observations", observed_records:1, groups:{to_labelled_exchange:{count:1,reported_value_usd:2000000}}},
        etf_evidence: {asset:"BTC", status:"provider_reported", net_flow_usd:-1000, trading_day:"2026-12-03", newer_unknown_day:true},
        liquidation_evidence: {status:"partial_observations", observed_records:2, long_records:1, short_records:1,
          long_size_at_bankruptcy_price_usdt:100, short_size_at_bankruptcy_price_usdt:200},
        sources: [{ headline: "Quantum concern", source: "rss_news" }] }, model_output: null, reaction:{status:"aligned", confirmation:{status:"not_eligible",reasons:["model_threshold_not_met"]}} }], next_before_id: 42 };
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(new Response(JSON.stringify(response), {
      headers: { "content-type": "application/json" }
    })));
    vi.stubGlobal("fetch", fetchMock);
    render(<NewsRiskPanel />);
    expect(fetchMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", {name: "Load risk history"}));
    const row = await screen.findByText("BTCUSDT");
    fireEvent.click(row);
    expect(screen.getByText("Quantum concern — rss news")).toBeInTheDocument();
    expect(screen.getByText("Deterministic evidence assessment")).toBeInTheDocument();
    expect(screen.getByText("material price move")).toBeInTheDocument();
    expect(screen.getByText("Reaction research eligibility")).toBeInTheDocument();
    expect(screen.getByText("model threshold not met")).toBeInTheDocument();
    expect(screen.getByText("Bybit reported liquidation observations (1h)")).toBeInTheDocument();
    expect(screen.getByText("US spot ETF net flow (provider reported)")).toBeInTheDocument();
    expect(screen.getByText("Whale Alert transfer observations (1h)")).toBeInTheDocument();
    expect(screen.getByText(/Exchange net flow: Unknown/)).toBeInTheDocument();
    expect(screen.getByText(/to labelled exchange:/)).toBeInTheDocument();
    expect(screen.getByText("Newer trading day flow is unknown.")).toBeInTheDocument();
    expect(screen.getAllByText(/Coverage unknown/)).toHaveLength(2);
    expect(screen.getByText(/Global actual liquidations: Unknown/)).toBeInTheDocument();
    expect(screen.getAllByText("Unknown").length).toBeGreaterThan(0);
    fireEvent.change(screen.getByLabelText("Risk symbol"), {target: {value: "btcUSDT"}});
    fireEvent.change(screen.getByLabelText("Risk status"), {target: {value: "watch_only"}});
    fireEvent.click(screen.getByRole("button", {name: "Apply risk filters"}));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/news/risk-evaluations?limit=50&symbol=BTCUSDT&status=watch_only", expect.objectContaining({method: "GET"})));
    await screen.findByText("BTCUSDT");
    fireEvent.click(screen.getByRole("button", {name: "Older risk evaluations"}));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/news/risk-evaluations?limit=50&symbol=BTCUSDT&status=watch_only&before_id=42", expect.objectContaining({method: "GET"})));
    expect(fetchMock.mock.calls.every(([, init]) => init.method === "GET")).toBe(true);
  });

  it("reports unavailable history rather than showing synthetic data", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({detail: "offline"}), {
      status: 503, headers: { "content-type": "application/json" }
    })));
    render(<NewsRiskPanel />);
    fireEvent.click(screen.getByRole("button", {name: "Load risk history"}));
    expect(await screen.findByRole("alert")).toHaveTextContent("Risk history unavailable");
  });
});
