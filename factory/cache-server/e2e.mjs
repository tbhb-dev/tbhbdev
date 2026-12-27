// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Checks a running server as Bazel would use it, before and after a deploy.
// It has the e2e token, whose entries land under e2e/ and expire after a day.
// Every response must name `version`, so a check that reached an old server
// fails. The token is never printed.

import { createHash, randomBytes } from "node:crypto";

function sha256(bytes) {
  return createHash("sha256").update(bytes).digest("hex");
}

// Returns the exit status, and writes progress to out.log and failures to
// out.error.
export async function run({ url, token, version }, out = console) {
  const failures = [];

  // A response, or null after recording why the request failed: a timeout
  // or network error is a failed check, not a crash.
  async function call(name, method, path, { body, auth = true } = {}) {
    const headers = {};
    if (auth) {
      headers.Authorization = `Bearer ${token}`;
    }
    try {
      return await fetch(new URL(path, url), {
        method,
        headers,
        body,
        signal: AbortSignal.timeout(15_000),
      });
    } catch (error) {
      failures.push(`${name}: ${method} failed: ${error.message}`);
      return null;
    }
  }

  async function expect(name, [method, path, options], status, body) {
    const response = await call(name, method, path, options);
    if (response === null) {
      return;
    }
    const bytes = Buffer.from(await response.arrayBuffer());
    const answered = response.headers.get("Bazel-Cache-Version");
    if (response.status !== status) {
      failures.push(`${name}: status ${response.status}, expected ${status}`);
    } else if (answered !== version) {
      failures.push(
        `${name}: version ${answered} answered, expected ${version}`,
      );
    } else if (body !== undefined && !bytes.equals(body)) {
      failures.push(`${name}: the body differs from what was stored`);
    } else {
      out.log(`e2e: ok: ${name}`);
    }
  }

  const blob = randomBytes(64);
  const digest = sha256(blob);
  const cas = `/cas/${digest}`;
  const ac = `/ac/${digest}`;

  await expect(
    "a request without a token is refused",
    ["GET", cas, { auth: false }],
    401,
  );
  await expect("a missing blob is not found", ["GET", cas], 404);
  await expect(
    "a blob that doesn't match its digest is refused",
    ["PUT", cas, { body: randomBytes(64) }],
    400,
  );
  await expect("a blob is stored", ["PUT", cas, { body: blob }], 200);
  await expect("the blob reads back", ["GET", cas], 200, blob);
  await expect("the blob is found by HEAD", ["HEAD", cas], 200);
  await expect("an action result is stored", ["PUT", ac, { body: blob }], 200);
  await expect("the action result reads back", ["GET", ac], 200, blob);

  if (failures.length > 0) {
    for (const failure of failures) {
      out.error(`e2e: FAIL: ${failure}`);
    }
    return 1;
  }
  out.log(`e2e: ${url} passed`);
  return 0;
}
