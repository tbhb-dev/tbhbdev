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
// The production policy. The Vite build leaves no inline script, so scripts
// load from the origin only. The button component injects a style element in
// its shadow root, so styles allow inline.
const csp = [
  "default-src 'self'",
  "object-src 'none'",
  "base-uri 'none'",
  "frame-ancestors 'none'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
].join("; ");
const server = createServer(async (request, response) => {
  const { pathname } = new URL(request.url, "http://localhost");
  const file = join(dist, pathname === "/" ? "index.html" : pathname);
  try {
    const body = await readFile(file);
    response.writeHead(200, {
      "Content-Security-Policy": csp,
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
    const visit = async (fulfill, me = { status: 401 }) => {
      const page = await browser.newPage();
      const problems = [];
      page.on("console", (message) => {
        if (message.text().includes("Content Security Policy"))
          problems.push(message.text());
      });
      page.on("pageerror", (error) => problems.push(error.message));
      await page.route(`${origin}/api/v1/version`, fulfill);
      await page.route(`${origin}/api/v1/me`, (route) => route.fulfill(me));
      const response = await page.goto(`${origin}/`);
      assert.equal(response.status(), 200);
      assert.equal(response.headers()["content-security-policy"], csp);
      await page.getByRole("heading", { name: "Versions" }).waitFor();
      return { page, problems };
    };

    const ok = await visit((route) =>
      route.fulfill({
        json: { version: "bff-build", apiVersion: "api-build" },
      }),
    );
    for (const version of ["dev", "bff-build", "api-build"]) {
      await ok.page.getByText(version, { exact: true }).waitFor();
    }
    await ok.page.getByRole("button", { name: "Refresh" }).click();
    assert.deepEqual(ok.problems, []);

    // Without a session the page offers sign-in and no logout.
    const link = ok.page.getByRole("link", { name: "Log in" });
    assert.equal(await link.getAttribute("href"), "/auth/login/github");
    assert.equal(
      await ok.page.getByRole("button", { name: "Log out" }).count(),
      0,
    );

    // With a session the page shows the login, and logout posts to the
    // frontend backend, which redirects back to a page without a session.
    const signedIn = await visit(
      (route) => route.fulfill({ json: { version: "bff-build" } }),
      { json: { user_id: "u1", login: "octocat" } },
    );
    await signedIn.page.getByText("octocat").waitFor();
    assert.equal(
      await signedIn.page.getByRole("link", { name: "Log in" }).count(),
      0,
    );
    let logout;
    await signedIn.page.route(`${origin}/auth/logout`, (route) => {
      logout = route.request().method();
      return route.fulfill({ status: 303, headers: { Location: "/" } });
    });
    await signedIn.page.route(`${origin}/api/v1/me`, (route) =>
      route.fulfill({ status: 401 }),
    );
    await signedIn.page.getByRole("button", { name: "Log out" }).click();
    await signedIn.page.getByRole("link", { name: "Log in" }).waitFor();
    assert.equal(logout, "POST");
    assert.deepEqual(signedIn.problems, []);

    // The contract's 502 keeps the web version and marks the rest unavailable.
    const failed = await visit((route) => route.fulfill({ status: 502 }));
    await failed.page.getByText("dev", { exact: true }).waitFor();
    assert.equal(
      await failed.page.getByText("Unavailable", { exact: true }).count(),
      2,
    );
    assert.deepEqual(failed.problems, []);
  } finally {
    await browser.close();
  }
} finally {
  server.close();
}
