import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { AuthGate } from "./AuthGate";
import { BacktestStudioPanel } from "./BacktestStudioPanel";

const strategies = { strategies: [{ id: "trend_ema_v1", baseName: "trend_ema_v1", isInverse: false, displayName: "Trend EMA Crossover", category: "Trend Following", validated: false, description: "Trend strategy", params: [], sharedParams: [] }, { id: "rsi_mean_reversion", baseName: "rsi_mean_reversion", isInverse: false, displayName: "RSI Mean Reversion", category: "Mean Reversion", validated: false, description: "RSI reversal strategy", params: [], sharedParams: [] }] };
const run = { id: 42, symbol: "BTCUSDT", market: "spot", timeframe: "1h", strategy: "trend_ema_v1", dataSegment: "holdout", totalTrades: 2, winRatePct: 50, expectancyR: 0.25, profitFactor: 1.5, maxDrawdownR: 1.2, createdAt: "2026-10-26T10:00:00Z" };
const history = { runs: [run] };
const promotionPolicy = { enabled: false, min_test_trades: 30, min_profit_factor: 1.2, min_expectancy_r: 0.05, max_drawdown_r: 8, min_rank_score: 0.1, require_holdout: true, send_telegram: true };
const details = { run: { ...run, params: { TREND_EMA_FAST: 20 } }, trades: [{ direction: "LONG", entryTime: "2026-10-26T09:00:00Z", entryTimeWib: "2026-10-26 16:00:00", entryPrice: 100, exitTime: "2026-10-26T10:00:00Z", exitTimeWib: "2026-10-26 17:00:00", exitPrice: 102, exitReason: "take_profit", stopLoss: 98, takeProfit: 102, netReturnPct: 1.8, rMultiple: 1, holdingBars: 1 }] };
function responseFor(url: string) {
  const parsed = new URL(url, "http://localhost");
  const payload = parsed.pathname === "/api/backtest/strategies" ? strategies : parsed.pathname === "/api/backtest/history" ? history : parsed.pathname === "/api/backtest/runs/42" ? details : parsed.pathname === "/api/backtest/promotion-policy" ? { policy: promotionPolicy } : parsed.pathname === "/api/backtest/promotion-audit" ? { events: [] } : {};
  return new Response(JSON.stringify(payload), { status: 200, headers: { "content-type": "application/json" } });
}
describe("BacktestStudioPanel", () => {
  beforeEach(() => {
    cleanup();
    window.localStorage.clear();
    vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
      expect(init?.method ?? "GET").toBe("GET");
      return Promise.resolve(responseFor(url));
    }));
  });
  afterEach(() => vi.unstubAllGlobals());
  it("shows saved run metrics, strategy metadata, and closed trades using GET only", async () => {
    render(<BacktestStudioPanel />);
    expect((await screen.findAllByText("BTCUSDT")).length).toBeGreaterThan(0);
    expect(await screen.findByText("take_profit")).toBeInTheDocument();
    expect(screen.getAllByText("Trend EMA Crossover").length).toBeGreaterThan(0);
    expect(screen.getByText("Stored run parameters")).toBeInTheDocument();
    expect(vi.mocked(fetch).mock.calls.every((call) => call[1]?.method === "GET")).toBe(true);
  });
  it("preselects a catalog strategy without executing a backtest", async () => {
    window.localStorage.setItem("token", "trader-session");
    const profile = { id: 4, username: "trader01", email: null, role: "trader", must_change_password: false };
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      expect(init?.method).toBe("GET");
      const path = String(input);
      if (path === "/api/auth/me") return Promise.resolve(new Response(JSON.stringify(profile), { status: 200, headers: { "content-type": "application/json" } }));
      return Promise.resolve(responseFor(path));
    });
    vi.stubGlobal("fetch", fetchMock);
    const onInitialStrategyApplied = vi.fn();
    render(<AuthGate><BacktestStudioPanel initialStrategyId="rsi_mean_reversion" onInitialStrategyApplied={onInitialStrategyApplied} /></AuthGate>);
    const strategySelect = await screen.findByRole("combobox", { name: "Backtest strategy" });
    await waitFor(() => expect(strategySelect).toHaveValue("rsi_mean_reversion"));
    expect(onInitialStrategyApplied).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls.every((call) => call[1]?.method == null || call[1]?.method === "GET")).toBe(true);
  });

  it("filters saved runs without changing server state", async () => {
    render(<BacktestStudioPanel />);
    await screen.findByText("take_profit");
    fireEvent.change(screen.getByLabelText("Filter history"), { target: { value: "ETHUSDT" } });
    expect(screen.getByText("No saved runs match this filter.")).toBeInTheDocument();
  });

  it("requires confirmation before an admin/trader can run a saved backtest", async () => {
    window.localStorage.setItem("token", "trader-session");
    const profile = { id: 4, username: "trader01", email: null, role: "trader", must_change_password: false };
    const newRun = { ...run, id: 43, symbol: "ETHUSDT", timeframe: "1h" };
    const execution = {
      runId: 43, symbol: "ETHUSDT", market: "spot", timeframe: "1h", strategy: "trend_ema_v1",
      dataSegment: "holdout", totalCandles: 100,
      metrics: { total_trades: 10, win_rate_pct: 60, expectancy_r: 0.2, profit_factor: 1.4, max_drawdown_r: 1.5 },
      trades: Array.from({ length: 10 }, () => ({})),
    };
    let runCreated = false;
    const calls: Array<{ path: string; method: string; body?: unknown }> = [];
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      const json = (payload: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(payload), { status, headers: { "content-type": "application/json" } }));
      if (path === "/api/auth/me") return json(profile);
      if (path === "/api/backtest/promotion-policy") return json({ policy: promotionPolicy });
      if (path === "/api/backtest/promotion-audit?limit=5") return json({ events: [] });
      if (path === "/api/backtest/strategies") return json(strategies);
      if (path === "/api/backtest/history?limit=100") return json({ runs: runCreated ? [newRun, run] : [run] });
      if (path === "/api/backtest/runs/42") return json(details);
      if (path === "/api/backtest/runs/43") return json({ run: { ...newRun, params: {} }, trades: [] });
      if (path === "/api/backtest/run" && method === "POST") { runCreated = true; return json(execution); }
      throw new Error("Unexpected endpoint: " + method + " " + path);
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<AuthGate><BacktestStudioPanel /></AuthGate>);

    expect(await screen.findByRole("heading", { name: "Run a backtest" })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("combobox", { name: "Backtest strategy" })).toHaveValue("trend_ema_v1"));
    await waitFor(() => expect(screen.getByRole("button", { name: "Review backtest run" })).toBeEnabled());
    fireEvent.change(screen.getByRole("textbox", { name: "Backtest symbol" }), { target: { value: "ethusdt" } });
    fireEvent.change(screen.getByRole("combobox", { name: "Backtest timeframe" }), { target: { value: "1h" } });
    fireEvent.change(screen.getByRole("spinbutton", { name: "Initial capital" }), { target: { value: "7500" } });
    fireEvent.change(screen.getByRole("spinbutton", { name: "Risk per trade" }), { target: { value: "1.5" } });
    fireEvent.click(screen.getByRole("button", { name: "Review backtest run" }));

    expect(await screen.findByRole("heading", { name: "Confirm backtest run" })).toBeInTheDocument();
    expect(calls.filter((call) => call.method === "POST")).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Run backtest" }));
    expect(await screen.findByText("Backtest completed and saved as run #43.")).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Latest execution result" })).toBeInTheDocument();
    await waitFor(() => expect(calls.find((call) => call.path === "/api/backtest/run" && call.method === "POST")?.body).toEqual({
      symbol: "ETHUSDT", market: "spot", timeframe: "1h", strategy: "trend_ema_v1",
      data_segment: "holdout", initial_capital: 7500, risk_per_trade_pct: 1.5, save_to_db: true, params: {},
      exit_mode: "dynamic",
    }));
  });

  it("sends the selected exit mode and shows Pure vs Dynamic results for Both", async () => {
    window.localStorage.setItem("token", "trader-session");
    const profile = { id: 4, username: "trader01", email: null, role: "trader", must_change_password: false };
    const execution = {
      runId: 43, symbol: "BTCUSDT", market: "spot", timeframe: "1h", strategy: "trend_ema_v1",
      dataSegment: "holdout", totalCandles: 100, exitMode: "both",
      metrics: { total_trades: 10, win_rate_pct: 60, expectancy_r: 0.2, profit_factor: 1.4, max_drawdown_r: 1.5,
        pure_trades: 6, pure_win_rate_pct: 50, pure_expectancy_r: 0.1, pure_net_pnl: 12,
        exit_reason_breakdown: [{ exit_reason: "TP", trades: 3, wins: 3, losses: 0, net_pnl: 30, sum_r: 6 }] },
      trades: Array.from({ length: 10 }, () => ({})),
      results: {
        dynamic: { metrics: { total_trades: 10, win_rate_pct: 60, expectancy_r: 0.2, profit_factor: 1.4, max_drawdown_r: 1.5 }, equity: {}, trades: [] },
        pure: { metrics: { total_trades: 6, win_rate_pct: 50, expectancy_r: 0.1, profit_factor: 1.2, max_drawdown_r: 1.0 }, equity: {}, trades: [] },
      },
    };
    const calls: Array<{ path: string; method: string; body?: unknown }> = [];
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      const json = (payload: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(payload), { status, headers: { "content-type": "application/json" } }));
      if (path === "/api/auth/me") return json(profile);
      if (path === "/api/backtest/promotion-policy") return json({ policy: promotionPolicy });
      if (path === "/api/backtest/promotion-audit?limit=5") return json({ events: [] });
      if (path === "/api/backtest/strategies") return json(strategies);
      if (path === "/api/backtest/history?limit=100") return json(history);
      if (path === "/api/backtest/runs/42") return json(details);
      if (path === "/api/backtest/run" && method === "POST") return json(execution);
      throw new Error("Unexpected endpoint: " + method + " " + path);
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<AuthGate><BacktestStudioPanel /></AuthGate>);

    await waitFor(() => expect(screen.getByRole("button", { name: "Review backtest run" })).toBeEnabled());
    // Dynamic is the default exit mode.
    expect(screen.getByRole("button", { name: "Dynamic" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Both" }));
    expect(screen.getByRole("button", { name: "Both" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Review backtest run" }));
    expect(await screen.findByRole("heading", { name: "Confirm backtest run" })).toBeInTheDocument();
    expect(screen.getByText(/Both \(Pure \+ Dynamic\)/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Run backtest" }));
    await waitFor(() => expect(calls.find((call) => call.path === "/api/backtest/run" && call.method === "POST")?.body).toEqual(expect.objectContaining({ exit_mode: "both" })));
    expect(await screen.findByRole("heading", { name: "Latest execution result" })).toBeInTheDocument();
    expect(screen.getByText("Pure TP/SL (TP/SL exits only)")).toBeInTheDocument();
    expect(screen.getByText("Pure vs Dynamic comparison")).toBeInTheDocument();
    expect(screen.getByText("Exits — TP: 3")).toBeInTheDocument();
  });

  it("does not claim a backtest was saved when the API returns a null run ID", async () => {
    window.localStorage.setItem("token", "trader-session");
    const profile = { id: 4, username: "trader01", email: null, role: "trader", must_change_password: false };
    const execution = {
      runId: null, symbol: "BTCUSDT", market: "spot", timeframe: "1d", strategy: "trend_ema_v1",
      dataSegment: "holdout", totalCandles: 80,
      metrics: { total_trades: 3, win_rate_pct: 33.3, expectancy_r: -0.1, profit_factor: 0.8, max_drawdown_r: 2.1 },
      trades: [{}, {}, {}],
    };
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      const json = (payload: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(payload), { status, headers: { "content-type": "application/json" } }));
      if (path === "/api/auth/me") return json(profile);
      if (path === "/api/backtest/promotion-policy") return json({ policy: promotionPolicy });
      if (path === "/api/backtest/promotion-audit?limit=5") return json({ events: [] });
      if (path === "/api/backtest/strategies") return json(strategies);
      if (path === "/api/backtest/history?limit=100") return json(history);
      if (path === "/api/backtest/runs/42") return json(details);
      if (path === "/api/backtest/run" && method === "POST") return json(execution);
      throw new Error("Unexpected endpoint: " + method + " " + path);
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<AuthGate><BacktestStudioPanel /></AuthGate>);

    expect(await screen.findByRole("heading", { name: "Strategy parameters" })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("combobox", { name: "Backtest strategy" })).toHaveValue("trend_ema_v1"));
    await waitFor(() => expect(screen.getByRole("button", { name: "Review backtest run" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Review backtest run" }));
    fireEvent.click(await screen.findByRole("button", { name: "Run backtest" }));
    expect(await screen.findByText(/persistence was not confirmed/i)).toBeInTheDocument();
    expect(screen.getByText("NOT CONFIRMED SAVED")).toBeInTheDocument();
  });

  it("keeps backtest execution unavailable to viewers", async () => {
    window.localStorage.setItem("token", "viewer-session");
    const profile = { id: 9, username: "viewer01", email: null, role: "viewer", must_change_password: false };
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const path = String(input);
      const payload = path === "/api/auth/me" ? profile : path === "/api/backtest/strategies" ? strategies : path === "/api/backtest/history?limit=100" ? history : path === "/api/backtest/runs/42" ? details : path === "/api/backtest/promotion-policy" ? { policy: promotionPolicy } : path === "/api/backtest/promotion-audit?limit=5" ? { events: [] } : null;
      if (!payload) throw new Error("Unexpected endpoint: " + path);
      return Promise.resolve(new Response(JSON.stringify(payload), { status: 200, headers: { "content-type": "application/json" } }));
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<AuthGate><BacktestStudioPanel /></AuthGate>);

    expect(await screen.findByText(/restricted to admin and trader roles/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Review backtest run" })).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
  });

  it("requires confirmation before an admin/trader can run a saved backtest", async () => {
    window.localStorage.setItem("token", "trader-session");
    const profile = { id: 4, username: "trader01", email: null, role: "trader", must_change_password: false };
    const newRun = { ...run, id: 43, symbol: "ETHUSDT", timeframe: "1h" };
    const execution = {
      runId: 43, symbol: "ETHUSDT", market: "spot", timeframe: "1h", strategy: "trend_ema_v1",
      dataSegment: "holdout", totalCandles: 100,
      metrics: { total_trades: 10, win_rate_pct: 60, expectancy_r: 0.2, profit_factor: 1.4, max_drawdown_r: 1.5 },
      trades: Array.from({ length: 10 }, () => ({})),
    };
    let runCreated = false;
    const calls: Array<{ path: string; method: string; body?: unknown }> = [];
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      const json = (payload: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(payload), { status, headers: { "content-type": "application/json" } }));
      if (path === "/api/auth/me") return json(profile);
      if (path === "/api/backtest/promotion-policy") return json({ policy: promotionPolicy });
      if (path === "/api/backtest/promotion-audit?limit=5") return json({ events: [] });
      if (path === "/api/backtest/strategies") return json(strategies);
      if (path === "/api/backtest/history?limit=100") return json({ runs: runCreated ? [newRun, run] : [run] });
      if (path === "/api/backtest/runs/42") return json(details);
      if (path === "/api/backtest/runs/43") return json({ run: { ...newRun, params: {} }, trades: [] });
      if (path === "/api/backtest/run" && method === "POST") { runCreated = true; return json(execution); }
      throw new Error("Unexpected endpoint: " + method + " " + path);
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<AuthGate><BacktestStudioPanel /></AuthGate>);

    expect(await screen.findByRole("heading", { name: "Run a backtest" })).toBeInTheDocument();
    fireEvent.change(screen.getByRole("textbox", { name: "Backtest symbol" }), { target: { value: "ethusdt" } });
    fireEvent.change(screen.getByRole("combobox", { name: "Backtest timeframe" }), { target: { value: "1h" } });
    fireEvent.change(screen.getByRole("spinbutton", { name: "Initial capital" }), { target: { value: "7500" } });
    fireEvent.change(screen.getByRole("spinbutton", { name: "Risk per trade" }), { target: { value: "1.5" } });
    fireEvent.click(screen.getByRole("button", { name: "Review backtest run" }));

    expect(await screen.findByRole("heading", { name: "Confirm backtest run" })).toBeInTheDocument();
    expect(calls.filter((call) => call.method === "POST")).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Run backtest" }));
    expect(await screen.findByText("Backtest completed and saved as run #43.")).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Latest execution result" })).toBeInTheDocument();
    await waitFor(() => expect(calls.find((call) => call.path === "/api/backtest/run" && call.method === "POST")?.body).toEqual({
      symbol: "ETHUSDT", market: "spot", timeframe: "1h", strategy: "trend_ema_v1",
      data_segment: "holdout", initial_capital: 7500, risk_per_trade_pct: 1.5, save_to_db: true, params: {},
      exit_mode: "dynamic",
    }));
  });

  it("keeps backtest execution unavailable to viewers", async () => {
    window.localStorage.setItem("token", "viewer-session");
    const profile = { id: 9, username: "viewer01", email: null, role: "viewer", must_change_password: false };
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const path = String(input);
      const payload = path === "/api/auth/me" ? profile : path === "/api/backtest/strategies" ? strategies : path === "/api/backtest/history?limit=100" ? history : path === "/api/backtest/runs/42" ? details : path === "/api/backtest/promotion-policy" ? { policy: promotionPolicy } : path === "/api/backtest/promotion-audit?limit=5" ? { events: [] } : null;
      if (!payload) throw new Error("Unexpected endpoint: " + path);
      return Promise.resolve(new Response(JSON.stringify(payload), { status: 200, headers: { "content-type": "application/json" } }));
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<AuthGate><BacktestStudioPanel /></AuthGate>);

    expect(await screen.findByText(/restricted to admin and trader roles/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Review backtest run" })).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
  });

  it("recovers from a temporary history API failure after Retry using GET-only requests", async () => {
    let recovered = false;
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      expect(init?.method ?? "GET").toBe("GET");
      if (!recovered && String(input).includes("/api/backtest/history")) {
        return Promise.resolve(new Response(JSON.stringify({ detail: "temporary failure" }), {
          status: 503, headers: { "content-type": "application/json" },
        }));
      }
      return Promise.resolve(responseFor(String(input)));
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<BacktestStudioPanel />);

    expect(await screen.findByRole("alert")).toHaveTextContent(/check API\/database health, then retry/i);
    expect(screen.getByRole("button", { name: /Retry/i })).toBeInTheDocument();

    recovered = true;
    fireEvent.click(screen.getByRole("button", { name: /Retry/i }));

    expect(await screen.findByText("take_profit")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.length).toBeGreaterThanOrEqual(5);
    expect(fetchMock.mock.calls.every(([, init]) => !init?.method || init.method === "GET")).toBe(true);
  });

  it("sorts saved backtest runs ascending and descending when table headers are clicked", async () => {
    const runA = { ...run, id: 10, symbol: "AAAUSDT", totalTrades: 5, winRatePct: 40 };
    const runB = { ...run, id: 20, symbol: "ZZZUSDT", totalTrades: 50, winRatePct: 80 };
    const customHistory = { runs: [runA, runB] };
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const path = String(input);
      if (path === "/api/backtest/history?limit=100") return Promise.resolve(new Response(JSON.stringify(customHistory), { status: 200, headers: { "content-type": "application/json" } }));
      return Promise.resolve(responseFor(path));
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<BacktestStudioPanel />);

    expect(await screen.findByText("#10")).toBeInTheDocument();
    expect(await screen.findByText("#20")).toBeInTheDocument();

    const winRateHeader = screen.getByRole("button", { name: "Sort by Win rate" });
    fireEvent.click(winRateHeader);
    let runButtons = screen.getAllByRole("button", { name: /#\d+/ });
    expect(runButtons[0]).toHaveTextContent("#20");
    expect(runButtons[1]).toHaveTextContent("#10");

    fireEvent.click(winRateHeader);
    runButtons = screen.getAllByRole("button", { name: /#\d+/ });
    expect(runButtons[0]).toHaveTextContent("#10");
    expect(runButtons[1]).toHaveTextContent("#20");

    const symbolHeader = screen.getByRole("button", { name: "Sort by Symbol / strategy" });
    fireEvent.click(symbolHeader);
    runButtons = screen.getAllByRole("button", { name: /#\d+/ });
    expect(runButtons[0]).toHaveTextContent("#10");
    expect(runButtons[1]).toHaveTextContent("#20");
  });

  it("deploys backtested strategy to live paper trading via modal with exact timeframe", async () => {
    window.localStorage.setItem("token", "trader-session");
    const profile = { id: 4, username: "trader01", email: null, role: "trader", must_change_password: false };
    let deployPayload: unknown = null;
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      if (path === "/api/auth/me") {
        return Promise.resolve(new Response(JSON.stringify(profile), { status: 200, headers: { "content-type": "application/json" } }));
      }
      if (path === "/api/paper/deploy" && method === "POST") {
        deployPayload = JSON.parse(String(init?.body));
        return Promise.resolve(new Response(JSON.stringify({ status: "success", message: "Deployed successfully" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }));
      }
      return Promise.resolve(responseFor(path));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<AuthGate><BacktestStudioPanel /></AuthGate>);
    expect(await screen.findByText("#42 · BTCUSDT")).toBeInTheDocument();

    const deployBtn = screen.getByRole("button", { name: "Deploy to Paper Trading" });
    fireEvent.click(deployBtn);

    const dialog = screen.getByRole("dialog", { name: "Deploy Tested Strategy to Paper Trading" });
    expect(dialog).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Paper Timeframe")).toHaveValue("1h");

    const submitBtn = within(dialog).getByRole("button", { name: "Deploy to Paper Trading" });
    fireEvent.click(submitBtn);

    await waitFor(() => expect(deployPayload).not.toBeNull());
    expect(deployPayload).toMatchObject({
      symbol: "BTCUSDT",
      market: "spot",
      timeframe: "1h",
      strategy_name: "trend_ema_v1",
      allocated_capital: 5000,
      risk_per_trade_pct: 1.0,
      send_telegram: false,
    });
  });

  it("requires explicit timeframe choice when deploying an unsupported backtest timeframe (e.g. 5m)", async () => {
    window.localStorage.setItem("token", "trader-session");
    const profile = { id: 4, username: "trader01", email: null, role: "trader", must_change_password: false };
    const run5m = { ...run, id: 99, timeframe: "5m", symbol: "SOLUSDT", strategy: "trend_ema_v1", params: {} };
    const details5m = { run: run5m, trades: [] };
    let deployPayload: unknown = null;
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      if (path === "/api/auth/me") {
        return Promise.resolve(new Response(JSON.stringify(profile), { status: 200, headers: { "content-type": "application/json" } }));
      }
      if (path === "/api/backtest/history?limit=100") {
        return Promise.resolve(new Response(JSON.stringify({ runs: [run5m] }), { status: 200, headers: { "content-type": "application/json" } }));
      }
      if (path === "/api/backtest/runs/99") {
        return Promise.resolve(new Response(JSON.stringify(details5m), { status: 200, headers: { "content-type": "application/json" } }));
      }
      if (path === "/api/paper/deploy" && method === "POST") {
        deployPayload = JSON.parse(String(init?.body));
        return Promise.resolve(new Response(JSON.stringify({ status: "success", message: "Deployed successfully" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }));
      }
      return Promise.resolve(responseFor(path));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<AuthGate><BacktestStudioPanel /></AuthGate>);
    expect(await screen.findByText("#99 · SOLUSDT")).toBeInTheDocument();

    const deployBtn = screen.getByRole("button", { name: "Deploy to Paper Trading" });
    fireEvent.click(deployBtn);

    const dialog = screen.getByRole("dialog", { name: "Deploy Tested Strategy to Paper Trading" });
    expect(dialog).toBeInTheDocument();

    // Verify warning banner is displayed
    expect(within(dialog).getByText("Timeframe selection required")).toBeInTheDocument();
    expect(within(dialog).getByText(/Backtest was run on/)).toHaveTextContent("5m");

    // Timeframe selector is initially blank/unselected
    const tfSelect = within(dialog).getByLabelText("Paper Timeframe");
    expect(tfSelect).toHaveValue("");

    // Submitting without selecting timeframe fails with explicit validation error
    const submitBtn = within(dialog).getByRole("button", { name: "Deploy to Paper Trading" });
    const form = submitBtn.closest("form")!;
    fireEvent.submit(form);

    expect(await within(dialog).findByText("Please select a supported paper trading timeframe (15m, 1h, 4h, or 1d).")).toBeInTheDocument();
    expect(deployPayload).toBeNull();

    // Explicitly select 15m
    fireEvent.change(tfSelect, { target: { value: "15m" } });
    expect(tfSelect).toHaveValue("15m");

    // Now submit succeeds with selected timeframe
    fireEvent.click(submitBtn);

    await waitFor(() => expect(deployPayload).not.toBeNull());
    expect(deployPayload).toMatchObject({
      symbol: "SOLUSDT",
      market: "spot",
      timeframe: "15m",
      strategy_name: "trend_ema_v1",
      allocated_capital: 5000,
      risk_per_trade_pct: 1.0,
      send_telegram: false,
    });
  });

  it("deploys with exact symbol, market, timeframe, and strategy for futures 4h run", async () => {
    window.localStorage.setItem("token", "trader-session");
    const profile = { id: 4, username: "trader01", email: null, role: "trader", must_change_password: false };
    const run4h = { ...run, id: 88, market: "futures", timeframe: "4h", symbol: "ETHUSDT", strategy: "rsi_mean_reversion", params: {} };
    const details4h = { run: run4h, trades: [] };
    let deployPayload: unknown = null;
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      if (path === "/api/auth/me") return Promise.resolve(new Response(JSON.stringify(profile), { status: 200, headers: { "content-type": "application/json" } }));
      if (path === "/api/backtest/history?limit=100") return Promise.resolve(new Response(JSON.stringify({ runs: [run4h] }), { status: 200, headers: { "content-type": "application/json" } }));
      if (path === "/api/backtest/runs/88") return Promise.resolve(new Response(JSON.stringify(details4h), { status: 200, headers: { "content-type": "application/json" } }));
      if (path === "/api/paper/deploy" && method === "POST") {
        deployPayload = JSON.parse(String(init?.body));
        return Promise.resolve(new Response(JSON.stringify({ status: "success", message: "Deployed successfully" }), { status: 200, headers: { "content-type": "application/json" } }));
      }
      return Promise.resolve(responseFor(path));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<AuthGate><BacktestStudioPanel /></AuthGate>);
    expect(await screen.findByText("#88 · ETHUSDT")).toBeInTheDocument();

    const deployBtn = screen.getByRole("button", { name: "Deploy to Paper Trading" });
    fireEvent.click(deployBtn);

    const dialog = screen.getByRole("dialog", { name: "Deploy Tested Strategy to Paper Trading" });
    expect(dialog).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Paper Timeframe")).toHaveValue("4h");

    const submitBtn = within(dialog).getByRole("button", { name: "Deploy to Paper Trading" });
    fireEvent.click(submitBtn);

    await waitFor(() => expect(deployPayload).not.toBeNull());
    expect(deployPayload).toMatchObject({
      symbol: "ETHUSDT",
      market: "futures",
      timeframe: "4h",
      strategy_name: "rsi_mean_reversion",
      allocated_capital: 5000,
      risk_per_trade_pct: 1.0,
      send_telegram: false,
    });
  });
});

describe("BacktestStudioPanel generator runs", () => {
  beforeEach(() => {
    cleanup();
    window.localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it("offers an eligible generator model and sends it with the run", async () => {
    window.localStorage.setItem("token", "trader-session");
    const profile = { id: 4, username: "trader01", email: null, role: "trader", must_change_password: false };
    const genStrategies = { strategies: [...strategies.strategies, { id: "ml_signal_generator_v1", baseName: "ml_signal_generator_v1", isInverse: false, displayName: "ML Signal Generator", category: "ML", validated: false, description: "Standalone generator", params: [], sharedParams: [] }] };
    const generatorModels = { models: [{ model_id: "gen-btc-1d", experiment_id: "exp-1", model_type: "random_forest", symbol: "BTCUSDT", market: "spot", timeframe: "1d", eligible_for_paper: true, eligibility: { eligible: true, reasons: [] } }] };
    const execution = {
      runId: 44, symbol: "BTCUSDT", market: "spot", timeframe: "1d", strategy: "ml_signal_generator_v1",
      dataSegment: "holdout", totalCandles: 120,
      metrics: { total_trades: 5, win_rate_pct: 60, expectancy_r: 0.3, profit_factor: 1.6, max_drawdown_r: 1.1 },
      trades: Array.from({ length: 5 }, () => ({})),
    };
    const calls: Array<{ path: string; method: string; body?: unknown }> = [];
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      const json = (payload: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(payload), { status, headers: { "content-type": "application/json" } }));
      if (path === "/api/auth/me") return json(profile);
      if (path === "/api/backtest/promotion-policy") return json({ policy: promotionPolicy });
      if (path === "/api/backtest/promotion-audit?limit=5") return json({ events: [] });
      if (path === "/api/backtest/strategies") return json(genStrategies);
      if (path === "/api/backtest/history?limit=100") return json(history);
      if (path === "/api/backtest/runs/42") return json(details);
      if (path === "/api/ml/generator-models") return json(generatorModels);
      if (path === "/api/backtest/run" && method === "POST") return json(execution);
      throw new Error("Unexpected endpoint: " + method + " " + path);
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<AuthGate><BacktestStudioPanel /></AuthGate>);

    expect(await screen.findByRole("heading", { name: "Run a backtest" })).toBeInTheDocument();
    const strategySelect = screen.getByRole("combobox", { name: "Backtest strategy" });
    await waitFor(() => expect(strategySelect).toHaveValue("trend_ema_v1"));
    fireEvent.change(strategySelect, { target: { value: "ml_signal_generator_v1" } });

    const modelSelect = await screen.findByRole("combobox", { name: "ML generator model" });
    await waitFor(() => expect(modelSelect).toHaveValue("gen-btc-1d"));
    fireEvent.click(screen.getByRole("button", { name: "Review backtest run" }));

    expect(await screen.findByRole("heading", { name: "Confirm backtest run" })).toBeInTheDocument();
    expect(screen.getByText("gen-btc-1d")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Run backtest" }));
    await waitFor(() => expect(calls.find((call) => call.path === "/api/backtest/run" && call.method === "POST")?.body).toEqual({
      symbol: "BTCUSDT", market: "spot", timeframe: "1d", strategy: "ml_signal_generator_v1",
      data_segment: "holdout", initial_capital: 5000, risk_per_trade_pct: 1, save_to_db: true, params: {},
      exit_mode: "dynamic",
      ml_generator_model_id: "gen-btc-1d",
    }));
  });

  it("defaults deploy-from-backtest exit mode to Pure TP/SL for RetailBot2 family and allows Dynamic override without PURE_TP_SL", async () => {
    window.localStorage.setItem("token", "trader-session");
    const profile = { id: 4, username: "trader01", email: null, role: "trader", must_change_password: false };
    const familyStrategies = {
      strategies: [
        { id: "BB_REV", baseName: "BB_REV", isInverse: false, displayName: "BB_REV", category: "RetailBot2", validated: true, description: "BB", params: [], sharedParams: [] },
        ...strategies.strategies,
      ],
      retailbot2_strategy_names: ["BB_REV", "BB_REV_INV"],
    };
    const familyHistory = {
      runs: [
        { ...history.runs[0], id: 42, strategy: "BB_REV" },
        { ...history.runs[0], id: 43, strategy: "trend_ema_v1" },
      ],
    };
    const bbDetails = { ...details, run: { ...details.run, id: 42, strategy: "BB_REV" } };
    const trendDetails = { ...details, run: { ...details.run, id: 43, strategy: "trend_ema_v1" } };

    const deployCalls: Array<Record<string, unknown>> = [];
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      const json = (payload: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(payload), { status, headers: { "content-type": "application/json" } }));
      if (path === "/api/auth/me") return json(profile);
      if (path === "/api/backtest/promotion-policy") return json({ policy: promotionPolicy });
      if (path === "/api/backtest/promotion-audit?limit=5") return json({ events: [] });
      if (path === "/api/backtest/strategies") return json(familyStrategies);
      if (path === "/api/backtest/history?limit=100") return json(familyHistory);
      if (path === "/api/backtest/runs/42") return json(bbDetails);
      if (path === "/api/backtest/runs/43") return json(trendDetails);
      if (path === "/api/master-data/symbols") return json({ symbols: ["BTCUSDT"] });
      if (path === "/api/ml/generator-models") return json({ models: [] });
      if (path.startsWith("/api/paper/") && (method === "POST" || method === "PUT")) {
        const body = JSON.parse(String(init?.body || "{}")) as Record<string, unknown>;
        deployCalls.push(body);
        return json({ status: "success", id: 101 });
      }
      return json({});
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<AuthGate><BacktestStudioPanel /></AuthGate>);

    // Run 42 (BB_REV) defaults to Pure TP/SL
    fireEvent.click(await screen.findByRole("button", { name: "Deploy to Paper Trading" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("button", { name: "Pure TP/SL" })).toHaveAttribute("aria-pressed", "true");
    expect(within(dialog).getByRole("button", { name: "Dynamic" })).toHaveAttribute("aria-pressed", "false");

    // Override to Dynamic and submit -> no PURE_TP_SL in params
    fireEvent.click(within(dialog).getByRole("button", { name: "Dynamic" }));
    expect(within(dialog).getByRole("button", { name: "Dynamic" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(within(dialog).getByRole("button", { name: "Deploy to Paper Trading" }));
    await waitFor(() => expect(deployCalls).toHaveLength(1));
    expect(deployCalls[0].strategy_name).toBe("BB_REV");
    expect((deployCalls[0].params as Record<string, unknown> | undefined)?.PURE_TP_SL).toBeUndefined();

    // Non-family run (trend_ema_v1) defaults to Dynamic
    cleanup();
    const nonFamilyHistory = { runs: [{ ...history.runs[0], id: 43, strategy: "trend_ema_v1" }] };
    vi.stubGlobal("fetch", vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const path = String(input);
      const json = (payload: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(payload), { status, headers: { "content-type": "application/json" } }));
      if (path === "/api/auth/me") return json(profile);
      if (path === "/api/backtest/promotion-policy") return json({ policy: promotionPolicy });
      if (path === "/api/backtest/promotion-audit?limit=5") return json({ events: [] });
      if (path === "/api/backtest/strategies") return json(familyStrategies);
      if (path === "/api/backtest/history?limit=100") return json(nonFamilyHistory);
      if (path === "/api/backtest/runs/43") return json(trendDetails);
      if (path === "/api/master-data/symbols") return json({ symbols: ["BTCUSDT"] });
      if (path === "/api/ml/generator-models") return json({ models: [] });
      return json({});
    }));
    render(<AuthGate><BacktestStudioPanel /></AuthGate>);
    fireEvent.click(await screen.findByRole("button", { name: "Deploy to Paper Trading" }));
    const dialog2 = await screen.findByRole("dialog");
    expect(within(dialog2).getByRole("button", { name: "Dynamic" })).toHaveAttribute("aria-pressed", "true");
    expect(within(dialog2).getByRole("button", { name: "Pure TP/SL" })).toHaveAttribute("aria-pressed", "false");
  });
});
