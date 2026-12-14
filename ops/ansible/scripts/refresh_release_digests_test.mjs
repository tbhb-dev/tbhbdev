// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import http from "node:http";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

import { refreshFile } from "./refresh_release_digests.mjs";

const execFileAsync = promisify(execFile);
const SCRIPT_PATH = fileURLToPath(new URL("./refresh_release_digests.mjs", import.meta.url));
const hex = (char) => char.repeat(64);

const CODEX_FIXTURE = `---
codex_cli_version: 0.178.0
# Comment preserved
codex_cli_sha256:
  aarch64-apple-darwin: ${hex("0")}
  x86_64-unknown-linux-musl: ${hex("0")}
  aarch64-unknown-linux-musl: ${hex("0")}
codex_cli_host_sha256:
  aarch64-apple-darwin: ${hex("0")}
  x86_64-unknown-linux-musl: ${hex("0")}
  aarch64-unknown-linux-musl: ${hex("0")}
`;

const CLAUDE_FIXTURE = `---
claude_code_version: 2.1.400
claude_code_sha256:
  darwin-arm64: ${hex("0")}
  linux-x64: ${hex("0")}
  linux-arm64: ${hex("0")}
`;

const PYTHON_FIXTURE = `---
agent_reconverge_macos_python_version: "3.14.10"
agent_reconverge_macos_python_url: "https://github.com/astral-sh/python-build-standalone/releases/download/20261205/\\
  cpython-3.14.10%2B20261124-aarch64-apple-darwin-install_only.tar.gz"
agent_reconverge_macos_python_sha256: ${hex("0")}
`;

const sri = (char) => `sha512-${char.repeat(86)}==`;

const CODEX_ACP_FIXTURE = `---
codex_acp_package: "@agentclientprotocol/codex-acp"
codex_acp_version: 2.15.0
# Comment preserved
codex_acp_integrity: ${sri("A")}
`;

const CLAUDE_AGENT_ACP_FIXTURE = `---
claude_agent_acp_package: "@agentclientprotocol/claude-agent-acp"
claude_agent_acp_version: 0.118.0
# Comment preserved
claude_agent_acp_integrity: >-
  ${sri("B")}
`;

