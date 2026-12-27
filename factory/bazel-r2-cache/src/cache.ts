// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { authorize, type Role, type Tokens } from "./auth.ts";
import { sha256Hex } from "./digest.ts";
import { type Kind, type Namespace, namespace } from "./keys.ts";

/** The store that holds the cache's entries. */
export interface BlobStore {
  get(
    key: string,
  ): Promise<{ readonly body: ReadableStream; readonly size: number } | null>;
  head(key: string): Promise<{ readonly size: number } | null>;
  put(key: string, value: ArrayBuffer): Promise<unknown>;
}

export interface CacheEnv extends Tokens {
  readonly CACHE: BlobStore;
}

/** Who sent a request, and what for. */
export interface Served {
  readonly role: Role;
  /** `owner/repo` in lowercase, which can be a name that a client made up. */
  readonly repo: string | null;
  readonly kind: Kind;
}

// Bazel's HTTP cache protocol: the action cache and content-addressable
// storage, each keyed by a lowercase SHA-256 hex digest.
const PATH = /^\/(ac|cas)\/[0-9a-f]{64}$/;

/**
 * The header in which a pull request's workflow names its repository and
 * number, for example
 * `--remote_header=Bazel-Cache-Pull-Request=tbhb-dev/bazel-r2-cache/42`.
 * Only the pr role may send it, and the pr role must. Repositories share
 * the pr token, so the repository keeps their pull requests apart.
 */
export const PR_HEADER = "Bazel-Cache-Pull-Request";

/**
 * The optional header that scopes a read token's action cache lookups. A
 * repository's `.bazelrc` sends it. Bazel reads that file before a home file
 * and sends each `--remote_header` it reads, so the first name wins.
 */
export const REPO_HEADER = "Bazel-Cache-Repository";

// A GitHub owner and repository name, then the number. GitHub compares
// names without case, so the namespace is lowercase.
const PR_ID =
  /^[A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9._-]{1,100}\/[1-9][0-9]{0,8}$/;
const REPO_ID = /^[A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9._-]{1,100}$/;

function pullRequest(header: string): string | null {
  const repo = header.split("/")[1];
  if (!PR_ID.test(header) || repo === "." || repo === "..") {
    return null;
  }
  return header.toLowerCase();
}

// A header sent more than once arrives as one value joined with commas.
function repository(header: string): string | null {
  const [name] = header.split(",", 1) as [string];
  const repo = name.split("/")[1];
  if (!REPO_ID.test(name) || repo === "." || repo === "..") {
    return null;
  }
  return name.toLowerCase();
}

function status(
  code: number,
  text: string,
  headers: HeadersInit = {},
): Response {
  return new Response(text, { status: code, headers });
}

// The response that refuses a request's pull request header, or null when
// the header fits the role: the pr role must send one, as owner/repo/number,
// and no other role may.
function refusePullRequest(role: Role, header: string | null): Response | null {
  if ((role === "pr") !== (header !== null)) {
    return status(400, `${PR_HEADER} goes with a pr token, and only with one`);
  }
  if (header !== null && pullRequest(header) === null) {
    return status(400, `${PR_HEADER} must be owner/repo/number`);
  }
  return null;
}

async function get(keys: Namespace, env: CacheEnv): Promise<Response> {
  for (const key of keys.reads) {
    const object = await env.CACHE.get(key);
    if (object !== null) {
      return new Response(object.body, {
        headers: { "Content-Length": String(object.size) },
      });
    }
  }
  return status(404, "not found");
}

async function head(keys: Namespace, env: CacheEnv): Promise<Response> {
  for (const key of keys.reads) {
    const object = await env.CACHE.head(key);
    if (object !== null) {
      return new Response(null, {
        headers: { "Content-Length": String(object.size) },
      });
    }
  }
  return new Response(null, { status: 404 });
}

/**
 * The largest upload the cache stores, 64 MiB. An upload is read into memory
 * to check its digest. Outputs this large are copies of downloaded tool
 * binaries, which Bazel rebuilds with a local copy, and each version of one
 * would cost storage.
 */
export const MAX_UPLOAD_BYTES = 64 * 1024 * 1024;

/** The largest action result the cache stores. Real ones have a few KiB. */
export const MAX_RESULT_BYTES = 4 * 1024 * 1024;

function tooLarge(limit: number): Response {
  return status(413, `upload is larger than ${String(limit)} bytes`);
}

async function put(
  request: Request,
  kind: Kind,
  digest: string,
  keys: Namespace,
  env: CacheEnv,
): Promise<Response> {
  if (keys.write === null) {
    return status(403, "forbidden");
  }
  const limit = kind === "ac" ? MAX_RESULT_BYTES : MAX_UPLOAD_BYTES;
  if (Number(request.headers.get("Content-Length")) > limit) {
    return tooLarge(limit);
  }
  // A stored blob is the same bytes as any upload of it, so the write is
  // skipped: Bazel uploads every output, stored or not.
  if (kind === "cas" && (await env.CACHE.head(keys.write)) !== null) {
    return status(200, "");
  }
  const body = await request.arrayBuffer();
  if (body.byteLength > limit) {
    return tooLarge(limit);
  }
  // A blob is stored under its own digest, so any writer can add one
  // safely; an action cache entry can't be checked this way, so each
  // role writes only its own namespace.
  if (kind === "cas" && (await sha256Hex(body)) !== digest) {
    return status(400, "body does not match its digest");
  }
  await env.CACHE.put(keys.write, body);
  return status(200, "");
}

/**
 * Serves one Bazel HTTP cache request against `env`. It calls `onServed` once
 * it knows that the token and the headers are valid.
 */
export async function handle(
  request: Request,
  env: CacheEnv,
  onServed?: (served: Served) => void,
): Promise<Response> {
  const path = new URL(request.url).pathname;
  if (!PATH.test(path)) {
    return status(404, "not found");
  }
  const [, kind, digest] = path.split("/") as [string, Kind, string];
  const identity = await authorize(request.headers.get("Authorization"), env);
  if (identity === null) {
    return status(401, "unauthorized", { "WWW-Authenticate": "Bearer" });
  }
  const { role } = identity;
  const prHeader = request.headers.get(PR_HEADER);
  const refusal = refusePullRequest(role, prHeader);
  if (refusal !== null) {
    return refusal;
  }
  // Only the pr role reads the pull request; the others ignore it.
  const pr = prHeader === null ? null : pullRequest(prHeader);
  // A host names its repository in every request, and only lookups use it.
  const repoHeader = role === "read" ? request.headers.get(REPO_HEADER) : null;
  const named = repoHeader === null ? identity.repo : repository(repoHeader);
  const looksUp = kind === "ac" && request.method !== "PUT";
  if (looksUp && repoHeader !== null && named === null) {
    return status(400, `${REPO_HEADER} must be owner/repo`);
  }
  const repo = looksUp ? named : identity.repo;
  onServed?.({
    role,
    repo: pr === null ? named : pr.split("/").slice(0, 2).join("/"),
    kind,
  });
  const keys = namespace(role, kind, digest, pr, repo);
  switch (request.method) {
    case "GET":
      return get(keys, env);
    case "HEAD":
      return head(keys, env);
    case "PUT":
      return put(request, kind, digest, keys, env);
    default:
      return status(405, "method not allowed", { Allow: "GET, HEAD, PUT" });
  }
}
