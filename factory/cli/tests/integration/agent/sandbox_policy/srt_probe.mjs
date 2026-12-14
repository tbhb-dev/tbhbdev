// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { spawnSync } from "node:child_process";
import path from "node:path";
import process from "node:process";
import { pathToFileURL } from "node:url";

const [command, cloneDir, targetPath, ...rest] = process.argv.slice(2);

if (command === "stubs") {
  process.chdir(cloneDir);
  const { linuxGetCwdMandatoryDenyPaths } = await import(
    pathToFileURL(targetPath).href
  );
  const resolvedRoot = path.resolve(cloneDir);
  const stubs = linuxGetCwdMandatoryDenyPaths(false)
    .filter((entry) => entry.startsWith(resolvedRoot + path.sep))
    .map((entry) =>
      path.relative(resolvedRoot, entry).split(path.sep).join("/"),
    )
    .filter((entry) => entry !== ".git" && !entry.startsWith(".git/"))
    .sort();
  process.stdout.write(JSON.stringify(stubs));
} else if (command === "run") {
  const [policyPath, shellCommand] = rest;
  const result = spawnSync(
    process.execPath,
    [targetPath, "--settings", policyPath, "-c", shellCommand],
    { cwd: cloneDir, stdio: "inherit" },
  );
  if (result.error) {
    throw result.error;
  }
  process.exit(result.status ?? 1);
} else {
  process.stderr.write(`unknown command: ${command}\n`);
  process.exit(2);
}
