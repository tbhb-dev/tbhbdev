// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { afterEach, describe, expect, it, vi } from "vitest";
import { createBffClient, getMe, getVersion } from "./index.ts";

describe("createBffClient", () => {
  it("types a call to the web version path", async () => {
    const requested: string[] = [];
    const client = createBffClient({
      baseUrl: "https://app.example",
      fetch: (request) => {
        requested.push(new URL(request.url).pathname);
        return Promise.resolve(Response.json({ version: "1.2.3", apiVersion: "4.5.6" }));
      },
    });

    const { data, error } = await client.GET("/api/v1/version");

    expect(requested).toEqual(["/api/v1/version"]);
    expect(error).toBeUndefined();
    expect(data?.version).toBe("1.2.3");
    expect(data?.apiVersion).toBe("4.5.6");
  });

  it("calls the session path", async () => {
    const client = createBffClient({
      baseUrl: "https://app.example",
      fetch: () => Promise.resolve(new Response(null, { status: 401 })),
    });

    const { response } = await client.GET("/api/v1/me");

    expect(response.status).toBe(401);
  });
});

describe("browser adapter", () => {
  const origin = "https://app.example";
  const version = { version: "1.2.3", apiVersion: "4.5.6" };

  function mockFetch() {
    const fetch = vi.fn<(request: Request) => Promise<Response>>();
    vi.stubGlobal("location", { origin });
    vi.stubGlobal("fetch", fetch);
    return fetch;
  }

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("reads both typed resources from the same origin", async () => {
    const me = { id: "u1", login: "octocat" };
    const fetch = mockFetch()
      .mockResolvedValueOnce(Response.json(version))
      .mockResolvedValueOnce(Response.json(me));
    const { signal } = new AbortController();

    expect(await getVersion(signal)).toEqual({ kind: "ok", data: version });
    expect(await getMe(signal)).toEqual({ kind: "ok", data: me });
    expect(fetch.mock.calls.map(([request]) => request.url)).toEqual([
      `${origin}/api/v1/version`,
      `${origin}/api/v1/me`,
    ]);
    for (const [request] of fetch.mock.calls) {
      expect(request.method).toBe("GET");
      expect(request.credentials).toBe("same-origin");
      expect(request.mode).toBe("same-origin");
    }
  });

  it.each([
    [401, "unauthenticated", getMe],
    [403, "forbidden", getMe],
    [409, "conflict", getMe],
    [500, "http-error", getMe],
    [502, "unavailable", getVersion],
  ] as const)(
    "classifies HTTP %i without exposing or retrying its body",
    async (status, kind, get) => {
      const fetch = mockFetch().mockResolvedValueOnce(
        new Response("{legacy error text", {
          status,
          headers: { "Retry-After": "0" },
        }),
      );

      expect(await get(new AbortController().signal)).toEqual({ kind, status });
      expect(fetch).toHaveBeenCalledTimes(1);
    },
  );

  it.each([new Response("invalid JSON"), Response.json({ login: 3 })])(
    "classifies a malformed success response",
    async (response) => {
      mockFetch().mockResolvedValueOnce(response);
      expect(await getMe(new AbortController().signal)).toEqual({
        kind: "invalid-response",
      });
    },
  );

  it.each(["timeout", "cancelled"])("classifies %s during a request", async (kind) => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "performance"] });
    const controller = new AbortController();
    const fetch = mockFetch().mockImplementation(({ signal }) =>
      new Promise((_, reject) => {
        signal.addEventListener("abort", () => {
          reject(new Error("Request aborted"));
        }, { once: true });
      }),
    );
    const result = getMe(controller.signal);

    if (kind === "timeout") {
      await vi.advanceTimersByTimeAsync(5000);
      expect(await getVersion(controller.signal)).toEqual({ kind: "timeout" });
    } else controller.abort(new Error("Navigation cancelled"));

    expect(await result).toEqual({ kind });
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it.each(["1", "Thu, 01 Jan 2026 00:00:01 GMT"])(
    "waits for Retry-After %s before retrying a GET",
    async (retryAfter) => {
      vi.useFakeTimers();
      vi.setSystemTime(new Date("2026-01-01T00:00:00Z"));
      const fetch = mockFetch()
        .mockResolvedValueOnce(new Response(null, {
          status: 503,
          headers: { "Retry-After": retryAfter },
        }))
        .mockResolvedValueOnce(Response.json(version));
      const result = getVersion(new AbortController().signal);

      await vi.advanceTimersByTimeAsync(999);
      expect(fetch).toHaveBeenCalledTimes(1);
      await vi.advanceTimersByTimeAsync(1);
      expect(await result).toEqual({ kind: "ok", data: version });
      expect(fetch).toHaveBeenCalledTimes(2);
    },
  );

  it("allows one retry across calls in a refresh with a malformed Retry-After", async () => {
    const fetch = mockFetch().mockImplementation(() =>
      Promise.resolve(new Response(null, {
        status: 503,
        headers: { "Retry-After": "invalid" },
      })),
    );
    const { signal } = new AbortController();

    const results = await Promise.all([getVersion(signal), getMe(signal)]);
    expect(results).toEqual([
      { kind: "unavailable", status: 503 },
      { kind: "unavailable", status: 503 },
    ]);
    expect(fetch).toHaveBeenCalledTimes(3);
  });

  it("classifies a network failure", async () => {
    const fetch = mockFetch().mockRejectedValueOnce(new TypeError("Offline"));
    expect(await getMe(new AbortController().signal)).toEqual({ kind: "network-error" });
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("returns the rate limit when Retry-After exceeds the refresh deadline", async () => {
    const fetch = mockFetch().mockResolvedValueOnce(
      new Response(null, { status: 429, headers: { "Retry-After": "6" } }),
    );
    expect(await getMe(new AbortController().signal)).toEqual({
      kind: "rate-limited",
      status: 429,
    });
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("cancels a scheduled retry when the refresh is aborted", async () => {
    vi.useFakeTimers();
    const controller = new AbortController();
    const fetch = mockFetch().mockResolvedValueOnce(
      new Response(null, { status: 503, headers: { "Retry-After": "1" } }),
    );
    const result = getVersion(controller.signal);
    await vi.advanceTimersByTimeAsync(100);
    controller.abort();

    expect(await result).toEqual({ kind: "cancelled" });
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});
