// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { defineConfig } from "vitest/config";

// The handler has its own tests and its own coverage, in handler/.
// main.mjs only starts processes; the deploy runs the end-to-end check on it.
// The tests run forget.mjs as its own process, which the coverage doesn't see.
export default defineConfig({
  test: {
    include: ["*.test.mjs"],
    coverage: {
      provider: "v8",
      include: ["*.mjs"],
      exclude: [
        "*.test.mjs",
        "vitest.config.mjs",
        "main.mjs",
        "forget.mjs",
      ],
    },
  },
});
