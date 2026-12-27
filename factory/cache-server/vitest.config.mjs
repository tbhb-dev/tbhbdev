// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

// The server imports the handler from ../bazel-r2-cache, so the root holds both.
// main.mjs only starts processes; the deploy runs the end-to-end check on it.
// The tests run forget.mjs as its own process, which the coverage doesn't see.
export default defineConfig({
  test: {
    root: fileURLToPath(new URL("..", import.meta.url)),
    include: ["cache-server/**/*.test.mjs"],
    coverage: {
      provider: "v8",
      include: ["cache-server/**/*.mjs"],
      exclude: [
        "cache-server/**/*.test.mjs",
        "cache-server/vitest.config.mjs",
        "cache-server/main.mjs",
        "cache-server/forget.mjs",
      ],
    },
  },
});
