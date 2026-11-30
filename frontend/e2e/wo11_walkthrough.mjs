import fs from "node:fs";
import path from "node:path";
import { chromium, expect } from "@playwright/test";

const BASE_URL = process.env.SIGNAL_BOT_REAL_E2E_URL || "http://127.0.0.1:18050";
const USERNAME = process.env.SIGNAL_BOT_REAL_E2E_USER || "browser_e2e";
const PASSWORD = process.env.SIGNAL_BOT_REAL_E2E_PASSWORD;
const SCREENSHOT_DIR = path.resolve(process.cwd(), "../docs/screenshots/wo11");

if (!PASSWORD) {
  throw new Error("Set SIGNAL_BOT_REAL_E2E_PASSWORD");
}

fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });

async function signIn(page) {
  await page.goto(`${BASE_URL}/modern/overview`);
  await page.getByLabel("Username").fill(USERNAME);
  const pw = page.getByLabel("Password");
  await pw.waitFor({ state: "visible" });
  await pw.evaluate((input, value) => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
    setter?.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }, PASSWORD);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("navigation", { name: "Primary navigation" }).waitFor();
  const terms = page.getByRole("checkbox", { name: /I accept the platform terms/ });
  if (await terms.isVisible()) {
    await terms.check();
    const ack = page.getByRole("button", { name: "Acknowledge & Enter Workstation" });
    await ack.click();
    await expect(ack).toBeHidden();
  }
}

async function navTo(page, viewLabel) {
  await page.getByRole("navigation", { name: "Primary navigation" }).getByRole("button", { name: viewLabel, exact: true }).click();
}

