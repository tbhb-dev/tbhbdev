// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import http from "node:http";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

import { refreshFile } from "./refresh_release_digests.mjs";

const execFileAsync = promisify(execFile);
const SCRIPT_PATH = fileURLToPath(
  new URL("./refresh_release_digests.mjs", import.meta.url),
);

const CODEX_FIXTURE = `---
codex_cli_account: agent
codex_cli_version: 0.178.0
codex_cli_activate: false
# Comment preserved
codex_cli_sha256:
  aarch64-apple-darwin: 0000000000000000000000000000000000000000000000000000000000000001
  x86_64-unknown-linux-musl: 0000000000000000000000000000000000000000000000000000000000000002
  aarch64-unknown-linux-musl: 0000000000000000000000000000000000000000000000000000000000000003
codex_cli_host_sha256:
  aarch64-apple-darwin: 0000000000000000000000000000000000000000000000000000000000000004
  x86_64-unknown-linux-musl: 0000000000000000000000000000000000000000000000000000000000000005
  aarch64-unknown-linux-musl: 0000000000000000000000000000000000000000000000000000000000000006
`;

const CLAUDE_FIXTURE = `---
claude_code_account: agent
claude_code_version: 2.1.400
claude_code_activate: true
claude_code_sha256:
  darwin-arm64: 0000000000000000000000000000000000000000000000000000000000000001
  linux-x64: 0000000000000000000000000000000000000000000000000000000000000002
  linux-arm64: 0000000000000000000000000000000000000000000000000000000000000003
`;

const PYTHON_FIXTURE = `---
agent_reconverge_account: agent
agent_reconverge_macos_python_version: "3.14.10"
agent_reconverge_macos_python_url: "https://github.com/astral-sh/python-build-standalone/releases/download/20261205/\\
  cpython-3.14.10%2B20261124-aarch64-apple-darwin-install_only.tar.gz"
agent_reconverge_macos_python_sha256: 0000000000000000000000000000000000000000000000000000000000000001
`;

const hex = (char) => char.repeat(64);

