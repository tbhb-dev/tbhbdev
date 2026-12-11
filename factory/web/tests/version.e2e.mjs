// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const root = process.env.RUNFILES_DIR ?? process.env.TEST_SRCDIR;
const { browsersPath } = await import(
  pathToFileURL(resolve(root, process.env.BROWSERS_HELPER)).href
);
process.env.PLAYWRIGHT_BROWSERS_PATH = browsersPath(process.env.BROWSERS);
const { chromium } = await import("playwright-core");

const origin = "http://localhost:8080";
const dist = resolve(root, process.env.WEB_DIST);
const browser = await chromium.launch();
try {
  const page = await browser.newPage();
  await page.route(`${origin}/**`, (route) => {
    const { pathname } = new URL(route.request().url());
    if (pathname === "/bff/web/v1/version") {
      return route.fulfill({
        json: { version: "bff-build", apiVersion: "api-build" },
      });
    }
    return route.fulfill({
      path: resolve(dist, pathname.slice(1) || "index.html"),
    });
  });
  await page.goto(origin);
  for (const version of ["dev", "bff-build", "api-build"]) {
    await page.getByText(version, { exact: true }).waitFor();
  }
  await page.getByRole("button", { name: "Refresh" }).click();
} finally {
  await browser.close();
}