async function withMockServer(handler, fn) {
  const server = http.createServer(handler);
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  try {
    await fn(`http://127.0.0.1:${port}`);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
}

const workdir = await mkdtemp(path.join(tmpdir(), "refresh-digests-"));
try {
  const codexPath = path.join(workdir, "codex_cli", "defaults", "main.yml");
  await mkdir(path.dirname(codexPath), { recursive: true });
  await writeFile(codexPath, CODEX_FIXTURE, "utf8");

  await withMockServer(
    (req, res) => {
      assert.equal(req.url, "/repos/openai/codex/releases/tags/rust-v0.178.0");
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({
        assets: [
          { name: "codex-aarch64-apple-darwin.tar.gz", digest: `sha256:${hex("a")}` },
          { name: "codex-x86_64-unknown-linux-musl.tar.gz", digest: `sha256:${hex("b")}` },
          { name: "codex-aarch64-unknown-linux-musl.tar.gz", digest: `sha256:${hex("c")}` },
          { name: "codex-code-mode-host-aarch64-apple-darwin.tar.gz", digest: `sha256:${hex("d")}` },
          { name: "codex-code-mode-host-x86_64-unknown-linux-musl.tar.gz", digest: `sha256:${hex("e")}` },
          { name: "codex-code-mode-host-aarch64-unknown-linux-musl.tar.gz", digest: `sha256:${hex("f")}` },
        ],
      }));
    },
    (baseUrl) => refreshFile(codexPath, { githubApiBase: baseUrl }),
  );
  const codexUpdated = await readFile(codexPath, "utf8");
  assert.ok(codexUpdated.includes("# Comment preserved"));
  for (const ch of ["a", "b", "c", "d", "e", "f"]) assert.ok(codexUpdated.includes(hex(ch)));

  await withMockServer(
    (_req, res) => res.end(JSON.stringify({ assets: [{ name: "codex-aarch64-apple-darwin.tar.gz", digest: `sha256:${hex("a")}` }] })),
    (baseUrl) =>
      assert.rejects(
        () => execFileAsync(process.execPath, [SCRIPT_PATH, codexPath], { env: { ...process.env, GITHUB_API_URL: baseUrl } }),
        (err) => err.code !== 0 && /Missing asset/i.test(err.stderr),
      ),
  );

  const claudePath = path.join(workdir, "claude_code", "defaults", "main.yml");
  await mkdir(path.dirname(claudePath), { recursive: true });
  await writeFile(claudePath, CLAUDE_FIXTURE, "utf8");
  await withMockServer(
    (req, res) => {
      assert.equal(req.url, "/claude-code-releases/2.1.400/manifest.json");
      res.end(JSON.stringify({ platforms: { "darwin-arm64": { checksum: hex("1") }, "linux-x64": { checksum: hex("2") }, "linux-arm64": { checksum: hex("3") } } }));
    },
    (baseUrl) => refreshFile(claudePath, { claudeBase: baseUrl }),
  );
  const claudeUpdated = await readFile(claudePath, "utf8");
  for (const ch of ["1", "2", "3"]) assert.ok(claudeUpdated.includes(hex(ch)));
  await withMockServer(
    (_req, res) => res.end(JSON.stringify({ platforms: { "darwin-arm64": { checksum: hex("1") } } })),
    (baseUrl) => assert.rejects(() => refreshFile(claudePath, { claudeBase: baseUrl })),
  );

  const pythonPath = path.join(workdir, "agent_reconverge", "defaults", "main.yml");
  await mkdir(path.dirname(pythonPath), { recursive: true });
  await writeFile(pythonPath, PYTHON_FIXTURE, "utf8");
  await withMockServer(
    (req, res) => {
      assert.equal(req.url, "/astral-sh/python-build-standalone/releases/download/20261205/SHA256SUMS");
      res.end([
        `${hex("7")}  cpython-3.14.9+20261205-aarch64-apple-darwin-install_only.tar.gz`,
        `${hex("8")}  cpython-3.14.12+20261205-aarch64-apple-darwin-install_only.tar.gz`,
        `${hex("9")}  cpython-3.15.0+20261205-aarch64-apple-darwin-install_only.tar.gz`,
      ].join("\n"));
    },
    (baseUrl) => refreshFile(pythonPath, { githubBase: baseUrl }),
  );
  const pythonUpdated = await readFile(pythonPath, "utf8");
  assert.ok(pythonUpdated.includes('agent_reconverge_macos_python_version: "3.14.12"'));
  assert.ok(pythonUpdated.includes("cpython-3.14.12%2B20261205-aarch64-apple-darwin-install_only.tar.gz"));
  assert.ok(pythonUpdated.includes(`agent_reconverge_macos_python_sha256: ${hex("8")}`));
  await withMockServer(
    (_req, res) => res.end(`${hex("9")}  cpython-3.15.0+20261205-aarch64-apple-darwin-install_only.tar.gz\n`),
    (baseUrl) => assert.rejects(() => refreshFile(pythonPath, { githubBase: baseUrl })),
  );

  for (const [role, pkg, version, fixture, prefix, newChar] of [
    ["codex_acp", "@agentclientprotocol/codex-acp", "2.15.0", CODEX_ACP_FIXTURE, "codex_acp", "C"],
    ["claude_agent_acp", "@agentclientprotocol/claude-agent-acp", "0.118.0", CLAUDE_AGENT_ACP_FIXTURE, "claude_agent_acp", "D"],
  ]) {
    const acpPath = path.join(workdir, role, "defaults", "main.yml");
    await mkdir(path.dirname(acpPath), { recursive: true });
    await writeFile(acpPath, fixture, "utf8");
    await withMockServer(
      (req, res) => {
        assert.equal(req.url, `/${pkg}/${version}`);
        res.end(JSON.stringify({ dist: { integrity: sri(newChar) } }));
      },
      (baseUrl) => refreshFile(acpPath, { npmRegistryBase: baseUrl }),
    );
    const acpUpdated = await readFile(acpPath, "utf8");
    assert.ok(acpUpdated.includes("# Comment preserved"));
    assert.ok(acpUpdated.includes(`${prefix}_integrity:`));
    assert.ok(acpUpdated.includes(sri(newChar)));
    await withMockServer(
      (_req, res) => res.end(JSON.stringify({ dist: { integrity: "sha512-invalid" } })),
      (baseUrl) => assert.rejects(() => refreshFile(acpPath, { npmRegistryBase: baseUrl })),
    );
  }

  console.log("refresh_release_digests_test: all assertions passed");
} finally {
  await rm(workdir, { recursive: true, force: true });
}
