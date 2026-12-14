// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import tseslint from "typescript-eslint";

export default tseslint.config(
  ...tseslint.configs.strictTypeChecked,
  {
    files: ["**/*.{ts,tsx,mts,cts}"],
    languageOptions: { parserOptions: { project: true } },
  },
  { files: ["**/*.mjs"], ...tseslint.configs.disableTypeChecked },
  {
    ignores: ["src/index.ts"],
    rules: {
      "no-restricted-imports": ["error", {
        patterns: [{
          group: ["openapi-fetch", "openapi-fetch/**"],
          message: "Use the BFF adapter in src/index.ts.",
        }],
      }],
    },
  },
);
