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
);