async function withMockServer(handler, fn) {
  const server = http.createServer(handler);
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  const baseUrl = `http://127.0.0.1:${port}`;
  try {
    await fn(baseUrl);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
}

const workdir = await mkdtemp(path.join(tmpdir(), "refresh-digests-"));
try {
  // 1. Codex: rewrites all six digests and preserves comments.
  const codexPath = path.join(workdir, "codex_cli", "defaults", "main.yml");
  await writeFile(
    await (async () => {
      const { mkdir } = await import("node:fs/promises");
      await mkdir(path.dirname(codexPath), { recursive: true });
      return codexPath;
    })(),
    CODEX_FIXTURE,
    "utf8",
  );

  await withMockServer(
    (req, res) => {
      assert.equal(req.url, "/repos/openai/codex/releases/tags/rust-v0.178.0");
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(
        JSON.stringify({
          assets: [
            { name: "codex-aarch64-apple-darwin.tar.gz", digest: `sha256:${hex("a")}` },
            { name: "codex-x86_64-unknown-linux-musl.tar.gz", digest: `sha256:${hex("b")}` },
            { name: "codex-aarch64-unknown-linux-musl.tar.gz", digest: `sha256:${hex("c")}` },
            { name: "codex-code-mode-host-aarch64-apple-darwin.tar.gz", digest: `sha256:${hex("d")}` },
            { name: "codex-code-mode-host-x86_64-unknown-linux-musl.tar.gz", digest: `sha256:${hex("e")}` },
            { name: "codex-code-mode-host-aarch64-unknown-linux-musl.tar.gz", digest: `sha256:${hex("f")}` },
          ],
        }),
      );
    },
    async (baseUrl) => {
      await refreshFile(codexPath, { githubApiBase: baseUrl });
    },
  );

  const codexUpdated = await readFile(codexPath, "utf8");
  assert.ok(codexUpdated.includes("# Comment preserved"));
  assert.ok(codexUpdated.includes(`aarch64-apple-darwin: ${hex("a")}`));
  assert.ok(codexUpdated.includes(`x86_64-unknown-linux-musl: ${hex("b")}`));
  assert.ok(codexUpdated.includes(`aarch64-unknown-linux-musl: ${hex("c")}`));
  assert.ok(codexUpdated.includes(`aarch64-apple-darwin: ${hex("d")}`));
  assert.ok(codexUpdated.includes(`x86_64-unknown-linux-musl: ${hex("e")}`));
  assert.ok(codexUpdated.includes(`aarch64-unknown-linux-musl: ${hex("f")}`));

  // 2. Codex missing asset: exits non-zero when invoked via CLI.
  await withMockServer(
    (_req, res) => {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(
        JSON.stringify({
          assets: [
            { name: "codex-aarch64-apple-darwin.tar.gz", digest: `sha256:${hex("a")}` },
          ],
        }),
      );
    },
    async (baseUrl) => {
      await assert.rejects(
        () =>
          execFileAsync(process.execPath, [SCRIPT_PATH, codexPath], {
            env: { ...process.env, GITHUB_API_URL: baseUrl },
          }),
        (err) => err.code !== 0 && /Missing asset/i.test(err.stderr),
      );
    },
  );

  // 3. Claude Code: rewrites all three digests, rejects missing platform.
  const claudePath = path.join(workdir, "claude_code", "defaults", "main.yml");
  const { mkdir } = await import("node:fs/promises");
  await mkdir(path.dirname(claudePath), { recursive: true });
  await writeFile(claudePath, CLAUDE_FIXTURE, "utf8");

  await withMockServer(
    (req, res) => {
      assert.equal(req.url, "/claude-code-releases/2.1.400/manifest.json");
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(
        JSON.stringify({
          platforms: {
            "darwin-arm64": { checksum: hex("1") },
            "linux-x64": { checksum: hex("2") },
            "linux-arm64": { checksum: hex("3") },
          },
        }),
      );
    },
    async (baseUrl) => {
      await refreshFile(claudePath, { claudeBase: baseUrl });
    },
  );

  const claudeUpdated = await readFile(claudePath, "utf8");
  assert.ok(claudeUpdated.includes(`darwin-arm64: ${hex("1")}`));
  assert.ok(claudeUpdated.includes(`linux-x64: ${hex("2")}`));
  assert.ok(claudeUpdated.includes(`linux-arm64: ${hex("3")}`));

  await withMockServer(
    (_req, res) => {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ platforms: { "darwin-arm64": { checksum: hex("1") } } }));
    },
    async (baseUrl) => {
      await assert.rejects(() => refreshFile(claudePath, { claudeBase: baseUrl }));
    },
  );

  // 4. agent_reconverge macOS Python: picks newest 3.14.* and rewrites version, url, sha256.
  const pythonPath = path.join(workdir, "agent_reconverge", "defaults", "main.yml");
  await mkdir(path.dirname(pythonPath), { recursive: true });
  await writeFile(pythonPath, PYTHON_FIXTURE, "utf8");

  await withMockServer(
    (req, res) => {
      assert.equal(
        req.url,
        "/astral-sh/python-build-standalone/releases/download/20261205/SHA256SUMS",
      );
      res.writeHead(200, { "Content-Type": "text/plain" });
      res.end(
        [
          `${hex("7")}  cpython-3.14.9+20261205-aarch64-apple-darwin-install_only.tar.gz`,
          `${hex("8")}  cpython-3.14.12+20261205-aarch64-apple-darwin-install_only.tar.gz`,
          `${hex("9")}  cpython-3.15.0+20261205-aarch64-apple-darwin-install_only.tar.gz`,
        ].join("\n"),
      );
    },
    async (baseUrl) => {
      await refreshFile(pythonPath, { githubBase: baseUrl });
    },
  );

  const pythonUpdated = await readFile(pythonPath, "utf8");
  assert.ok(pythonUpdated.includes('agent_reconverge_macos_python_version: "3.14.12"'));
  assert.ok(
    pythonUpdated.includes(
      "cpython-3.14.12%2B20261205-aarch64-apple-darwin-install_only.tar.gz",
    ),
  );
  assert.ok(pythonUpdated.includes(`agent_reconverge_macos_python_sha256: ${hex("8")}`));

  await withMockServer(
    (_req, res) => {
      res.writeHead(200, { "Content-Type": "text/plain" });
      res.end(`${hex("9")}  cpython-3.15.0+20261205-aarch64-apple-darwin-install_only.tar.gz\n`);
    },
    async (baseUrl) => {
      await assert.rejects(() => refreshFile(pythonPath, { githubBase: baseUrl }));
    },
  );

  console.log("refresh_release_digests_test: all assertions passed");
} finally {
  await rm(workdir, { recursive: true, force: true });
}
