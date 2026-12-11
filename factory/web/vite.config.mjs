// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { resolve } from "node:path";

const index = resolve("index.html");
// Keep the HTML entry under Vite's root when Bazel links sandbox inputs.
const sandboxHtml = {
  name: "bazel-html-entry",
  enforce: "pre",
  resolveId: (id) => (id.split("?", 1)[0] === index ? id : null),
};
export default { plugins: [sandboxHtml] };
