// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { loadLogin, SessionPanel } from "../src/session.tsx";
import { loadVersions } from "../src/version.tsx";

beforeEach(() => {
  vi.stubGlobal("location", { origin: "https://app.example" });
});
afterEach(() => vi.unstubAllGlobals());

it("reads the login with the session cookie", async () => {
  const fetchMock = vi
    .fn<(request: Request) => Promise<Response>>()
    .mockResolvedValue(Response.json({ id: "u1", login: "octocat" }));
  vi.stubGlobal("fetch", fetchMock);
  expect(await loadLogin(new AbortController().signal)).toEqual({
    kind: "signed-in",
    login: "octocat",
  });
  expect(fetchMock.mock.calls[0]?.[0]).toEqual(
    expect.objectContaining({
      url: "https://app.example/api/v1/me",
      credentials: "same-origin",
    }),
  );
});

it("is signed out only when the session is rejected", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(new Response(null, { status: 401 })),
  );
  expect(await loadLogin(new AbortController().signal)).toEqual({
    kind: "signed-out",
  });
});

it.each([
  new Response(null, { status: 403 }),
  new Response(null, { status: 502 }),
  new Response("invalid JSON"),
  ...[null, 3, {}, { login: 3 }].map((body) => Response.json(body)),
])("has an unavailable identity on any other failure", async (response) => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
  expect(await loadLogin(new AbortController().signal)).toEqual({
    kind: "unavailable",
  });
});

it("has an unavailable identity when the request fails", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("Offline")));
  expect(await loadLogin(new AbortController().signal)).toEqual({
    kind: "unavailable",
  });
});

it("links to sign-in only when signed out", () => {
  const html = renderToStaticMarkup(
    <SessionPanel identity={{ kind: "signed-out" }} />,
  );
  expect(html).toContain('<a href="/auth/login/github">Log in</a>');
  expect(html).not.toContain("Log out");
  expect(html).not.toContain("Retry");
});

it("offers a retry and no login or identity during an outage", () => {
  const html = renderToStaticMarkup(
    <SessionPanel identity={{ kind: "unavailable" }} />,
  );
  expect(html).toContain('action="/"');
  expect(html).toContain('<button type="submit">Retry</button>');
  expect(html).not.toContain("Log in");
  expect(html).not.toContain("Log out");
});

it("shows the login and a logout form", () => {
  const html = renderToStaticMarkup(
    <SessionPanel identity={{ kind: "signed-in", login: "octocat" }} />,
  );
  expect(html).toContain("octocat");
  expect(html).toContain('<form action="/auth/logout" method="post">');
  expect(html).toContain('<button type="submit">Log out</button>');
  expect(html).not.toContain("Log in");
});

it("shares one deadline and one retry between the loaders", async () => {
  vi.useFakeTimers();
  try {
    const calls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((request: Request | string) => {
        const url = typeof request === "string" ? request : request.url;
        calls.push(url);
        if (url.endsWith("/version.json")) {
          return Promise.resolve(Response.json({ version: "web" }));
        }
        return Promise.resolve(
          new Response(null, { status: 503, headers: { "Retry-After": "3" } }),
        );
      }),
    );
    const { signal } = new AbortController();
    const done = Promise.all([loadVersions(signal), loadLogin(signal)]);
    await vi.advanceTimersByTimeAsync(3000);
    const [versions, identity] = await done;
    // One retry for the whole refresh: three backend requests, not four.
    expect(calls.filter((url) => url.includes("/api/v1/"))).toHaveLength(3);
    expect(versions.backend).toBeUndefined();
    expect(identity).toEqual({ kind: "unavailable" });
    // The budget is spent: a later call on the same signal makes no request.
    calls.length = 0;
    await vi.advanceTimersByTimeAsync(2000);
    expect(await loadLogin(signal)).toEqual({ kind: "unavailable" });
    expect(calls).toEqual([]);
  } finally {
    vi.useRealTimers();
  }
});
