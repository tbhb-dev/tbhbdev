// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { execFileSync } from "node:child_process";
import { readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";

const DEFAULT_FILES = [
  "ops/ansible/roles/codex_cli/defaults/main.yml",
  "ops/ansible/roles/claude_code/defaults/main.yml",
  "ops/ansible/roles/agent_reconverge/defaults/main.yml",
];

const CODEX_PLATFORMS = [
  "aarch64-apple-darwin",
  "x86_64-unknown-linux-musl",
  "aarch64-unknown-linux-musl",
];

const CLAUDE_PLATFORMS = ["darwin-arm64", "linux-x64", "linux-arm64"];

async function fetchOrThrow(url, headers = {}) {
  const response = await fetch(url, {
    headers,
    signal: AbortSignal.timeout(60_000),
  });
  if (!response.ok) {
    throw new Error(`Request failed for ${url}: ${response.status}`);
  }
  return response;
}

function replaceBlockDigests(source, blockKey, digests) {
  const blockPattern = new RegExp(
    `(^${blockKey}:\\n)((?:[ \\t]+[^\\n]+\\n?)+)`,
    "m",
  );
  const match = source.match(blockPattern);
  if (!match) {
    throw new Error(`Missing YAML block ${blockKey}`);
  }
  let blockBody = match[2];
  for (const [platform, digest] of Object.entries(digests)) {
    const linePattern = new RegExp(
      `^([ \\t]+${platform}:[ \\t]*)[0-9a-f]{64}([ \\t]*)$`,
      "m",
    );
    if (!linePattern.test(blockBody)) {
      throw new Error(`Missing platform ${platform} under ${blockKey}`);
    }
    blockBody = blockBody.replace(linePattern, `$1${digest}$2`);
  }
  return source.replace(blockPattern, () => `${match[1]}${blockBody}`);
}

function requireSha256(value, label) {
  if (typeof value !== "string" || !/^[0-9a-f]{64}$/.test(value)) {
    throw new Error(`Invalid sha256 digest for ${label}`);
  }
  return value;
}

async function refreshCodex(source, { githubApiBase }) {
  const versionMatch = source.match(
    /^codex_cli_version:[ \t]*(\d+\.\d+\.\d+)[ \t]*$/m,
  );
  if (!versionMatch) {
    throw new Error("Missing codex_cli_version");
  }
  const version = versionMatch[1];
  const headers = {
    Accept: "application/vnd.github+json",
    "User-Agent": "tbhbdev-refresh-release-digests",
  };
  const token = process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  const release = await (
    await fetchOrThrow(
      `${githubApiBase}/repos/openai/codex/releases/tags/rust-v${version}`,
      headers,
    )
  ).json();

  const byName = new Map(
    (release.assets || []).map((asset) => [asset.name, asset.digest]),
  );
  const readAsset = (name) => {
    const raw = byName.get(name);
    if (typeof raw !== "string" || !raw.startsWith("sha256:")) {
      throw new Error(`Missing asset or sha256 digest for ${name}`);
    }
    return requireSha256(raw.slice("sha256:".length), name);
  };

  const cliDigests = Object.fromEntries(
    CODEX_PLATFORMS.map((p) => [p, readAsset(`codex-${p}.tar.gz`)]),
  );
  const hostDigests = Object.fromEntries(
    CODEX_PLATFORMS.map((p) => [
      p,
      readAsset(`codex-code-mode-host-${p}.tar.gz`),
    ]),
  );

  let updated = replaceBlockDigests(source, "codex_cli_sha256", cliDigests);
  updated = replaceBlockDigests(updated, "codex_cli_host_sha256", hostDigests);
  return updated;
}

async function refreshClaude(source, { claudeBase }) {
  const versionMatch = source.match(
    /^claude_code_version:[ \t]*(\d+\.\d+\.\d+)[ \t]*$/m,
  );
  if (!versionMatch) {
    throw new Error("Missing claude_code_version");
  }
  const version = versionMatch[1];
  const manifest = await (
    await fetchOrThrow(
      `${claudeBase}/claude-code-releases/${version}/manifest.json`,
    )
  ).json();

  const digests = Object.fromEntries(
    CLAUDE_PLATFORMS.map((platform) => {
      const checksum = manifest.platforms?.[platform]?.checksum;
      if (!checksum) {
        throw new Error(`Missing platform ${platform} in Claude manifest`);
      }
      return [platform, requireSha256(checksum, platform)];
    }),
  );
  return replaceBlockDigests(source, "claude_code_sha256", digests);
}

async function refreshMacosPython(source, { githubBase }) {
  const tagMatch = source.match(
    /https:\/\/github\.com\/astral-sh\/python-build-standalone\/releases\/download\/(\d{8})\//,
  );
  if (!tagMatch) {
    throw new Error("Missing python-build-standalone release tag in URL");
  }
  const tag = tagMatch[1];
  const sums = await (
    await fetchOrThrow(
      `${githubBase}/astral-sh/python-build-standalone/releases/download/${tag}/SHA256SUMS`,
    )
  ).text();

  const entryPattern = new RegExp(
    `^([0-9a-f]{64})\\s+(cpython-(3\\.14\\.(\\d+))\\+${tag}-aarch64-apple-darwin-install_only\\.tar\\.gz)$`,
    "gm",
  );
  let best = null;
  for (const match of sums.matchAll(entryPattern)) {
    const candidate = {
      sha256: match[1],
      version: match[3],
      patch: Number.parseInt(match[4], 10),
    };
    if (!best || candidate.patch > best.patch) {
      best = candidate;
    }
  }
  if (!best) {
    throw new Error(
      `Missing cpython-3.14.*-aarch64-apple-darwin-install_only.tar.gz in SHA256SUMS for ${tag}`,
    );
  }

  let updated = source.replace(
    /^(agent_reconverge_macos_python_version:[ \t]*).*$/m,
    `$1"${best.version}"`,
  );
  updated = updated.replace(
    /^agent_reconverge_macos_python_url:[\s\S]*?(?=^agent_reconverge_macos_python_sha256:)/m,
    `agent_reconverge_macos_python_url: "https://github.com/astral-sh/python-build-standalone/releases/download/${tag}/\\\n  cpython-${best.version}%2B${tag}-aarch64-apple-darwin-install_only.tar.gz"\n`,
  );
  updated = updated.replace(
    /^(agent_reconverge_macos_python_sha256:[ \t]*).*$/m,
    `$1${best.sha256}`,
  );
  return updated;
}

export async function refreshFile(filePath, options = {}) {
  const bases = {
    githubApiBase:
      options.githubApiBase ||
      process.env.GITHUB_API_URL ||
      "https://api.github.com",
    claudeBase: options.claudeBase || "https://downloads.claude.ai",
    githubBase: options.githubBase || "https://github.com",
  };
  const normalized = filePath.split(path.sep).join("/");
  const source = await readFile(filePath, "utf8");
  let updated;
  if (normalized.endsWith("codex_cli/defaults/main.yml")) {
    updated = await refreshCodex(source, bases);
  } else if (normalized.endsWith("claude_code/defaults/main.yml")) {
    updated = await refreshClaude(source, bases);
  } else if (normalized.endsWith("agent_reconverge/defaults/main.yml")) {
    updated = await refreshMacosPython(source, bases);
  } else {
    throw new Error(`Unsupported defaults file: ${filePath}`);
  }
  if (updated !== source) {
    await writeFile(filePath, updated, "utf8");
  }
}

function selectTargetFiles(args) {
  if (args.length > 0) {
    return args;
  }
  try {
    const status = execFileSync("git", ["status", "--porcelain"], {
      encoding: "utf8",
    });
    const modified = new Set(
      status
        .split("\n")
        .filter((line) => line.length > 3)
        .map((line) => line.slice(3).trim()),
    );
    const matched = DEFAULT_FILES.filter((file) => modified.has(file));
    if (matched.length > 0) {
      return matched;
    }
  } catch {
    // Fall back to checking all known files when git status is unavailable.
  }
  return DEFAULT_FILES;
}

if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(process.argv[1]).href
) {
  const targets = selectTargetFiles(process.argv.slice(2));
  for (const target of targets) {
    await refreshFile(target);
  }
}
