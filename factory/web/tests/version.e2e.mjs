// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import assert from "node:assert/strict";
import { once } from "node:events";
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { extname, join } from "node:path";
import { pathToFileURL } from "node:url";

const root = process.env.RUNFILES_DIR ?? process.env.TEST_SRCDIR;
const { browsersPath } = await import(
  pathToFileURL(join(root, process.env.BROWSERS_HELPER)).href
);
process.env.PLAYWRIGHT_BROWSERS_PATH = browsersPath(process.env.BROWSERS);
const { chromium } = await import("playwright-core");

const dist = join(root, process.env.WEB_DIST);
const types = {
  ".css": "text/css",
  ".html": "text/html",
  ".js": "text/javascript",
  ".json": "application/json",
};
const server = createServer(async (request, response) => {
  const { pathname } = new URL(request.url, "http://localhost");
  const file = join(dist, pathname === "/" ? "index.html" : pathname);
  try {
    const body = await readFile(file);
    response.writeHead(200, {
      "Content-Type": types[extname(file)] ?? "application/octet-stream",
    });
    response.end(body);
  } catch (error) {
    response.writeHead(error.code === "ENOENT" ? 404 : 500).end();
  }
});

try {
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const origin = `http://127.0.0.1:${server.address().port}`;
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    await page.route(`${origin}/api/v1/version`, (route) =>
      route.fulfill({
        json: { version: "bff-build", apiVersion: "api-build" },
      }),
    );
    const response = await page.goto(`${origin}/`);
    assert.equal(response.status(), 200);
    await page.getByRole("heading", { name: "Versions" }).waitFor();
    for (const version of ["dev", "bff-build", "api-build"]) {
      await page.getByText(version, { exact: true }).waitFor();
    }
    await page.getByRole("button", { name: "Refresh" }).click();
  } finally {
    await browser.close();
  }
} finally {
  server.close();
}
