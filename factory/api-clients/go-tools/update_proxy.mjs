// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { createHash } from "node:crypto";
import { readFile, writeFile } from "node:fs/promises";

const moduleFile = new URL("../../../MODULE.bazel", import.meta.url);
const [source, goMod, goSum] = await Promise.all([
  readFile(moduleFile, "utf8"),
  readFile(new URL("go.mod", import.meta.url), "utf8"),
  readFile(new URL("go.sum", import.meta.url), "utf8"),
]);

const archive = /^http_archive\(\n    name = "api_client_go_modules",\n[\s\S]*?^\)\n/m;
const old = source.match(archive)?.[0];
if (!old) throw new Error("Expected the api_client_go_modules archive in MODULE.bazel");

const selected = new Map(
  Array.from(goMod.matchAll(/^(?:require[ \t]+|[ \t]+)(\S+)[ \t]+(v\S+)/gm),
    ([, module, version]) => [module, version]),
);
const escape = (value) => value.replace(/[A-Z]/g, (letter) => "!" + letter.toLowerCase());
const files = new Set();
for (const line of goSum.trimEnd().split("\n")) {
  const [module, entry] = line.split(" ");
  const version = entry.replace(/\/go\.mod$/, "");
  if (selected.get(module) !== version) continue;
  const path = escape(module) + "/@v/" + escape(version);
  files.add(path + ".info");
  files.add(path + (entry === version ? ".zip" : ".mod"));
}

const pins = new Map(
  Array.from(old.matchAll(/^        "proxy\/([^"]+)": "(sha256-[^"]+)",$/gm),
    ([, path, integrity]) => [path, integrity]),
);
const entries = await Promise.all(Array.from(files).sort().map(async (path) => {
  const cached = pins.get(path);
  if (cached) return [path, cached];
  const response = await fetch("https://proxy.golang.org/" + path, {
    signal: AbortSignal.timeout(60_000),
  });
  if (!response.ok) throw new Error("Download failed for " + path + " (" + response.status + ")");
  const hash = createHash("sha256");
  for await (const chunk of response.body) hash.update(chunk);
  return [path, "sha256-" + hash.digest("base64")];
}));

// http_archive also needs an archive to extract. Use the generator's zip.
const generator = "github.com/oapi-codegen/oapi-codegen/v2";
const version = selected.get(generator);
const zip = generator + "/@v/" + escape(version) + ".zip";
const integrity = new Map(entries).get(zip);
const digest = Buffer.from(integrity.slice("sha256-".length), "base64").toString("hex");

const lines = [
  "http_archive(",
  '    name = "api_client_go_modules",',
  '    build_file_content = """filegroup(name = "proxy", srcs = glob(["proxy/**/*"]), visibility = ["//visibility:public"])""",',
  "    remote_file_integrity = {",
  ...entries.map(([path, pin]) => '        "proxy/' + path + '": "' + pin + '",'),
  "    },",
  "    remote_file_urls = {",
  '        "proxy/" + path: ["https://proxy.golang.org/" + path]',
  "        for path in [",
  ...entries.map(([path]) => '            "' + path + '",'),
  "        ]",
  "    },",
  '    sha256 = "' + digest + '",',
  '    strip_prefix = "' + generator + "@" + version + '",',
  '    url = "https://proxy.golang.org/' + zip + '",',
  ")",
  "",
];
await writeFile(moduleFile, source.replace(archive, () => lines.join("\n")));
