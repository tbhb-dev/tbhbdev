// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";
import { loadVersions, VersionPage } from "../src/version.tsx";

const get = vi.hoisted(() => vi.fn());
vi.mock("@tbhb-dev/bff-client", () => ({
  createBffClient: () => ({ GET: get }),
}));

afterEach(() => vi.unstubAllGlobals());

it("renders the web, frontend backend, and API versions", async () => {
  get.mockResolvedValue({
    data: { version: "bff-build", apiVersion: "api-build" },
  });
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(Response.json({ version: "web-build" })),
  );
  const html = renderToStaticMarkup(
    <VersionPage {...(await loadVersions())} />,
  );
  expect(get).toHaveBeenCalledWith("/api/v1/version");
  for (const version of ["web-build", "bff-build", "api-build"]) {
    expect(html).toContain(`<dd>${version}</dd>`);
  }
});

it.each([
  new Response(null, { status: 503 }),
  new Response("invalid JSON"),
  ...[null, 3, {}, { version: 3 }].map((body) => Response.json(body)),
])("renders placeholders when versions are unavailable", async (response) => {
  get.mockRejectedValue(new Error("Offline"));
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
  const html = renderToStaticMarkup(
    <VersionPage {...(await loadVersions())} />,
  );
  expect(html.match(/<dd>Unavailable<\/dd>/g)).toHaveLength(3);
});
