// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";
import { loadVersions, VersionPage } from "../src/version.tsx";

const getVersion = vi.hoisted(() => vi.fn());
vi.mock("@tbhb-dev/bff-client", () => ({
  getVersion,
}));

afterEach(() => vi.unstubAllGlobals());

it("renders the web, frontend backend, and API versions", async () => {
  getVersion.mockResolvedValue({
    kind: "ok",
    data: { version: "bff-build", apiVersion: "api-build" },
  });
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(Response.json({ version: "web-build" })),
  );
  const { signal } = new AbortController();
  const html = renderToStaticMarkup(
    <VersionPage {...(await loadVersions(signal))} />,
  );
  expect(getVersion).toHaveBeenCalledWith(signal);
  for (const version of ["web-build", "bff-build", "api-build"]) {
    expect(html).toContain(`<dd>${version}</dd>`);
  }
});

it.each([
  new Response(null, { status: 503 }),
  new Response("invalid JSON"),
  ...[null, 3, {}, { version: 3 }].map((body) => Response.json(body)),
])("renders placeholders when versions are unavailable", async (response) => {
  getVersion.mockResolvedValue({ kind: "network-error" });
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
  const html = renderToStaticMarkup(
    <VersionPage {...(await loadVersions(new AbortController().signal))} />,
  );
  expect(html.match(/<dd>Unavailable<\/dd>/g)).toHaveLength(3);
});

it("keeps the backend versions when the web version request fails", async () => {
  getVersion.mockResolvedValue({
    kind: "ok",
    data: { version: "bff-build", apiVersion: "api-build" },
  });
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("Offline")));
  expect(await loadVersions(new AbortController().signal)).toEqual({
    web: undefined,
    backend: { version: "bff-build", apiVersion: "api-build" },
  });
});