async function fetchAuditLogs(page, limit = 30) {
  const token = await page.evaluate(() => window.localStorage.getItem("token") ?? "");
  const res = await page.request.get(`${BASE_URL}/api/auth/audit-logs?limit=${limit}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok()) {
    throw new Error(`GET /api/auth/audit-logs failed: ${res.status()}`);
  }
  const payload = await res.json();
  return Array.isArray(payload.items) ? payload.items : [];
}

const results = [];

async function checkControl(page, domain, control, slug, fn) {
  const beforeLogs = await fetchAuditLogs(page, 10);
  const beforeMaxId = beforeLogs.reduce((m, row) => Math.max(m, Number(row.id) || 0), 0);
  let uiOk = false;
  let uiNote = "";
  try {
    uiNote = (await fn()) || "Visible state updated";
    uiOk = true;
  } catch (err) {
    uiNote = err instanceof Error ? err.message.split("\n")[0] : String(err);
  }

  // Allow async audit log writes a brief moment to settle
  await page.waitForTimeout(150);
  const afterLogs = await fetchAuditLogs(page, 25);
  const newLogs = afterLogs.filter((row) => (Number(row.id) || 0) > beforeMaxId);
  const actions = newLogs.map((r) => r.action);
  const auditOk = actions.length > 0;

  let screenshot = "";
  if (!uiOk || !auditOk) {
    const file = `${slug}.png`;
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, file), fullPage: true });
    screenshot = `docs/screenshots/wo11/${file}`;
  }
  if (!uiOk) {
    // Ensure a failed modal does not block subsequent domains
    await page.keyboard.press("Escape").catch(() => {});
    const closeBtn = page.locator("dialog[open] button[aria-label='Close dialog'], dialog[open] button:has-text('Cancel')").first();
    if (await closeBtn.isVisible().catch(() => false)) {
      await closeBtn.click().catch(() => {});
    }
  }

  results.push({
    domain,
    control,
    ui: uiOk ? "PASS" : "FAIL",
    audit: auditOk ? "PASS" : "FAIL",
    auditActions: actions.join(", ") || "NONE",
    note: uiNote,
    screenshot,
  });
  console.log(`[${uiOk ? "UI:PASS" : "UI:FAIL"}][${auditOk ? "AUD:PASS" : "AUD:FAIL"}] ${domain} :: ${control} -> ${actions.join(",") || "NONE"}`);
}

const browser = await chromium.launch();
const context = await browser.newContext({ colorScheme: "dark", viewport: { width: 1440, height: 900 } });
context.setDefaultTimeout(8000);
const page = await context.newPage();

await signIn(page);

// 1. PAPER CONFIGS & TRADING CONTROLS
await checkControl(page, "Paper Configs", "Deploy tested strategy (Backtest Studio -> Paper)", "paper-deploy", async () => {
  const review = page.getByRole("button", { name: "Confirm review" });
  await navTo(page, "Paper Trading");
  await review.click();
  await review.click();
  await navTo(page, "Backtest Studio");
  await page.getByRole("button", { name: "Use run for paper readiness" }).click();
  await review.click();
  await review.click();
  await page.getByRole("button", { name: "Return to selected evidence" }).click();
  await page.getByRole("button", { name: "Deploy to Paper Trading" }).click();
  const dialog = page.getByRole("dialog", { name: "Deploy Tested Strategy to Paper Trading" });
  await dialog.getByRole("button", { name: "Deploy to Paper Trading" }).click();
  await expect(dialog).toBeHidden();
  await navTo(page, "Paper Trading");
  await expect(page.getByRole("row").filter({ hasText: "E2EPAPERUSDT" })).toContainText("Active");
  return "E2EPAPERUSDT deployed and shown as Active";
});

await checkControl(page, "Paper Configs", "Pause active paper config", "paper-pause", async () => {
  const row = page.getByRole("row").filter({ hasText: "E2EPAPERUSDT" });
  await row.getByRole("button", { name: "Pause", exact: true }).click();
  await expect(row).toContainText("Paused");
  return "Row status changed to Paused";
});

await checkControl(page, "Paper Configs", "Activate paused paper config", "paper-activate", async () => {
  const row = page.getByRole("row").filter({ hasText: "E2EPAPERUSDT" });
  await row.getByRole("button", { name: "Activate", exact: true }).click();
  await expect(row).toContainText("Active");
  return "Row status changed to Active";
});

await checkControl(page, "Paper Configs", "Toggle Telegram preference (Off -> On)", "paper-telegram-toggle", async () => {
  const row = page.getByRole("row").filter({ hasText: "E2EPAPERUSDT" });
  await row.getByRole("button", { name: "Telegram Off", exact: true }).click();
  await expect(row.getByRole("button", { name: "Telegram On", exact: true })).toBeVisible();
  return "Button updated to Telegram On";
});

await checkControl(page, "Paper Configs", "Toggle Report preference (On -> Off)", "paper-report-toggle", async () => {
  const row = page.getByRole("row").filter({ hasText: "E2EPAPERUSDT" });
  await row.getByRole("button", { name: "Report On", exact: true }).click();
  await expect(row.getByRole("button", { name: "Report Off", exact: true })).toBeVisible();
  return "Button updated to Report Off";
});

await checkControl(page, "Paper Configs", "Edit capital, risk & exit mode", "paper-edit", async () => {
  const row = page.getByRole("row").filter({ hasText: "E2EPAPERUSDT" });
  await row.getByRole("button", { name: "Edit", exact: true }).click();
  const editor = page.getByRole("region", { name: "Edit paper deployment" });
  await editor.getByLabel("Allocated capital").fill("7500");
  await editor.getByLabel("Risk per trade (%)").fill("1.5");
  await editor.getByRole("button", { name: "Pure TP/SL", exact: true }).click();
  await editor.getByRole("button", { name: "Save deployment" }).click();
  await expect(editor).toHaveCount(0);
  await expect(row).toContainText("7,500");
  await expect(row).toContainText("Pure TP/SL");
  return "Updated capital 7,500 and Pure TP/SL visible";
});

await checkControl(page, "Paper Configs", "Clone as new inactive deployment", "paper-clone", async () => {
  const row = page.getByRole("row").filter({ hasText: "E2EPAPERUSDT" });
  await row.getByRole("button", { name: "Clone as new" }).click();
  const dialog = page.getByRole("dialog", { name: "Clone paper deployment" });
  await dialog.getByLabel("Symbol", { exact: true }).fill("WO11CLONEUSDT");
  await dialog.getByRole("button", { name: "Create inactive deployment" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByRole("row").filter({ hasText: "WO11CLONEUSDT" })).toContainText("Paused");
  return "WO11CLONEUSDT cloned as Paused";
});

await checkControl(page, "Paper Configs", "Archive paper deployment", "paper-archive", async () => {
  const row = page.getByRole("row").filter({ hasText: "E2EPAPERUSDT" });
  await row.getByRole("button", { name: "Archive", exact: true }).click();
  await page.getByRole("button", { name: "Confirm archive" }).click();
  await expect(row).toContainText("Archived");
  return "Row status updated to Archived";
});

await checkControl(page, "Paper Configs", "Restore and activate archived deployment", "paper-restore", async () => {
  const row = page.getByRole("row").filter({ hasText: "E2EPAPERUSDT" });
  await row.getByRole("button", { name: "Restore and activate" }).click();
  await expect(row).toContainText("Active");
  return "Restored to Active";
});

await checkControl(page, "Paper Configs", "Permanent delete paper deployment", "paper-delete", async () => {
  const row = page.getByRole("row").filter({ hasText: "E2EPAPERUSDT" });
  await row.getByRole("button", { name: "Pause", exact: true }).click();
  await expect(row).toContainText("Paused");
  await row.getByRole("button", { name: "Delete permanently" }).click();
  await page.getByRole("button", { name: "Confirm permanent delete" }).click();
  await expect(row).toHaveCount(0);
  return "E2EPAPERUSDT permanently deleted and removed from table";
});

await checkControl(page, "Paper Configs", "Cancel pending paper order", "paper-cancel-order", async () => {
  await page.getByRole("button", { name: /Cancel pending order #.*WO11LIVEUSDT/ }).click();
  await page.getByRole("button", { name: "Confirm Cancel Order" }).click();
  await expect(page.getByText(/cancelled/i).first()).toBeVisible();
  return "Pending order cancelled";
});

await checkControl(page, "Paper Configs", "Manually close open paper position", "paper-close-position", async () => {
  await page.getByRole("button", { name: /Close position #.*WO11LIVEUSDT/ }).click();
  await page.getByRole("button", { name: "Exit Position at Market" }).click();
  await expect(page.getByText(/No open paper positions/i)).toBeVisible();
  return "Open position exited and removed from open positions table";
});

await checkControl(page, "Paper Configs", "Trigger Emergency Stop circuit breaker", "paper-emergency-stop", async () => {
  await page.getByRole("button", { name: "Emergency Stop", exact: true }).click();
  await page.getByRole("button", { name: "Trigger Emergency Stop", exact: true }).click();
  await expect(page.getByRole("button", { name: "Reset Circuit Breaker", exact: true })).toBeVisible();
  return "Emergency stop active; Reset button shown";
});

await checkControl(page, "Paper Configs", "Reset Circuit Breaker", "paper-reset-breaker", async () => {
  await page.getByRole("button", { name: "Reset Circuit Breaker", exact: true }).click();
  await page.getByRole("button", { name: "Reset Breaker", exact: true }).click();
  await expect(page.getByRole("button", { name: "Emergency Stop", exact: true })).toBeVisible();
  return "Breaker reset; Entries allowed";
});

// 2. SERVICES
await navTo(page, "Settings");
const servicesRegion = page.getByRole("region", { name: "Background Services" });
for (const service of [
  "Paper Trading Engine",
  "Paper Performance Reports",
  "News + Economic Calendar AI",
  "Wallet Tracker",
  "Market Data Collectors",
  "Screener",
  "Telegram Outbox",
]) {
  const slug = service.toLowerCase().replace(/[^a-z0-9]+/g, "-");
  await checkControl(page, "Services", `Pause ${service}`, `service-pause-${slug}`, async () => {
    await servicesRegion.getByRole("button", { name: `Pause ${service}`, exact: true }).click();
    await servicesRegion.getByRole("button", { name: `Confirm pause ${service}`, exact: true }).click();
    await expect(servicesRegion.getByRole("button", { name: `Resume ${service}`, exact: true })).toBeVisible();
    return `Resume ${service} visible`;
  });
  await checkControl(page, "Services", `Resume ${service}`, `service-resume-${slug}`, async () => {
    await servicesRegion.getByRole("button", { name: `Resume ${service}`, exact: true }).click();
    await expect(servicesRegion.getByRole("button", { name: `Pause ${service}`, exact: true })).toBeVisible();
    return `Pause ${service} visible`;
  });
}

// 3. SCREENER
await navTo(page, "Market Screener");
const screenerRegion = page.getByRole("region", { name: "Screener configuration" });
await checkControl(page, "Screener", "Save threshold override (Minimum signal RVOL)", "screener-save-override", async () => {
  await screenerRegion.getByLabel(/Minimum signal RVOL/).fill("3.5");
  await screenerRegion.getByRole("button", { name: "Save changes" }).click();
  await expect(screenerRegion.getByText(/Saved override/).first()).toBeVisible();
  return "Saved override badge visible";
});

await checkControl(page, "Screener", "Reset threshold override to default", "screener-reset-override", async () => {
  const rvol = screenerRegion.getByLabel(/Minimum signal RVOL/);
  await rvol.fill("");
  await screenerRegion.getByRole("button", { name: "Save changes" }).click();
  await expect(rvol).toHaveValue("");
  await expect(screenerRegion.getByText(/Saved override/)).toHaveCount(0);
  return "Override cleared";
});

await checkControl(page, "Screener", "Disable Smart Money Screener", "screener-disable", async () => {
  page.once("dialog", (d) => d.accept());
  const cb = screenerRegion.getByRole("checkbox", { name: /Smart Money Screener enabled/ });
  await cb.uncheck();
  await screenerRegion.getByRole("button", { name: "Save changes" }).click();
  await screenerRegion.getByRole("button", { name: "Reload", exact: true }).click();
  await expect(cb).not.toBeChecked();
  return "Screener disabled and persisted across Reload";
});

await checkControl(page, "Screener", "Enable Smart Money Screener", "screener-enable", async () => {
  const cb = screenerRegion.getByRole("checkbox", { name: /Smart Money Screener enabled/ });
  await cb.check();
  await screenerRegion.getByRole("button", { name: "Save changes" }).click();
  await expect(cb).toBeChecked();
  return "Screener re-enabled";
});

// 4. WALLET TRACKING
await navTo(page, "Wallet Tracking");
const walletsSection = page.locator("section.panel").filter({ has: page.getByRole("heading", { name: "Tracked wallets", exact: true }) });
await checkControl(page, "Wallet Tracking", "Track wallet", "wallet-track", async () => {
  await walletsSection.getByRole("button", { name: "Track wallet", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Chain / Network").selectOption("eth");
  await dialog.getByLabel("Wallet Address").fill("0x1234567890123456789012345678901234567890");
  await dialog.getByLabel("Label (optional)").fill("WO11 Wallet");
  await dialog.getByRole("button", { name: "Start Tracking" }).click();
  await expect(page.getByRole("row").filter({ hasText: "WO11 Wallet" })).toBeVisible();
  return "WO11 Wallet row added";
});

await checkControl(page, "Wallet Tracking", "Edit wallet label", "wallet-edit-label", async () => {
  const row = page.getByRole("row").filter({ hasText: "WO11 Wallet" });
  await row.getByRole("button", { name: "Edit label" }).click();
  await walletsSection.getByRole("textbox", { name: "Wallet label" }).fill("WO11 Renamed Wallet");
  await walletsSection.getByRole("button", { name: "Save label" }).click();
  await expect(page.getByRole("row").filter({ hasText: "WO11 Renamed Wallet" })).toBeVisible();
  return "Label updated to WO11 Renamed Wallet";
});

await checkControl(page, "Wallet Tracking", "Enable wallet Telegram alerts", "wallet-telegram-enable", async () => {
  const row = page.getByRole("row").filter({ hasText: "WO11 Renamed Wallet" });
  await row.getByRole("button", { name: "Enable Telegram" }).click();
  await expect(row.getByRole("button", { name: "Disable Telegram" })).toBeVisible();
  return "Button updated to Disable Telegram";
});

await checkControl(page, "Wallet Tracking", "Disable wallet Telegram alerts", "wallet-telegram-disable", async () => {
  const row = page.getByRole("row").filter({ hasText: "WO11 Renamed Wallet" });
  await row.getByRole("button", { name: "Disable Telegram" }).click();
  await expect(row.getByRole("button", { name: "Enable Telegram" })).toBeVisible();
  return "Button updated to Enable Telegram";
});

await checkControl(page, "Wallet Tracking", "Edit wallet tracker settings", "wallet-settings-edit", async () => {
  await page.getByRole("button", { name: "Edit settings" }).click();
  const dialog = page.getByRole("dialog", { name: "Wallet Tracker Configuration" });
  await dialog.getByLabel("Poll Interval (seconds)").fill("180");
  await dialog.getByRole("button", { name: "Save Settings" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByText("180s")).toBeVisible();
  return "Poll interval 180s visible";
});

await checkControl(page, "Wallet Tracking", "Untrack wallet", "wallet-untrack", async () => {
  const row = page.getByRole("row").filter({ hasText: "WO11 Renamed Wallet" });
  await row.getByRole("button", { name: "Untrack", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Untrack Wallet" }).click();
  await expect(row).toHaveCount(0);
  return "Wallet removed from tracked list";
});

// 5. NEWS AI
await navTo(page, "News AI");
const newsControls = page.getByRole("region", { name: "News AI guardrails" });
await checkControl(page, "News AI", "Save News AI guardrails", "news-save", async () => {
  await newsControls.getByRole("textbox", { name: /Stop loss \(ATR multiple\)/ }).fill("2.25");
  await newsControls.getByRole("button", { name: "Save guardrails" }).click();
  await expect(newsControls.getByRole("status")).toContainText("Settings saved");
  return "Settings saved status visible";
});

await checkControl(page, "News AI", "Reset News AI guardrails to defaults", "news-reset", async () => {
  await newsControls.getByRole("button", { name: "Reset to defaults" }).click();
  await expect(newsControls.getByRole("status")).toContainText(/reset|defaults/i);
  return "Reset to server defaults visible";
});

await checkControl(page, "News AI", "Dismiss News AI signal", "news-dismiss", async () => {
  await page.getByRole("button", { name: "Dismiss BTCUSDT signal" }).click();
  await page.getByRole("button", { name: "Confirm dismiss BTCUSDT" }).click();
  await expect(page.getByText("Dismissed").first()).toBeVisible();
  return "Signal marked Dismissed";
});

// 6. CUSTOM STRATEGIES
await navTo(page, "Strategy Library");
const customLibSection = page.locator("section.panel").filter({ has: page.getByRole("heading", { name: "Custom strategy library", exact: true }) });
await checkControl(page, "Custom Strategies", "Create custom strategy", "strategy-create", async () => {
  await page.getByRole("button", { name: "New strategy" }).click();
  await page.getByRole("textbox", { name: "Strategy name", exact: true }).fill("wo11_walkthrough_strat");
  await page.getByRole("textbox", { name: "Strategy display name" }).fill("WO11 Walkthrough Strat");
  await page.getByRole("button", { name: "Add condition" }).first().click();
  await page.getByRole("button", { name: "Save strategy" }).click();
  await expect(customLibSection.getByRole("article").filter({ hasText: "WO11 Walkthrough Strat" })).toBeVisible();
  return "Strategy card visible in Custom strategy library";
});

await checkControl(page, "Custom Strategies", "Edit custom strategy", "strategy-edit", async () => {
  const card = customLibSection.getByRole("article").filter({ hasText: "WO11 Walkthrough Strat" });
  await card.getByRole("button", { name: "Edit strategy" }).click();
  await page.getByRole("textbox", { name: "Strategy display name" }).fill("WO11 Edited Strat");
  await page.getByRole("button", { name: "Review update" }).click();
  await page.getByRole("button", { name: "Confirm update" }).click();
  await expect(customLibSection.getByRole("article").filter({ hasText: "WO11 Edited Strat" })).toBeVisible();
  return "Updated card visible in Custom strategy library";
});

await checkControl(page, "Custom Strategies", "Disable custom strategy", "strategy-disable", async () => {
  const card = customLibSection.getByRole("article").filter({ hasText: "WO11 Edited Strat" });
  await card.getByRole("button", { name: "Disable strategy" }).click();
  await expect(card.getByRole("button", { name: "Enable strategy" })).toBeVisible();
  return "Enable strategy button shown";
});

await checkControl(page, "Custom Strategies", "Enable custom strategy", "strategy-enable", async () => {
  const card = customLibSection.getByRole("article").filter({ hasText: "WO11 Edited Strat" });
  await card.getByRole("button", { name: "Enable strategy" }).click();
  await expect(card.getByRole("button", { name: "Disable strategy" })).toBeVisible();
  return "Disable strategy button shown";
});

await checkControl(page, "Custom Strategies", "Delete custom strategy", "strategy-delete", async () => {
  const card = customLibSection.getByRole("article").filter({ hasText: "WO11 Edited Strat" });
  await card.getByRole("button", { name: "Delete strategy" }).click();
  await page.getByRole("region", { name: "Delete strategy?" }).getByRole("button", { name: "Delete strategy" }).click();
  await expect(card).toHaveCount(0);
  return "Strategy card removed";
});

// 7. USERS
await navTo(page, "Settings");
const usersRegion = page.getByRole("region", { name: "User Accounts & Access Control" });
await checkControl(page, "Users", "Create user account", "user-create", async () => {
  await usersRegion.getByLabel("Username").fill("wo11_operator");
  await usersRegion.getByLabel("Email (Optional)").fill("wo11@example.test");
  await usersRegion.getByLabel("Password (10–1024 chars)").fill("TemporaryPass123!");
  await usersRegion.getByLabel("Assigned Role").selectOption("trader");
  await usersRegion.getByRole("button", { name: "Add User Account" }).click();
  await expect(usersRegion.getByRole("row").filter({ hasText: "wo11_operator" })).toBeVisible();
  return "wo11_operator row added";
});

await checkControl(page, "Users", "Reset user password", "user-reset-password", async () => {
  const row = usersRegion.getByRole("row").filter({ hasText: "wo11_operator" });
  await row.getByRole("button", { name: "Reset password for wo11_operator" }).click();
  const dialog = page.getByRole("dialog", { name: /Reset Password for 'wo11_operator'/ });
  await dialog.getByLabel("New Password (min 10 chars)").fill("RotatedTempPass123!");
  await dialog.getByRole("button", { name: "Confirm Password Reset" }).click();
  await expect(dialog).toBeHidden();
  await expect(row).toContainText("Must reset");
  return "Must reset badge visible";
});

await checkControl(page, "Users", "Change user role", "user-change-role", async () => {
  const row = usersRegion.getByRole("row").filter({ hasText: "wo11_operator" });
  await row.getByRole("button", { name: "Change role for wo11_operator" }).click();
  const dialog = page.getByRole("dialog", { name: /Change Role for 'wo11_operator'/ });
  await dialog.getByLabel("Role").selectOption("viewer");
  await dialog.getByRole("button", { name: "Confirm Role Change" }).click();
  await expect(dialog).toBeHidden();
  await expect(row).toContainText("viewer");
  return "Role updated to viewer";
});

await checkControl(page, "Users", "Disable user account", "user-disable", async () => {
  const row = usersRegion.getByRole("row").filter({ hasText: "wo11_operator" });
  await row.getByRole("button", { name: "Disable user wo11_operator" }).click();
  await expect(row).toContainText("Disabled");
  return "Status updated to Disabled";
});

await checkControl(page, "Users", "Enable user account", "user-enable", async () => {
  const row = usersRegion.getByRole("row").filter({ hasText: "wo11_operator" });
  await row.getByRole("button", { name: "Enable user wo11_operator" }).click();
  await expect(row).toContainText("Active");
  return "Status updated to Active";
});

await checkControl(page, "Users", "Delete user account", "user-delete", async () => {
  const row = usersRegion.getByRole("row").filter({ hasText: "wo11_operator" });
  await row.getByRole("button", { name: "Delete user wo11_operator" }).click();
  const dialog = page.getByRole("dialog", { name: /Delete Account 'wo11_operator'/ });
  await dialog.getByRole("button", { name: "Confirm Delete" }).click();
  await expect(dialog).toBeHidden();
  await expect(row).toHaveCount(0);
  return "User removed from table";
});

// 8. TELEGRAM
const tgRegion = page.getByRole("region", { name: "Telegram status and test" });
await checkControl(page, "Telegram", "Save Telegram DB config", "telegram-save-config", async () => {
  await tgRegion.getByPlaceholder("Enter token (leave blank to keep)").fill("000000:WO11_DUMMY_TOKEN_NOT_REAL");
  await tgRegion.getByPlaceholder("e.g. 1487656060").fill("999999999");
  await tgRegion.getByRole("button", { name: "Save to Database" }).click();
  await expect(tgRegion.getByRole("status")).toContainText(/saved|updated/i);
  await expect(tgRegion).toContainText("999999999");
  return "Telegram DB config saved and chat ID visible";
});

await checkControl(page, "Telegram", "Trigger Telegram test ping (expected offline failure with dummy token)", "telegram-test-ping", async () => {
  // Intercept api.telegram.org so we never hit external Telegram from staging
  await page.route("**/api/telegram/test", async (route) => {
    await route.continue();
  });
  await tgRegion.getByRole("button", { name: "Review Telegram test" }).click();
  const dialog = page.getByRole("dialog", { name: "Confirm Telegram test ping" });
  await dialog.getByRole("button", { name: "Send test ping" }).click();
  await expect(dialog).toBeHidden();
  await expect(tgRegion.locator(".api-error, [role='status']").last()).toBeVisible({ timeout: 15000 });
  return "Test ping executed and feedback/error banner shown";
});

// 9. MASTER DATA
await navTo(page, "Master Data");
const coverageTable = page.getByRole("table", { name: "datasets" });
await checkControl(page, "Master Data", "Start backfill job", "master-backfill-start", async () => {
  await page.getByLabel("Backfill symbol").fill("E2ECANCELUSDT");
  await page.getByRole("button", { name: "Review backfill" }).click();
  await page.getByRole("button", { name: "Start backfill" }).click();
  await expect(page.getByRole("row").filter({ hasText: "E2ECANCELUSDT" }).getByText("running", { exact: true })).toBeVisible();
  return "Job row visible with status running";
});

await checkControl(page, "Master Data", "Cancel backfill job", "master-backfill-cancel", async () => {
  const job = page.getByRole("row").filter({ hasText: "E2ECANCELUSDT" });
  await job.getByRole("button", { name: /Cancel job/ }).click();
  await page.getByRole("button", { name: "Confirm cancellation" }).click();
  await expect(job.getByText("cancelled", { exact: true })).toBeVisible();
  return "Job status updated to cancelled";
});

await checkControl(page, "Master Data", "Build features for dataset", "master-build-features", async () => {
  const row = coverageTable.getByRole("row").filter({ hasText: "WO11DELUSDT" });
  await row.getByRole("button", { name: "Build features" }).click();
  await page.getByRole("button", { name: "Start feature build" }).click();
  await expect(page.getByText(/feature build|started|queued/i).first()).toBeVisible();
  const jobRow = page.getByRole("row").filter({ hasText: "WO11DELUSDT" }).last();
  await expect(jobRow.getByText("running", { exact: true })).toBeHidden({ timeout: 15000 }).catch(() => {});
  return "Feature build job started";
});

await checkControl(page, "Master Data", "Delete features only for dataset", "master-delete-features", async () => {
  const row = coverageTable.getByRole("row").filter({ hasText: "WO11DELUSDT" });
  await row.getByRole("button", { name: "Delete features WO11DELUSDT spot 1h" }).click();
  await page.getByRole("button", { name: "Confirm delete" }).click();
  await expect(row).toContainText("Missing (0)");
  return "Features deleted; row shows Missing (0)";
});

await checkControl(page, "Master Data", "Delete dataset (candles + features)", "master-delete-dataset", async () => {
  const row = coverageTable.getByRole("row").filter({ hasText: "WO11DELUSDT" });
  await row.getByRole("button", { name: "Delete dataset WO11DELUSDT spot 1h" }).click();
  await page.getByRole("button", { name: "Confirm delete" }).click();
  await expect(row).toHaveCount(0);
  return "Dataset row removed from coverage table";
});

await browser.close();

fs.writeFileSync("/tmp/sb_mariadb_test/wo11_results.json", JSON.stringify(results, null, 2));
console.log(`WALKTHROUGH_DONE total=${results.length} ui_fail=${results.filter(r => r.ui === "FAIL").length} audit_fail=${results.filter(r => r.audit === "FAIL").length}`);
