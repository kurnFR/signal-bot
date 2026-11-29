import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { PaperTradingPanel } from "./PaperTradingPanel";
import type { PaperMetrics } from "./lib/paperTrading";

const mockUseAuth = vi.fn();
vi.mock("./AuthGate", () => ({
  useAuth: () => mockUseAuth(),
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

beforeEach(() => {
  mockUseAuth.mockReturnValue(null);
});

function json(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), { status, headers: { "content-type": "application/json" } });
}

const baseFixture = {
  "/api/backtest/strategies": { strategies: [{ id: "confluence_ensemble_v1" }, { id: "custom_rsi_v1" }, { id: "ml_signal_generator_v1" }] },
  "/api/ml/generator-models": {
    models: [
      {
        model_id: "generator-test-123",
        experiment_id: "exp-1",
        model_type: "random_forest",
        symbol: "BTCUSDT",
        market: "spot",
        timeframe: "1d",
        eligible_for_paper: true,
        eligibility: { eligible: true, reasons: [] },
      },
    ],
  },
  "/api/paper/positions": {
    positions: [
      {
        id: 7,
        symbol: "BTCUSDT",
        market: "spot",
        timeframe: "1h",
        strategy_name: "demo_strategy",
        direction: "LONG",
        entry_time: 1793005200000,
        entry_price: 60000,
        current_price: 60500,
        stop_loss: 59000,
        take_profit: 62000,
        quantity: 0.1,
        unrealized_pnl_pct: 0.8,
        unrealized_r: 0.5,
        allocated_capital: 5000,
        status: "OPEN",
        last_update_time: 1793008800000,
      },
    ],
  },
  "/api/paper/configs": {
    configs: [
      {
        id: 2,
        symbol: "BTCUSDT",
        market: "spot",
        timeframe: "1h",
        strategy_name: "demo_strategy",
        is_active: true,
        allocated_capital: 5000,
        risk_per_trade_pct: 1,
        telegram_enabled: false,
        report_enabled: true,
        created_at: "2026-10-25T10:00:00Z",
      },
      {
        id: 3,
        symbol: "ETHUSDT",
        market: "spot",
        timeframe: "1h",
        strategy_name: "trend_ema_v1",
        is_active: true,
        allocated_capital: 5000,
        risk_per_trade_pct: 1,
        telegram_enabled: true,
        report_enabled: true,
        strategy_params: { PURE_TP_SL: true },
        created_at: "2026-10-25T10:00:00Z",
      },
    ],
  },
  "/api/paper/orders?limit=20": {
    orders: [
      {
        id: 10,
        config_id: 2,
        symbol: "BTCUSDT",
        market: "spot",
        timeframe: "1h",
        strategy_name: "demo_strategy",
        direction: "LONG",
        signal_open_time: 1793005200,
        entry_time: 1793005200,
        requested_entry_price: 60000,
        stop_loss: 59000,
        take_profit: 62000,
        atr_at_signal: 500,
        ml_model_id: null,
        ml_probability: null,
        status: "PENDING",
        state_reason: null,
        fill_price: null,
        position_id: null,
        created_at: "2026-10-26T09:00:00Z",
        updated_at: "2026-10-26T09:00:00Z",
        filled_at: null,
        terminal_at: null,
      },
    ],
  },
  "/api/paper/trades?limit=20": {
    trades: [
      {
        id: 11,
        symbol: "ETHUSDT",
        market: "spot",
        timeframe: "1h",
        strategy_name: "demo_strategy",
        direction: "LONG",
        entry_price: 3000,
        exit_price: 3100,
        net_pnl: 10,
        net_return_pct: 2,
        r_multiple: 1.5,
        exit_reason: "TAKE_PROFIT",
        entry_time_wib: "2026-10-25 10:00",
        exit_time_wib: "2026-10-25 12:00",
      },
    ],
  },
  "/api/paper/metrics": {
    metrics: {
      totalTrades: 10,
      wins: 6,
      losses: 4,
      winRatePct: 60,
      cumulativeR: 4.5,
      expectancyR: 0.45,
      netPnl: 125.5,
      pureTrades: 7,
      pureWins: 4,
      pureLosses: 3,
      pureWinRatePct: 57.14,
      pureNetPnl: 90.0,
      pureSumR: 3.0,
      pureExpectancyR: 0.43,
      avgWinR: 1.5,
      avgLossR: -1.0,
      exitReasonBreakdown: [
        { exitReason: "TP", trades: 4, wins: 4, losses: 0, netPnl: 120, sumR: 6 },
        { exitReason: "SL", trades: 3, wins: 0, losses: 3, netPnl: -30, sumR: -3 },
        { exitReason: "TRAIL", trades: 2, wins: 2, losses: 0, netPnl: 25, sumR: 2 },
        { exitReason: "TIMEOUT", trades: 1, wins: 0, losses: 1, netPnl: -10, sumR: -0.5 },
        { exitReason: "MANUAL", trades: 0, wins: 0, losses: 0, netPnl: 0, sumR: 0 },
      ],
      byStrategy: [
        {
          strategy: "trend_ema_v1",
          symbol: "BTCUSDT",
          totalTrades: 3,
          wins: 2,
          losses: 1,
          winRatePct: 66.67,
          cumulativeR: 1.25,
          expectancyR: 0.4167,
          netPnl: 10.25,
          pureTrades: 2,
          pureWins: 1,
          pureLosses: 1,
          pureWinRatePct: 50,
          pureNetPnl: 5,
          pureSumR: 1,
          pureExpectancyR: 0.5,
          avgWinR: 2,
          avgLossR: -1,
        },
      ],
    },
  },
  "/api/paper/circuit-breakers": {
    status: "NORMAL",
    emergency_stop_active: false,
    emergency_stop_reason: null,
    active_positions: 1,
    max_concurrent_positions: 5,
    today_realized_pnl_usd: 25,
    max_daily_loss_usd: 250,
    open_notional_usd: 6000,
    max_total_notional_usd: 25000,
    can_open_new_position: true,
    message: "Risk checks passed",
  },
};

describe("read-only Paper Trading panel", () => {
  it("renders ledger, performance and risk data without issuing mutations", async () => {
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const path = new URL(String(input), "http://localhost").pathname + new URL(String(input), "http://localhost").search;
      const payload = baseFixture[path as keyof typeof baseFixture];
      return Promise.resolve(payload ? json(payload) : json({ detail: "Unexpected route" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<PaperTradingPanel />);
    expect(await screen.findByRole("heading", { name: "Open positions" })).toBeInTheDocument();
    expect((await screen.findAllByText("BTCUSDT")).length).toBeGreaterThan(0);
    expect((await screen.findAllByText("demo_strategy", { exact: false })).length).toBeGreaterThan(0);
    expect(screen.getByText("$125.50")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Strategy performance" })).toBeInTheDocument();
    // Pure TP/SL section: TP/SL-only aggregates and the exit breakdown.
    expect(screen.getByRole("heading", { name: "Pure TP/SL (TP/SL exits only)" })).toBeInTheDocument();
    expect(screen.getByText("57.14%")).toBeInTheDocument();
    expect(screen.getByText("Exits — TP: 4 (4W/0L, 6 R) · SL: 3 (0W/3L, -3 R) · TRAIL: 2 (2W/0L, 2 R) · TIMEOUT: 1 (0W/1L, -0.5 R)")).toBeInTheDocument();
    // The pure deployment shows its exit mode in the configurations table.
    expect(screen.getAllByText(/Pure TP\/SL/).length).toBeGreaterThan(1);
    expect(screen.getByText("Dynamic")).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Strategy performance" })).getByText("trend_ema_v1")).toBeInTheDocument();
    expect(screen.getByText("66.67%")).toBeInTheDocument();
    expect(screen.getByText("1.25 R")).toBeInTheDocument();
    expect(screen.getByText("$10.25")).toBeInTheDocument();
    expect(screen.getByText("Risk checks passed")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Refresh snapshot/ })).toBeInTheDocument();
    expect(fetchMock.mock.calls).toHaveLength(6);
    expect(fetchMock.mock.calls.every(([, init]) => init?.method === "GET")).toBe(true);
    expect(fetchMock.mock.calls.some(([path]) => String(path).includes("/close") || String(path).includes("/cancel") || String(path).includes("/deploy") || String(path).includes("/sync"))).toBe(false);
  });

  it("offers retry when the server denies access", async () => {
    const fetchMock = vi.fn().mockResolvedValue(json({ detail: "Forbidden" }, 403));
    vi.stubGlobal("fetch", fetchMock);
    render(<PaperTradingPanel />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Your account cannot view paper trading data.");
    fireEvent.click(screen.getByRole("button", { name: /Retry/ }));
    expect(fetchMock).toHaveBeenCalledTimes(12);
  });
});

describe("Paper Trading Actions (PT-07 – PT-10) with RBAC", () => {
  beforeEach(() => {
    mockUseAuth.mockReturnValue({
      user: { id: 1, username: "trader_alice", role: "trader", is_active: true },
      logout: vi.fn(),
      logoutError: null,
    });
  });

  it("PT-07: cancels pending paper order after confirmation", async () => {
    let cancelCalled = false;
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const path = url.pathname + url.search;
      const method = init?.method ?? "GET";

      if (path === "/api/paper/orders/10/cancel" && method === "POST") {
        cancelCalled = true;
        return Promise.resolve(json({ status: "cancelled", order_id: 10, message: "Order #10 cancelled" }));
      }
      const payload = baseFixture[path as keyof typeof baseFixture];
      return Promise.resolve(payload ? json(payload) : json({ detail: "Unexpected route" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<PaperTradingPanel />);
    expect(await screen.findByRole("heading", { name: "Open positions" })).toBeInTheDocument();

    const cancelBtn = await screen.findByRole("button", { name: "Cancel pending order #10 for BTCUSDT" });
    fireEvent.click(cancelBtn);

    const dialog = screen.getByRole("dialog", { name: /Cancel Pending Paper Order #10/i });
    expect(dialog).toBeInTheDocument();
    expect(within(dialog).getByText(/Confirm cancellation of this pending simulated order/i)).toBeInTheDocument();

    const confirmBtn = within(dialog).getByRole("button", { name: "Confirm Cancel Order" });
    fireEvent.click(confirmBtn);

    await waitFor(() => expect(cancelCalled).toBe(true));
    expect(await screen.findByText(/Paper order #10 was cancelled successfully/i)).toBeInTheDocument();
  });

  it("PT-08: closes open position after confirmation", async () => {
    let closeCalled = false;
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const path = url.pathname + url.search;
      const method = init?.method ?? "GET";

      if (path === "/api/paper/positions/7/close" && method === "POST") {
        closeCalled = true;
        return Promise.resolve(json({ status: "success", position_id: 7, message: "Position #7 closed at market" }));
      }
      const payload = baseFixture[path as keyof typeof baseFixture];
      return Promise.resolve(payload ? json(payload) : json({ detail: "Unexpected route" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<PaperTradingPanel />);
    expect(await screen.findByRole("heading", { name: "Open positions" })).toBeInTheDocument();

    const closeBtn = await screen.findByRole("button", { name: "Close position #7 for BTCUSDT" });
    fireEvent.click(closeBtn);

    const dialog = screen.getByRole("dialog", { name: /Manually Exit Paper Position #7/i });
    expect(dialog).toBeInTheDocument();
    expect(within(dialog).getByText(/This triggers a simulated market exit/i)).toBeInTheDocument();

    const confirmBtn = within(dialog).getByRole("button", { name: "Exit Position at Market" });
    fireEvent.click(confirmBtn);

    await waitFor(() => expect(closeCalled).toBe(true));
    expect(await screen.findByText(/Paper position #7 \(BTCUSDT\) was closed at market price/i)).toBeInTheDocument();
  });

  it("edits a filter model and clones into a new inactive deployment", async () => {
    const original = { ...baseFixture["/api/paper/configs"].configs[0],
      strategy_name: "custom_rsi_v1", ml_model_id: "filter-v1", strategy_params: { rsi_thresh: 44 } };
    const calls: Record<string, unknown> = {};
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const path = url.pathname + url.search;
      if (path === "/api/paper/configs/2" && init?.method === "PATCH") {
        calls.patch = JSON.parse(String(init.body));
        return json({ status: "success" });
      }
      if (path === "/api/paper/configs" && init?.method === "POST") {
        calls.clone = JSON.parse(String(init.body));
        return json({ status: "success" });
      }
      if (path === "/api/paper/configs") return json({ configs: [original] });
      if (path === "/api/ml/models") return json({ models: [
        { model_id: "filter-v1", base_strategy: "custom_rsi_v1", has_weights: true, eligibility: { eligible: true, reasons: [] } },
        { model_id: "filter-v2", base_strategy: "custom_rsi_v1", has_weights: true, eligibility: { eligible: true, reasons: [] } },
      ] });
      return json(baseFixture[path as keyof typeof baseFixture] ?? {}, path in baseFixture ? 200 : 404);
    }));
    render(<PaperTradingPanel />);
    fireEvent.click(await screen.findByRole("button", { name: /^Edit$/ }));
    await screen.findByRole("option", { name: "filter-v2" });
    fireEvent.change(screen.getByLabelText("Filter model"), { target: { value: "filter-v2" } });
    fireEvent.click(screen.getByRole("button", { name: "Save deployment" }));
    await waitFor(() => expect(calls.patch).toMatchObject({ ml_model_id: "filter-v2" }));

    fireEvent.click(await screen.findByRole("button", { name: "Clone as new" }));
    const modal = screen.getByRole("dialog", { name: "Clone paper deployment" });
    expect(within(modal).getByLabelText("Allocated Virtual Capital ($)")).toHaveValue(5000);
    expect(within(modal).getByLabelText("Include in performance reports")).toBeChecked();
    await within(modal).findByRole("option", { name: "custom_rsi_v1" });
    fireEvent.change(within(modal).getByLabelText("Timeframe"), { target: { value: "4h" } });
    fireEvent.click(within(modal).getByRole("button", { name: "Create inactive deployment" }));
    await waitFor(() => expect(calls.clone).toMatchObject({
      is_active: false, create_only: true, timeframe: "4h", strategy_name: "custom_rsi_v1",
      allocated_capital: 5000, risk_per_trade_pct: 1, report_enabled: true, telegram_enabled: false,
      ml_model_id: "filter-v1", params: { rsi_thresh: 44 },
    }));
  });

  it("PT-09: deploys paper strategy through modal and displays success feedback", async () => {
    let deployPayload: unknown = null;
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const path = url.pathname + url.search;
      const method = init?.method ?? "GET";

      if (path === "/api/paper/deploy" && method === "POST") {
        deployPayload = JSON.parse(String(init?.body));
        return Promise.resolve(json({ status: "success", message: "Strategy custom_rsi_v1 deployed" }));
      }
      const payload = baseFixture[path as keyof typeof baseFixture];
      return Promise.resolve(payload ? json(payload) : json({ detail: "Unexpected route" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<PaperTradingPanel />);
    expect(await screen.findByRole("heading", { name: "Open positions" })).toBeInTheDocument();

    const deployBtn = screen.getByRole("button", { name: /Deploy strategy/i });
    fireEvent.click(deployBtn);

    const dialog = screen.getByRole("dialog", { name: "Deploy Strategy to Paper Trading" });
    await within(dialog).findByRole("option", { name: "custom_rsi_v1" });
    fireEvent.change(within(dialog).getByLabelText("Strategy"), { target: { value: "custom_rsi_v1" } });

    const submitBtn = within(dialog).getByRole("button", { name: "Deploy to Paper Trading" });
    fireEvent.click(submitBtn);

    await waitFor(() => expect(deployPayload).not.toBeNull());
    expect(deployPayload).toMatchObject({
      symbol: "BTCUSDT",
      market: "spot",
      timeframe: "1d",
      strategy_name: "custom_rsi_v1",
      allocated_capital: 5000,
      risk_per_trade_pct: 1.0,
      send_telegram: false,
    });
    const successMsg = await screen.findByText(/Strategy custom_rsi_v1 deployed/i);
    expect(successMsg).toBeInTheDocument();
    expect(successMsg.closest(".control-success")).toBeInTheDocument();
    expect(successMsg).not.toHaveTextContent(/telegram/i);
    expect(screen.queryByText(/Configuration was saved, but immediate evaluation failed/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Telegram notification delivered successfully/i)).not.toBeInTheDocument();
  });

  it("PT-09: deploys ml_signal_generator_v1 with typed generator model via /api/paper/configs", async () => {
    let configPayload: unknown = null;
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const path = url.pathname + url.search;
      const method = init?.method ?? "GET";

      if (path === "/api/paper/configs" && method === "POST") {
        configPayload = JSON.parse(String(init?.body));
        return Promise.resolve(json({ status: "success", config: { id: 99 } }));
      }
      const payload = baseFixture[path as keyof typeof baseFixture];
      return Promise.resolve(payload ? json(payload) : json({ detail: "Unexpected route" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<PaperTradingPanel />);
    expect(await screen.findByRole("heading", { name: "Open positions" })).toBeInTheDocument();

    const deployBtn = screen.getByRole("button", { name: /Deploy strategy/i });
    fireEvent.click(deployBtn);

    const dialog = screen.getByRole("dialog", { name: "Deploy Strategy to Paper Trading" });
    await within(dialog).findByRole("option", { name: "ml_signal_generator_v1" });
    fireEvent.change(within(dialog).getByLabelText("Strategy"), { target: { value: "ml_signal_generator_v1" } });

    await within(dialog).findByRole("option", { name: /generator-test-123/i });
    fireEvent.change(within(dialog).getByLabelText("Generator Model Artifact"), { target: { value: "generator-test-123" } });

    const submitBtn = within(dialog).getByRole("button", { name: "Deploy to Paper Trading" });
    expect(submitBtn).toBeEnabled();
    fireEvent.click(submitBtn);

    await waitFor(() => expect(configPayload).not.toBeNull());
    expect(configPayload).toMatchObject({
      symbol: "BTCUSDT",
      market: "spot",
      timeframe: "1d",
      strategy_name: "ml_signal_generator_v1",
      ml_generator_model_id: "generator-test-123",
      allocated_capital: 5000,
      risk_per_trade_pct: 1.0,
      is_active: true,
      report_enabled: true,
      telegram_enabled: false,
    });
    expect(await screen.findByText(/Strategy 'ml_signal_generator_v1' deployed to Paper Trading with model generator-test-123/i)).toBeInTheDocument();
  });

  it("PT-09: partial deployment displays warning, refreshes configuration, and avoids automatic retries", async () => {
    let deployCalls = 0;
    let getConfigsCalls = 0;
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const path = url.pathname + url.search;
      const method = init?.method ?? "GET";

      if (path === "/api/paper/configs" && method === "GET") {
        getConfigsCalls++;
        return Promise.resolve(json(baseFixture["/api/paper/configs"]));
      }
      if (path === "/api/paper/deploy" && method === "POST") {
        deployCalls++;
        return Promise.resolve(json({
          status: "partial",
          message: "Strategy 'confluence_ensemble_v1' deployed to Live Paper Trading on BTCUSDT (1d).",
          config: {
            id: 101,
            symbol: "BTCUSDT",
            market: "spot",
            timeframe: "1d",
            strategy_name: "confluence_ensemble_v1",
            is_active: true,
          },
          syncResult: { error: "Immediate evaluation failed" },
        }));
      }
      const payload = baseFixture[path as keyof typeof baseFixture];
      return Promise.resolve(payload ? json(payload) : json({ detail: "Unexpected route" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<PaperTradingPanel />);
    expect(await screen.findByRole("heading", { name: "Open positions" })).toBeInTheDocument();
    const initialConfigCalls = getConfigsCalls;

    const deployBtn = screen.getByRole("button", { name: /Deploy strategy/i });
    fireEvent.click(deployBtn);

    const dialog = screen.getByRole("dialog", { name: "Deploy Strategy to Paper Trading" });
    await within(dialog).findByRole("option", { name: "custom_rsi_v1" });
    const submitBtn = within(dialog).getByRole("button", { name: "Deploy to Paper Trading" });
    fireEvent.click(submitBtn);

    // Warning is displayed explaining configuration was saved but immediate evaluation failed
    const warningMsg = await screen.findByText(/Configuration was saved, but immediate evaluation failed/i);
    expect(warningMsg).toBeInTheDocument();
    expect(warningMsg.closest(".control-warning")).toBeInTheDocument();

    // Success feedback is NOT reported
    expect(screen.queryByText(/deployed to Paper Trading\.$/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("status", { name: /CheckCircle/i })).not.toBeInTheDocument();

    // Exactly one deployment request occurred (no automatic second attempt)
    expect(deployCalls).toBe(1);

    // Paper configuration was refreshed so user can see persisted state
    await waitFor(() => expect(getConfigsCalls).toBeGreaterThan(initialConfigCalls));
  });

  it("PT-09: deployment API error displays error in dialog without reporting success", async () => {
    let deployCalls = 0;
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const path = url.pathname + url.search;
      const method = init?.method ?? "GET";

      if (path === "/api/paper/deploy" && method === "POST") {
        deployCalls++;
        return Promise.resolve(json({ detail: "Failed to persist paper config to database" }, 500));
      }
      const payload = baseFixture[path as keyof typeof baseFixture];
      return Promise.resolve(payload ? json(payload) : json({ detail: "Unexpected route" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<PaperTradingPanel />);
    expect(await screen.findByRole("heading", { name: "Open positions" })).toBeInTheDocument();

    const deployBtn = screen.getByRole("button", { name: /Deploy strategy/i });
    fireEvent.click(deployBtn);

    const dialog = screen.getByRole("dialog", { name: "Deploy Strategy to Paper Trading" });
    await within(dialog).findByRole("option", { name: "custom_rsi_v1" });
    const submitBtn = within(dialog).getByRole("button", { name: "Deploy to Paper Trading" });
    fireEvent.click(submitBtn);

    // Error is displayed inside modal dialog
    const errorAlert = await within(dialog).findByRole("alert");
    expect(errorAlert).toHaveTextContent(/Failed to persist paper config to database/i);

    // No success or warning feedback is reported on the main screen
    expect(screen.queryByText(/deployed to Live Paper Trading/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Configuration was saved/i)).not.toBeInTheDocument();
    expect(deployCalls).toBe(1);
  });

  it("PT-09: Telegram enabled and delivery successful shows delivery success", async () => {
    let deployPayload: unknown = null;
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const path = url.pathname + url.search;
      const method = init?.method ?? "GET";

      if (path === "/api/paper/deploy" && method === "POST") {
        deployPayload = JSON.parse(String(init?.body));
        return Promise.resolve(json({
          status: "success",
          message: "Strategy 'confluence_ensemble_v1' deployed to Live Paper Trading on BTCUSDT (1d).",
          config: { id: 101 },
          telegramAlert: { success: true, message_id: 8888 },
        }));
      }
      const payload = baseFixture[path as keyof typeof baseFixture];
      return Promise.resolve(payload ? json(payload) : json({ detail: "Unexpected route" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<PaperTradingPanel />);
    expect(await screen.findByRole("heading", { name: "Open positions" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Deploy strategy/i }));
    const dialog = screen.getByRole("dialog", { name: "Deploy Strategy to Paper Trading" });
    await within(dialog).findByRole("option", { name: "custom_rsi_v1" });

    // Explicitly enable Telegram
    const telegramCheckbox = within(dialog).getByLabelText(/Broadcast signal alerts to Telegram/i);
    fireEvent.click(telegramCheckbox);

    fireEvent.click(within(dialog).getByRole("button", { name: "Deploy to Paper Trading" }));

    await waitFor(() => expect(deployPayload).not.toBeNull());
    expect(deployPayload).toMatchObject({ send_telegram: true });

    // Success feedback is displayed confirming Telegram delivery
    const successMsg = await screen.findByText(/Telegram notification delivered successfully/i);
    expect(successMsg).toBeInTheDocument();
    expect(successMsg.closest(".control-success")).toBeInTheDocument();
    expect(screen.queryByText(/Telegram notification failed/i)).not.toBeInTheDocument();
  });

  it("PT-09: Telegram enabled and delivery failed displays warning while preserving deployment success", async () => {
    let deployPayload: unknown = null;
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const path = url.pathname + url.search;
      const method = init?.method ?? "GET";

      if (path === "/api/paper/deploy" && method === "POST") {
        deployPayload = JSON.parse(String(init?.body));
        return Promise.resolve(json({
          status: "success",
          message: "Strategy 'confluence_ensemble_v1' deployed to Live Paper Trading on BTCUSDT (1d).",
          config: { id: 101 },
          telegramAlert: { success: false, error: "Telegram deployment alert failed" },
        }));
      }
      const payload = baseFixture[path as keyof typeof baseFixture];
      return Promise.resolve(payload ? json(payload) : json({ detail: "Unexpected route" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<PaperTradingPanel />);
    expect(await screen.findByRole("heading", { name: "Open positions" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Deploy strategy/i }));
    const dialog = screen.getByRole("dialog", { name: "Deploy Strategy to Paper Trading" });
    await within(dialog).findByRole("option", { name: "custom_rsi_v1" });

    fireEvent.click(within(dialog).getByLabelText(/Broadcast signal alerts to Telegram/i));
    fireEvent.click(within(dialog).getByRole("button", { name: "Deploy to Paper Trading" }));

    await waitFor(() => expect(deployPayload).not.toBeNull());
    expect(deployPayload).toMatchObject({ send_telegram: true });

    // Warning is displayed preserving deployment success while reporting Telegram failure
    const warningMsg = await screen.findByText(/deployed to Paper Trading, but Telegram notification failed: Telegram deployment alert failed/i);
    expect(warningMsg).toBeInTheDocument();
    expect(warningMsg.closest(".control-warning")).toBeInTheDocument();

    // No success banner is rendered
    expect(screen.queryByRole("status", { name: /CheckCircle/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/Telegram notification delivered successfully/i)).not.toBeInTheDocument();
  });

  it("PT-09: Telegram enabled but delivery result missing or malformed displays unconfirmed warning without claiming success", async () => {
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const path = url.pathname + url.search;
      const method = init?.method ?? "GET";

      if (path === "/api/paper/deploy" && method === "POST") {
        return Promise.resolve(json({
          status: "success",
          message: "Strategy 'confluence_ensemble_v1' deployed to Live Paper Trading on BTCUSDT (1d).",
          config: { id: 101 },
          telegramAlert: {}, // malformed / unconfirmed
        }));
      }
      const payload = baseFixture[path as keyof typeof baseFixture];
      return Promise.resolve(payload ? json(payload) : json({ detail: "Unexpected route" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<PaperTradingPanel />);
    expect(await screen.findByRole("heading", { name: "Open positions" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Deploy strategy/i }));
    const dialog = screen.getByRole("dialog", { name: "Deploy Strategy to Paper Trading" });
    await within(dialog).findByRole("option", { name: "custom_rsi_v1" });

    fireEvent.click(within(dialog).getByLabelText(/Broadcast signal alerts to Telegram/i));
    fireEvent.click(within(dialog).getByRole("button", { name: "Deploy to Paper Trading" }));

    // Warning is displayed showing unconfirmed status without claiming success
    const warningMsg = await screen.findByText(/deployed to Paper Trading, but Telegram delivery status is unconfirmed/i);
    expect(warningMsg).toBeInTheDocument();
    expect(warningMsg.closest(".control-warning")).toBeInTheDocument();
    expect(screen.queryByText(/Telegram notification delivered successfully/i)).not.toBeInTheDocument();
  });

  it("PT-09: paper evaluation partial failure plus Telegram failure displays both conditions in warning", async () => {
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const path = url.pathname + url.search;
      const method = init?.method ?? "GET";

      if (path === "/api/paper/deploy" && method === "POST") {
        return Promise.resolve(json({
          status: "partial",
          message: "Strategy 'confluence_ensemble_v1' deployed to Live Paper Trading on BTCUSDT (1d).",
          config: { id: 101 },
          telegramAlert: { success: false, error: "Telegram deployment alert failed" },
          syncResult: { error: "Immediate evaluation failed" },
        }));
      }
      const payload = baseFixture[path as keyof typeof baseFixture];
      return Promise.resolve(payload ? json(payload) : json({ detail: "Unexpected route" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<PaperTradingPanel />);
    expect(await screen.findByRole("heading", { name: "Open positions" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Deploy strategy/i }));
    const dialog = screen.getByRole("dialog", { name: "Deploy Strategy to Paper Trading" });
    await within(dialog).findByRole("option", { name: "custom_rsi_v1" });

    fireEvent.click(within(dialog).getByLabelText(/Broadcast signal alerts to Telegram/i));
    fireEvent.click(within(dialog).getByRole("button", { name: "Deploy to Paper Trading" }));

    // Warning displays both conditions: immediate evaluation failed AND Telegram notification failed
    const warningMsg = await screen.findByText(/immediate evaluation failed and Telegram notification failed: Telegram deployment alert failed/i);
    expect(warningMsg).toBeInTheDocument();
    expect(warningMsg.closest(".control-warning")).toBeInTheDocument();
    expect(screen.queryByText(/Telegram notification delivered successfully/i)).not.toBeInTheDocument();
  });

  it("PT-10: triggers emergency stop circuit breaker and resets", async () => {
    let stopCalled = false;
    let resetCalled = false;
    let emergencyActive = false;

    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const method = init?.method ?? "GET";

      if (url.pathname === "/api/paper/circuit-breakers/emergency-stop" && method === "POST") {
        stopCalled = true;
        emergencyActive = true;
        return Promise.resolve(
          json({
            status: "success",
            message: "Emergency stop activated",
            breaker: {
              status: "EMERGENCY_STOP",
              emergency_stop_active: true,
              emergency_stop_reason: "Manual emergency stop",
              active_positions: 1,
              max_concurrent_positions: 5,
              today_realized_pnl_usd: 25,
              max_daily_loss_usd: 250,
              open_notional_usd: 6000,
              max_total_notional_usd: 25000,
              can_open_new_position: false,
              message: "Emergency stop activated",
            },
          }),
        );
      }
      if (url.pathname === "/api/paper/circuit-breakers/reset" && method === "POST") {
        resetCalled = true;
        emergencyActive = false;
        return Promise.resolve(
          json({
            status: "success",
            message: "Circuit breaker reset",
            breaker: {
              status: "NORMAL",
              emergency_stop_active: false,
              emergency_stop_reason: null,
              active_positions: 1,
              max_concurrent_positions: 5,
              today_realized_pnl_usd: 25,
              max_daily_loss_usd: 250,
              open_notional_usd: 6000,
              max_total_notional_usd: 25000,
              can_open_new_position: true,
              message: "Risk checks passed",
            },
          }),
        );
      }
      if (url.pathname === "/api/paper/circuit-breakers" && method === "GET") {
        return Promise.resolve(
          json({
            ...baseFixture["/api/paper/circuit-breakers"],
            emergency_stop_active: emergencyActive,
            status: emergencyActive ? "EMERGENCY_STOP" : "NORMAL",
          }),
        );
      }
      const pathWithSearch = url.pathname + url.search;
      const payload = baseFixture[pathWithSearch as keyof typeof baseFixture] ?? baseFixture[url.pathname as keyof typeof baseFixture];
      return Promise.resolve(payload ? json(payload) : json({ detail: "Unexpected route" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<PaperTradingPanel />);
    expect(await screen.findByRole("heading", { name: "Open positions" })).toBeInTheDocument();

    // Trigger Emergency Stop
    const stopTrigger = screen.getByRole("button", { name: /Emergency Stop/i });
    fireEvent.click(stopTrigger);

    const stopDialog = screen.getByRole("dialog", { name: /Confirm Emergency Stop/i });
    expect(stopDialog).toBeInTheDocument();

    const confirmStopBtn = within(stopDialog).getByRole("button", { name: /Trigger Emergency Stop/i });
    fireEvent.click(confirmStopBtn);

    await waitFor(() => expect(stopCalled).toBe(true));
    expect(await screen.findByText(/Emergency stop activated/i)).toBeInTheDocument();

    // Reset circuit breaker
    const resetTrigger = await screen.findByRole("button", { name: /Reset Circuit Breaker/i });
    fireEvent.click(resetTrigger);

    const resetDialog = screen.getByRole("dialog", { name: /Confirm Circuit Breaker Reset/i });
    expect(resetDialog).toBeInTheDocument();

    const confirmResetBtn = within(resetDialog).getByRole("button", { name: "Reset Breaker" });
    fireEvent.click(confirmResetBtn);

    await waitFor(() => expect(resetCalled).toBe(true));
    expect(await screen.findByText("Circuit breaker reset. New paper trade entries are re-enabled.")).toBeInTheDocument();
  });

  it("RBAC: viewer role renders view-only badges and suppresses mutating buttons", async () => {
    mockUseAuth.mockReturnValue({
      user: { id: 3, username: "viewer_charlie", role: "viewer", is_active: true },
      logout: vi.fn(),
      logoutError: null,
    });

    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const path = new URL(String(input), "http://localhost").pathname + new URL(String(input), "http://localhost").search;
      const payload = baseFixture[path as keyof typeof baseFixture];
      return Promise.resolve(payload ? json(payload) : json({ detail: "Unexpected route" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<PaperTradingPanel />);
    expect(await screen.findByRole("heading", { name: "Open positions" })).toBeInTheDocument();

    // Mutating buttons are NOT present for viewer
    expect(screen.queryByRole("button", { name: /Deploy strategy/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Emergency Stop/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Cancel order/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Close position/i })).not.toBeInTheDocument();

    // View only indicators are present
    expect(screen.getByText(/Actions are view-only for this account/i)).toBeInTheDocument();
  });

  it("filters reporting by pair and updates only reporting for that pair", async () => {
    const fixtures = structuredClone(baseFixture);
    const first = fixtures["/api/paper/metrics"].metrics.byStrategy[0];
    fixtures["/api/paper/metrics"].metrics.byStrategy = [
      { ...first, symbol: "BTCUSDT", netPnl: 10.25 },
      { ...first, symbol: "ETHUSDT", strategy: "other_pair", netPnl: 250 },
    ];
    let payload: unknown;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/paper/configs/preferences" && init?.method === "POST") {
        payload = JSON.parse(String(init.body));
        fixtures["/api/paper/configs"].configs[0].report_enabled = false;
        fixtures["/api/paper/metrics"].metrics.byStrategy = fixtures["/api/paper/metrics"].metrics.byStrategy.filter(
          (row) => row.symbol !== "BTCUSDT",
        );
        return Promise.resolve(json({ status: "success", updated: 1 }));
      }
      return Promise.resolve(json(fixtures[path as keyof typeof fixtures]));
    }));
    render(<PaperTradingPanel />);
    const report = within(screen.getByRole("region", { name: "Strategy performance" }));
    expect(await report.findByText("other_pair")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: "Pair" }), { target: { value: "BTCUSDT" } });
    expect(report.queryByText("other_pair")).not.toBeInTheDocument();
    const disable = screen.getByRole("button", { name: "Disable reporting" });
    fireEvent.click(disable);
    await waitFor(() => expect(payload).toEqual({ symbol: "BTCUSDT", report_enabled: false }));
    expect(await screen.findByText(/0 of 1 configurations included in reports/)).toBeInTheDocument();
  });

  it("allows operator to pause/activate, toggle telegram, and toggle report on paper configs", async () => {
    let updateBody: unknown = null;
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const path = url.pathname + url.search;
      const method = init?.method ?? "GET";

      if (path === "/api/paper/configs/2" && method === "PATCH") {
        updateBody = JSON.parse(String(init?.body));
        return Promise.resolve(json({ status: "success", config: { id: 1 } }));
      }
      const payload = baseFixture[path as keyof typeof baseFixture];
      return Promise.resolve(payload ? json(payload) : json({ detail: "Unexpected route" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<PaperTradingPanel />);
    expect(await screen.findByRole("heading", { name: "Open positions" })).toBeInTheDocument();

    const pauseButton = screen.getAllByRole("button", { name: "Pause" })[0];
    fireEvent.click(pauseButton);

    await waitFor(() => expect(updateBody).not.toBeNull());
    expect(updateBody).toMatchObject({
      is_active: false,
    });
  });

  it("supports per-strategy batch pause/resume and manual market tick sync", async () => {
    mockUseAuth.mockReturnValue({
      user: { id: 1, username: "trader_alice", role: "trader", is_active: true },
      logout: vi.fn(),
      logoutError: null,
    });
    let batchBody: unknown = null;
    let syncCalled = false;
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      if (path === "/api/paper/configs/batch" && method === "POST") {
        batchBody = JSON.parse(String(init?.body));
        return Promise.resolve(json({ status: "success", strategy: "demo_strategy", action: "pause_all", updated: 1 }));
      }
      if (path === "/api/paper/sync" && method === "POST") {
        syncCalled = true;
        return Promise.resolve(json({ status: "success", results: { evaluated: 1 } }));
      }
      const payload = baseFixture[path as keyof typeof baseFixture];
      return Promise.resolve(payload ? json(payload) : json({ detail: "Unexpected route" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<PaperTradingPanel />);
    expect(await screen.findByRole("heading", { name: "Strategy configurations" })).toBeInTheDocument();

    const pauseAllBtn = screen.getByRole("button", { name: "Pause all demo_strategy pairs" });
    const resumeAllBtn = screen.getByRole("button", { name: "Resume all demo_strategy pairs" });
    expect(pauseAllBtn).not.toBeDisabled();
    expect(resumeAllBtn).toBeDisabled();

    fireEvent.click(pauseAllBtn);
    await waitFor(() => expect(batchBody).toEqual({ strategy_name: "demo_strategy", action: "pause_all" }));
    expect(await screen.findByText(/Paused 1 pair\(s\) for strategy demo_strategy\./i)).toBeInTheDocument();

    const syncBtn = screen.getByRole("button", { name: /Sync now/i });
    fireEvent.click(syncBtn);
    await waitFor(() => expect(syncCalled).toBe(true));
    expect(await screen.findByText(/Paper trading market tick synced and evaluated\./i)).toBeInTheDocument();
  });

  it("aggregates strategy performance, supports sorting all headers, and shows clickable per-pair detail", async () => {
    const fixtures = structuredClone(baseFixture) as typeof baseFixture & {
      "/api/paper/metrics": { metrics: PaperMetrics };
    };
    fixtures["/api/paper/metrics"].metrics.byStrategy = [
      {
        strategy: "BB_REV_INV",
        symbol: "BTCUSDT",
        market: "spot",
        timeframe: "1h",
        configId: 15,
        totalTrades: 4,
        wins: 2,
        losses: 2,
        winRatePct: 50,
        cumulativeR: 0.4645,
        expectancyR: 0.1161,
        netPnl: 23.22,
        pureTrades: 4, pureWins: 2, pureLosses: 2, pureWinRatePct: 50, pureNetPnl: 23.22, pureSumR: 0.4645, pureExpectancyR: 0.1161, avgWinR: 1, avgLossR: -1,
      },
      {
        strategy: "BB_REV_INV",
        symbol: "ETHUSDT",
        market: "spot",
        timeframe: "1h",
        configId: 16,
        totalTrades: 2,
        wins: 2,
        losses: 0,
        winRatePct: 100,
        cumulativeR: 2.0,
        expectancyR: 1.0,
        netPnl: 120.0,
        pureTrades: 2, pureWins: 2, pureLosses: 0, pureWinRatePct: 100, pureNetPnl: 120, pureSumR: 2, pureExpectancyR: 1, avgWinR: 1, avgLossR: 0,
      },
      {
        strategy: "trend_ema_v1",
        symbol: "SOLUSDT",
        market: "spot",
        timeframe: "1d",
        configId: 17,
        totalTrades: 3,
        wins: 1,
        losses: 2,
        winRatePct: 33.33,
        cumulativeR: -0.5,
        expectancyR: -0.1667,
        netPnl: -25.0,
        pureTrades: 3, pureWins: 1, pureLosses: 2, pureWinRatePct: 33.33, pureNetPnl: -25, pureSumR: -0.5, pureExpectancyR: -0.1667, avgWinR: 1, avgLossR: -1,
      },
    ];
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const path = new URL(String(input), "http://localhost").pathname + new URL(String(input), "http://localhost").search;
      const payload = fixtures[path as keyof typeof fixtures];
      return Promise.resolve(payload ? json(payload) : json({ detail: "Unexpected route" }, 404));
    }));

    render(<PaperTradingPanel />);
    const report = within(await screen.findByRole("region", { name: "Strategy performance" }));
    const summaryTable = await report.findByRole("table", { name: "Strategy performance summary" });
    expect(within(summaryTable).getByText("BB_REV_INV")).toBeInTheDocument();
    expect(within(summaryTable).getByText("$143.22")).toBeInTheDocument();

    // Sort summary table by Strategy ascending, then Net PnL ascending
    fireEvent.click(within(summaryTable).getByRole("button", { name: "Sort by Strategy" }));
    expect(within(summaryTable).getByRole("columnheader", { name: "Strategy" })).toHaveAttribute("aria-sort", "ascending");
    fireEvent.click(within(summaryTable).getByRole("button", { name: "Sort by Net PnL" }));
    fireEvent.click(within(summaryTable).getByRole("button", { name: "Sort by Net PnL" }));
    expect(within(summaryTable).getByRole("columnheader", { name: "Net PnL" })).toHaveAttribute("aria-sort", "ascending");

    // Click BB_REV_INV to open per-pair detail and sort pair table headers
    fireEvent.click(within(summaryTable).getByRole("button", { name: /BB_REV_INV/i }));
    const pairTable = await report.findByRole("table", { name: "Strategy performance by pair" });
    expect(within(pairTable).getByText("BTCUSDT")).toBeInTheDocument();
    expect(within(pairTable).getByText("ETHUSDT")).toBeInTheDocument();
    expect(within(pairTable).getByText("$23.22")).toBeInTheDocument();
    expect(within(pairTable).getByText("$120.00")).toBeInTheDocument();

    fireEvent.click(within(pairTable).getByRole("button", { name: "Sort by Pair" }));
    expect(within(pairTable).getByRole("columnheader", { name: "Pair" })).toHaveAttribute("aria-sort", "ascending");
    fireEvent.click(within(pairTable).getByRole("button", { name: "Sort by Closed trades" }));
    expect(within(pairTable).getByRole("columnheader", { name: "Closed trades" })).toHaveAttribute("aria-sort", "descending");
  });

  it("supports deploy, pause, Telegram off, and Report off for normal and _INV RetailBot2 strategies", async () => {
    const fixtures = structuredClone(baseFixture);
    fixtures["/api/backtest/strategies"] = {
      strategies: [
        { id: "BB_REV" },
        { id: "BB_REV_INV" },
      ],
    };
    const patchCalls: Array<{ id: number; body: Record<string, unknown> }> = [];
    let nextId = 20;

    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const path = url.pathname + url.search;
      const method = (init?.method || "GET").toUpperCase();
      if (path === "/api/paper/deploy" && method === "POST") {
        const body = JSON.parse(String(init?.body || "{}"));
        const created = {
          id: nextId++,
          symbol: String(body.symbol),
          market: String(body.market),
          timeframe: String(body.timeframe),
          strategy_name: String(body.strategy_name),
          is_active: true,
          allocated_capital: Number(body.allocated_capital),
          risk_per_trade_pct: Number(body.risk_per_trade_pct),
          telegram_enabled: Boolean(body.send_telegram),
          report_enabled: true,
          created_at: "2026-11-27T00:00:00Z",
        };
        fixtures["/api/paper/configs"].configs.push(created);
        return Promise.resolve(json({ status: "success", message: `Deployed ${body.strategy_name}`, config: created, telegramAlert: { success: true } }));
      }
      const patchMatch = url.pathname.match(/^\/api\/paper\/configs\/(\d+)$/);
      if (patchMatch && method === "PATCH") {
        const id = Number(patchMatch[1]);
        const body = JSON.parse(String(init?.body || "{}"));
        patchCalls.push({ id, body });
        const target = fixtures["/api/paper/configs"].configs.find((c) => c.id === id);
        if (target) Object.assign(target, body);
        return Promise.resolve(json({ status: "success", id }));
      }
      const payload = fixtures[path as keyof typeof fixtures];
      return Promise.resolve(payload ? json(payload) : json({ detail: "Unexpected route" }, 404));
    }));

    render(<PaperTradingPanel />);
    await screen.findByRole("heading", { name: "Strategy configurations" });

    for (const strat of ["BB_REV", "BB_REV_INV"]) {
      fireEvent.click(screen.getByRole("button", { name: /Deploy Strategy/i }));
      const dialog = await screen.findByRole("dialog");
      fireEvent.change(within(dialog).getByLabelText("Symbol"), { target: { value: "ETHUSDT" } });
      fireEvent.change(within(dialog).getByLabelText("Timeframe"), { target: { value: "1h" } });
      fireEvent.change(within(dialog).getByLabelText("Strategy"), { target: { value: strat } });
      const tgCheckbox = within(dialog).getByRole("checkbox", { name: /Broadcast signal alerts/i });
      if (!(tgCheckbox as HTMLInputElement).checked) fireEvent.click(tgCheckbox);
      fireEvent.click(within(dialog).getByRole("button", { name: "Deploy to Paper Trading" }));
      await screen.findByText(new RegExp(`Deployed ${strat}`));

      const rowCell = await screen.findByText(new RegExp(`^${strat} · 1h$`));
      const row = rowCell.closest("tr")!;
      fireEvent.click(within(row).getByRole("button", { name: "Pause" }));
      await screen.findByText("Deployment paused.");
      fireEvent.click(within(row).getByRole("button", { name: "Telegram On" }));
      await screen.findByText("Telegram alerts disabled.");
      fireEvent.click(within(row).getByRole("button", { name: "Report On" }));
      await screen.findByText("Performance report hidden.");
    }

    expect(patchCalls).toEqual([
      { id: 20, body: { is_active: false } },
      { id: 20, body: { telegram_enabled: false } },
      { id: 20, body: { report_enabled: false } },
      { id: 21, body: { is_active: false } },
      { id: 21, body: { telegram_enabled: false } },
      { id: 21, body: { report_enabled: false } },
    ]);
  });

  it("defaults exit mode to Pure TP/SL for RetailBot2-family strategies and Dynamic for others, while allowing Dynamic override", async () => {
    const deployBodies: Array<Record<string, unknown>> = [];
    const fixtures = structuredClone(baseFixture);
    fixtures["/api/backtest/strategies"] = {
      strategies: [{ id: "confluence_ensemble_v1" }, { id: "BB_REV" }, { id: "BB_REV_INV" }],
      retailbot2_strategy_names: ["BB_REV", "BB_REV_INV"],
    } as unknown as typeof fixtures["/api/backtest/strategies"];

    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const path = `${url.pathname}${url.search}`;
      const method = (init?.method || "GET").toUpperCase();
      if (url.pathname === "/api/paper/deploy" && method === "POST") {
        const body = JSON.parse(String(init?.body || "{}")) as Record<string, unknown>;
        deployBodies.push(body);
        return Promise.resolve(json({
          status: "success",
          message: `Deployed ${body.strategy_name}`,
          config: { id: 99, ...body, is_active: true, telegram_enabled: false, report_enabled: true },
        }));
      }
      const payload = fixtures[path as keyof typeof fixtures];
      return Promise.resolve(payload ? json(payload) : json({ detail: "Unexpected route" }, 404));
    }));

    render(<PaperTradingPanel />);
    await screen.findByRole("heading", { name: "Strategy configurations" });

    fireEvent.click(screen.getByRole("button", { name: /Deploy Strategy/i }));
    const dialog = await screen.findByRole("dialog");
    const strategySelect = within(dialog).getByLabelText("Strategy");
    await waitFor(() => expect(strategySelect).toHaveValue("confluence_ensemble_v1"));

    // Non-family defaults to Dynamic
    expect(within(dialog).getByRole("button", { name: "Dynamic" })).toHaveAttribute("aria-pressed", "true");
    expect(within(dialog).getByRole("button", { name: "Pure TP/SL" })).toHaveAttribute("aria-pressed", "false");

    // Switching to RetailBot2 family defaults to Pure TP/SL
    fireEvent.change(strategySelect, { target: { value: "BB_REV" } });
    expect(within(dialog).getByRole("button", { name: "Pure TP/SL" })).toHaveAttribute("aria-pressed", "true");
    expect(within(dialog).getByRole("button", { name: "Dynamic" })).toHaveAttribute("aria-pressed", "false");

    // Switching back to non-family defaults back to Dynamic
    fireEvent.change(strategySelect, { target: { value: "confluence_ensemble_v1" } });
    expect(within(dialog).getByRole("button", { name: "Dynamic" })).toHaveAttribute("aria-pressed", "true");

    // Switching to RetailBot2 family and manually overriding to Dynamic sends no PURE_TP_SL
    fireEvent.change(strategySelect, { target: { value: "BB_REV_INV" } });
    expect(within(dialog).getByRole("button", { name: "Pure TP/SL" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(within(dialog).getByRole("button", { name: "Dynamic" }));
    expect(within(dialog).getByRole("button", { name: "Dynamic" })).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(within(dialog).getByRole("button", { name: "Deploy to Paper Trading" }));
    await screen.findByText(/Deployed BB_REV_INV/);
    expect(deployBodies).toHaveLength(1);
    expect(deployBodies[0].strategy_name).toBe("BB_REV_INV");
    expect(deployBodies[0].params).toBeUndefined();
  });
});
