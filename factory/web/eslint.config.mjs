// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import tseslint from "typescript-eslint";

export default tseslint.config(
  ...tseslint.configs.strictTypeChecked,
  {
    files: ["**/*.tsx"],
    languageOptions: { parserOptions: { project: true } },
  },
  { files: ["**/*.mjs"], ...tseslint.configs.disableTypeChecked },
  {
    rules: {
      "no-restricted-imports": [
        "error",
        {
          patterns: [
            {
              group: ["openapi-fetch", "openapi-fetch/**"],
              message: "Call the backend through the BFF adapter.",
            },
          ],
          paths: [
            {
              name: "@tbhb-dev/bff-client",
              importNames: ["createBffClient"],
              message: "Use the named BFF adapter calls.",
            },
          ],
        },
      ],
    },
  },
);
