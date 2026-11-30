import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup, waitFor } from "@testing-library/react";
import { OnboardingWizard } from "./OnboardingWizard";

describe("OnboardingWizard component", () => {
  afterEach(() => {
    cleanup();
  });

  it("renders nothing when isOpen is false", () => {
    const { container } = render(<OnboardingWizard isOpen={false} onComplete={vi.fn()} />);
    expect(container.firstChild).toBeNull();
  });

  it("renders step 1 and supports step navigation", () => {
    const onComplete = vi.fn();
    const onClose = vi.fn();

    render(<OnboardingWizard isOpen={true} onComplete={onComplete} onClose={onClose} />);

    expect(screen.getByText("First-Run Setup & Onboarding")).toBeInTheDocument();
    expect(screen.getByText("1. Secure Administrator Password")).toBeInTheDocument();

    const skipBtn = screen.getByRole("button", { name: "Skip / Already Configured" });
    fireEvent.click(skipBtn);

    expect(screen.getByText("2. Verify Core Engine Health")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Continue to Telegram Setup" }));
    expect(screen.getByText("3. Telegram Alerting (Optional)")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(screen.getByText("4. Deploy First Paper Strategy")).toBeInTheDocument();
  });

  it("calls onClose when close icon is clicked", () => {
    const onClose = vi.fn();
    render(<OnboardingWizard isOpen={true} onComplete={vi.fn()} onClose={onClose} />);

    const closeBtn = screen.getByLabelText("Close onboarding wizard");
    fireEvent.click(closeBtn);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  describe("API calls send JSON (regression: bare string bodies were text/plain -> HTTP 422)", () => {
    const jsonResponse = (body: unknown, status = 200) =>
      new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

    afterEach(() => vi.unstubAllGlobals());

    it("sends the new password as application/json", async () => {
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ ok: true }));
      vi.stubGlobal("fetch", fetchMock);
      render(<OnboardingWizard isOpen={true} onComplete={vi.fn()} onClose={vi.fn()} />);

      fireEvent.change(screen.getByPlaceholderText("New administrator password"), { target: { value: "a-Strong-passw0rd!" } });
      fireEvent.change(screen.getByPlaceholderText("Confirm password"), { target: { value: "a-Strong-passw0rd!" } });
      fireEvent.click(screen.getByRole("button", { name: "Save & Continue" }));

      await waitFor(() => expect(fetchMock).toHaveBeenCalled());
      const [path, init] = fetchMock.mock.calls[0];
      expect(path).toBe("/api/auth/change-password");
      expect(init.headers["Content-Type"]).toBe("application/json");
      expect(JSON.parse(init.body)).toEqual({ old_password: "admin", new_password: "a-Strong-passw0rd!" });
    });

    const goToDeployStep = () => {
      render(<OnboardingWizard isOpen={true} onComplete={onCompleteMock} onClose={vi.fn()} />);
      fireEvent.click(screen.getByRole("button", { name: "Skip / Already Configured" }));
      fireEvent.click(screen.getByRole("button", { name: "Continue to Telegram Setup" }));
      fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    };
    const onCompleteMock = vi.fn();

    it("deploys a registered strategy with the field names the API accepts", async () => {
      onCompleteMock.mockClear();
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ status: "success" }));
      vi.stubGlobal("fetch", fetchMock);
      goToDeployStep();

      fireEvent.click(screen.getByRole("button", { name: "Deploy & Finish" }));
      await waitFor(() => expect(onCompleteMock).toHaveBeenCalledTimes(1));

      const [path, init] = fetchMock.mock.calls[0];
      expect(path).toBe("/api/paper/deploy");
      expect(init.headers["Content-Type"]).toBe("application/json");
      expect(JSON.parse(init.body)).toEqual({
        symbol: "BTCUSDT", market: "futures", timeframe: "1h",
        strategy_name: "volatility_breakout_v1", allocated_capital: 10000,
      });
    });

    it("shows the error and stays on the step when the deploy fails (no silent finish)", async () => {
      onCompleteMock.mockClear();
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Unknown executable paper strategy." }, 400)));
      goToDeployStep();

      fireEvent.click(screen.getByRole("button", { name: "Deploy & Finish" }));
      expect(await screen.findByRole("alert")).toHaveTextContent("Unknown executable paper strategy.");
      expect(onCompleteMock).not.toHaveBeenCalled();
      expect(screen.getByRole("button", { name: "Retry deploy" })).toBeInTheDocument();
    });
  });
});
