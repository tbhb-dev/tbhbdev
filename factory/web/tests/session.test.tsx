// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";
import { loadSession, SessionPanel } from "../src/session.tsx";

afterEach(() => vi.unstubAllGlobals());

it("reads the login of the signed-in user with the session cookie", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValue(Response.json({ user_id: "u1", login: "octocat" }));
  vi.stubGlobal("fetch", fetch);
  const session = await loadSession();
  expect(fetch).toHaveBeenCalledWith("/api/v1/me", {
    credentials: "same-origin",
  });
  const html = renderToStaticMarkup(<SessionPanel {...session} />);
  expect(html).toContain("octocat");
  expect(html).toContain('<form action="/auth/logout" method="post">');
  expect(html).toContain("Log out");
  expect(html).not.toContain("Log in");
});

it.each([
  new Response(null, { status: 401 }),
  new Response("invalid JSON"),
  ...[null, {}, { login: 3 }].map((body) => Response.json(body)),
])("shows only the log in link without a user", async (response) => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
  const html = renderToStaticMarkup(
    <SessionPanel {...(await loadSession())} />,
  );
  expect(html).toContain('<a href="/auth/login/github">Log in</a>');
  expect(html).not.toContain("Log out");
});

it("shows the log in link when the request fails", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("Offline")));
  const html = renderToStaticMarkup(
    <SessionPanel {...(await loadSession())} />,
  );
  expect(html).toContain("Log in");
});
