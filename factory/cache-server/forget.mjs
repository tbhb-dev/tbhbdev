// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Deletes a repository's action results, or only those for one action, so that
// Bazel builds them again. The server doesn't have to stop.
// Usage: node forget.mjs OWNER/REPOSITORY [DIGEST]

import { forget } from "./disk.mjs";

const [repository = "", action, ...rest] = process.argv.slice(2);
if (
  !/^[a-z0-9][a-z0-9-]*\/(?!\.\.?$)[a-z0-9._-]+$/.test(repository) ||
  !/^[0-9a-f]{64}$/.test(action ?? "0".repeat(64)) ||
  rest.length > 0
) {
  console.error("Usage: node forget.mjs OWNER/REPOSITORY [DIGEST], all in lowercase");
  process.exit(2);
}
console.log(`deleted ${await forget(process.env.DATA_DIR ?? "/data", repository, action)} results`);
