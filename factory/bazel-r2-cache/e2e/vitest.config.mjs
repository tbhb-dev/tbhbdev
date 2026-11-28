// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

// The deploy check tests import the Worker from src/, so use the Worker project root.
export default defineConfig({
  test: {
    root: fileURLToPath(new URL("..", import.meta.url)),
    include: ["e2e/**/*.test.mjs"],
    coverage: {
      provider: "v8",
      include: ["e2e/**/*.mjs"],
      exclude: ["e2e/**/*.test.mjs", "e2e/vitest.config.mjs"],
      thresholds: { 100: true },
    },
  },
});
