// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import type { Role } from "./auth.ts";

/** Bazel's two stores: the action cache and content-addressable storage. */
export type Kind = "ac" | "cas";

/** Where a role reads and writes. The server expires each prefix by its age. */
export interface Namespace {
  /** The keys to try for a read, in order; empty when nothing can be there. */
  readonly reads: readonly string[];
  /** The key to write, or null when the role can't write. */
  readonly write: string | null;
}

/**
 * The keys a role uses for one entry. `pr` is the pull request, as
 * `owner/repo/number` in lowercase, which only the pr role uses. `repo` is
 * `owner/repo` in lowercase: the one that a main token belongs to, or the one
 * that a read request names. Results are kept apart by repository, so
 * without one there's nothing of main's to read.
 */
export function namespace(
  role: Role,
  kind: Kind,
  digest: string,
  pr: string | null,
  repo: string | null = null,
): Namespace {
  if (role === "e2e") {
    const key = `e2e/${kind}/${digest}`;
    return { reads: [key], write: key };
  }
  // Blobs are one shared pool: the handler checks each upload's digest.
  if (kind === "cas") {
    const key = `cas/${digest}`;
    return { reads: [key], write: role === "read" ? null : key };
  }
  if (role === "pr") {
    if (pr === null) {
      return { reads: [], write: null };
    }
    const own = `ac/pr/${pr}/${digest}`;
    const prRepo = pr.split("/").slice(0, 2).join("/");
    return { reads: [own, `ac/main/${prRepo}/${digest}`], write: own };
  }
  if (repo === null) {
    return { reads: [], write: null };
  }
  const main = `ac/main/${repo}/${digest}`;
  return { reads: [main], write: role === "main" ? main : null };
}
