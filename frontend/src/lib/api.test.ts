import { afterEach, describe, expect, it, vi } from "vitest";
import { assertApiPath, getJson, postJson, apiRequest } from "./api";

describe("read-only same-origin API transport", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("accepts only API-relative same-origin paths", () => {
    expect(() => assertApiPath("/api/health")).not.toThrow();
    for (const path of ["https://example.com/api/health", "//example.com/api/health", "/static/app.js", "/api\\health", "/api/../static/app.js", "/api/%2e%2e/static/app.js", "/api/%2E./static/app.js", "javascript:alert(1)"]) {
      expect(() => assertApiPath(path)).toThrow(TypeError);
    }
  });

  it("uses GET, same-origin credentials, and an explicit JSON accept header", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response('{"status":"ok"}', {
      status: 200,
      headers: { "content-type": "application/json" },
    }));
    window.localStorage.setItem("token", "test-session-token");
    vi.stubGlobal("fetch", fetchMock);

    await expect(getJson<{ status: string }>("/api/health")).resolves.toEqual({ status: "ok" });
    expect(fetchMock).toHaveBeenCalledWith("/api/health", expect.objectContaining({
      method: "GET",
      credentials: "same-origin",
      headers: { Accept: "application/json", Authorization: "Bearer test-session-token" },
    }));
  });

  it("surfaces HTTP failures without leaking non-json response bodies", async () => {
    window.localStorage.removeItem("token");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("secret server detail", { status: 403 })));
    await expect(getJson("/api/health")).rejects.toMatchObject({
      name: "ApiError", status: 403, code: "http",
    });
    await expect(getJson("/api/health")).rejects.not.toThrow("secret server detail");
  });

  it("surfaces FastAPI detail errors when formatted as JSON", async () => {
    window.localStorage.removeItem("token");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ detail: "Specific domain failure" }),
      { status: 400, headers: { "content-type": "application/json" } }
    )));
    await expect(getJson("/api/health")).rejects.toThrow("Specific domain failure");
  });

  it("surfaces FastAPI validation array errors when formatted as JSON", async () => {
    window.localStorage.removeItem("token");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ detail: [{ msg: "field required" }, { msg: "must be positive" }] }),
      { status: 422, headers: { "content-type": "application/json" } }
    )));
    await expect(getJson("/api/health")).rejects.toThrow("field required; must be positive");
  });

  it("clears expired tokens and dispatches a session-expired event for protected API reads", async () => {
    window.localStorage.setItem("token", "expired-session-token");
    const listener = vi.fn();
    window.addEventListener("signal-bot:session-expired", listener);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: "Not authenticated" }), { status: 401 })));

    await expect(getJson("/api/paper/positions")).rejects.toMatchObject({ status: 401, code: "http" });

    expect(window.localStorage.getItem("token")).toBeNull();
    expect(listener).toHaveBeenCalledTimes(1);
    window.removeEventListener("signal-bot:session-expired", listener);
  });

  it("rejects HTML and malformed JSON responses", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response("<html></html>", { status: 200, headers: { "content-type": "text/html" } }))
      .mockResolvedValueOnce(new Response("{", { status: 200, headers: { "content-type": "application/json" } })));
    await expect(getJson("/api/health")).rejects.toMatchObject({ code: "invalid-content-type" });
    await expect(getJson("/api/health")).rejects.toMatchObject({ code: "invalid-json" });
  });

  it("posts typed JSON across validated same-origin API paths", async () => {
    const fetchMock = vi.fn().mockImplementation(() => new Response('{"status":"saved"}', {
      status: 200,
      headers: { "content-type": "application/json" },
    }));
    window.localStorage.setItem("token", "test-session-token");
    vi.stubGlobal("fetch", fetchMock);
    await expect(postJson<{ status: string }, { symbol: string }>(
      "/api/ml/generator/run-experiment",
      { symbol: "BTCUSDT" },
    )).resolves.toEqual({ status: "saved" });
    expect(fetchMock).toHaveBeenCalledWith("/api/ml/generator/run-experiment", expect.objectContaining({
      method: "POST",
      credentials: "same-origin",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        Authorization: "Bearer test-session-token",
      },
      body: JSON.stringify({ symbol: "BTCUSDT" }),
    }));
    await expect(postJson("/api/../static/app.js", {})).rejects.toThrow(TypeError);
    await expect(postJson<{ status: string }>("/api/paper/deploy", { symbol: "ETHUSDT" })).resolves.toEqual({ status: "saved" });
  });

  it("supports apiRequest with PUT, PATCH, and DELETE methods", async () => {
    const fetchMock = vi.fn().mockImplementation(() => new Response('{"result":"ok"}', {
      status: 200,
      headers: { "content-type": "application/json" },
    }));
    window.localStorage.setItem("token", "test-session-token");
    vi.stubGlobal("fetch", fetchMock);

    await apiRequest("/api/paper/configs/1", { method: "PATCH", json: { allocated_capital: 5000 } });
    expect(fetchMock).toHaveBeenLastCalledWith("/api/paper/configs/1", expect.objectContaining({
      method: "PATCH",
      body: JSON.stringify({ allocated_capital: 5000 }),
    }));

    await apiRequest("/api/paper/configs/1", { method: "DELETE" });
    expect(fetchMock).toHaveBeenLastCalledWith("/api/paper/configs/1", expect.objectContaining({
      method: "DELETE",
    }));
  });

  it("clears an expired session on a protected JSON POST", async () => {
    window.localStorage.setItem("token", "expired-session-token");
    const listener = vi.fn();
    window.addEventListener("signal-bot:session-expired", listener);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ detail: "Not authenticated" }), { status: 401 },
    )));

    await expect(postJson<{ status: string }, Record<string, never>>("/api/ml/generator/run-experiment", {})).rejects.toMatchObject({
      status: 401,
      code: "http",
    });
    expect(window.localStorage.getItem("token")).toBeNull();
    expect(listener).toHaveBeenCalledTimes(1);
    window.removeEventListener("signal-bot:session-expired", listener);
  });
});

