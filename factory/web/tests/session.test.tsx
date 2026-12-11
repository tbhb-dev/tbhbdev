// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";
import { loadLogin, SessionPanel } from "../src/session.tsx";

afterEach(() => vi.unstubAllGlobals());

it("reads the login with the session cookie", async () => {
  const fetchMock = vi
    .fn()
    .mockResolvedValue(Response.json({ user_id: "u1", login: "octocat" }));
  vi.stubGlobal("fetch", fetchMock);
  expect(await loadLogin()).toBe("octocat");
  expect(fetchMock).toHaveBeenCalledWith("/api/v1/me", {
    credentials: "same-origin",
  });
});

it.each([
  new Response(null, { status: 401 }),
  new Response("invalid JSON"),
  ...[null, 3, {}, { login: 3 }].map((body) => Response.json(body)),
])("has no login without a live session", async (response) => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
  expect(await loadLogin()).toBeUndefined();
});

it("has no login when the request fails", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("Offline")));
  expect(await loadLogin()).toBeUndefined();
});

it("links to GitHub sign-in without a session", () => {
  const html = renderToStaticMarkup(<SessionPanel login={undefined} />);
  expect(html).toContain('<a href="/auth/login/github">Log in</a>');
  expect(html).not.toContain("Log out");
});

it("shows the login and a logout post with a session", () => {
  const html = renderToStaticMarkup(<SessionPanel login="octocat" />);
  expect(html).toContain("octocat");
  expect(html).toContain('<form action="/auth/logout" method="post">');
  expect(html).toContain('<button type="submit">Log out</button>');
  expect(html).not.toContain("Log in");
});
