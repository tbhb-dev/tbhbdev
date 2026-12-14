// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { loadLogin, SessionPanel } from "../src/session.tsx";

beforeEach(() => {
  vi.stubGlobal("location", { origin: "https://app.example" });
});
afterEach(() => vi.unstubAllGlobals());

it("reads the login with the session cookie", async () => {
  const fetchMock = vi
    .fn<(request: Request) => Promise<Response>>()
    .mockResolvedValue(Response.json({ id: "u1", login: "octocat" }));
  vi.stubGlobal("fetch", fetchMock);
  expect(await loadLogin(new AbortController().signal)).toBe("octocat");
  expect(fetchMock.mock.calls[0]?.[0]).toEqual(
    expect.objectContaining({
      url: "https://app.example/api/v1/me",
      credentials: "same-origin",
    }),
  );
});

it.each([
  new Response(null, { status: 401 }),
  new Response("invalid JSON"),
  ...[null, 3, {}, { login: 3 }].map((body) => Response.json(body)),
])("has no login without a live session", async (response) => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
  expect(await loadLogin(new AbortController().signal)).toBeUndefined();
});

it("has no login when the request fails", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("Offline")));
  expect(await loadLogin(new AbortController().signal)).toBeUndefined();
});

it("links to sign-in without a login", () => {
  const html = renderToStaticMarkup(<SessionPanel login={undefined} />);
  expect(html).toContain('<a href="/auth/login/github">Log in</a>');
  expect(html).not.toContain("Log out");
});

it("shows the login and a logout form", () => {
  const html = renderToStaticMarkup(<SessionPanel login="octocat" />);
  expect(html).toContain("octocat");
  expect(html).toContain('<form action="/auth/logout" method="post">');
  expect(html).toContain('<button type="submit">Log out</button>');
  expect(html).not.toContain("Log in");
});