describe("apiRequest JSON content type", () => {
  afterEach(() => vi.unstubAllGlobals());
  const ok = () => new Response('{"ok":true}', { status: 200, headers: { "content-type": "application/json" } });

  it("sets Content-Type for the json option", async () => {
    const fetchMock = vi.fn().mockResolvedValue(ok());
    vi.stubGlobal("fetch", fetchMock);
    await apiRequest("/api/telegram/config", { method: "PUT", json: { chat_id: "1" } });
    const init = fetchMock.mock.calls[0][1];
    expect(init.headers["Content-Type"]).toBe("application/json");
    expect(init.body).toBe('{"chat_id":"1"}');
  });

  it("defaults a bare string body to JSON instead of text/plain (FastAPI 422)", async () => {
    const fetchMock = vi.fn().mockResolvedValue(ok());
    vi.stubGlobal("fetch", fetchMock);
    await apiRequest("/api/telegram/config", { method: "PUT", body: JSON.stringify({ chat_id: "1" }) });
    expect(fetchMock.mock.calls[0][1].headers["Content-Type"]).toBe("application/json");
  });

  it("never overrides an explicit Content-Type, in any header casing", async () => {
    const fetchMock = vi.fn().mockResolvedValue(ok());
    vi.stubGlobal("fetch", fetchMock);
    await apiRequest("/api/x", { method: "POST", body: "a=b", headers: { "content-type": "application/x-www-form-urlencoded" } });
    const headers = fetchMock.mock.calls[0][1].headers;
    expect(headers["content-type"]).toBe("application/x-www-form-urlencoded");
    expect(headers["Content-Type"]).toBeUndefined();
  });

  it("adds no Content-Type to bodyless requests", async () => {
    const fetchMock = vi.fn().mockResolvedValue(ok());
    vi.stubGlobal("fetch", fetchMock);
    await apiRequest("/api/x", { method: "DELETE" });
    expect(fetchMock.mock.calls[0][1].headers["Content-Type"]).toBeUndefined();
  });
});
