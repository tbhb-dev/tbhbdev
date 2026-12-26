// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Reads from another cache that speaks Bazel's HTTP protocol, such as the
// Worker, what this server doesn't have. CI writes there, so the hosts that
// use this server still get CI's results, and each one crosses the internet
// once.

import { createHash } from "node:crypto";
import { REPO_HEADER } from "../bazel-r2-cache/src/cache.ts";
import { KEEP_DAYS } from "./disk.mjs";

const DAY = 86_400_000;
// A blob, or an action result of main with its repository, if it has one.
const KEY = /^(?:cas|ac\/main(?:\/(?<repo>[^/]+\/[^/]+))?)\/(?<digest>[0-9a-f]{64})$/;

export class Upstream {
  #url;
  #token;
  #skipUntil = 0;
  counts = { hit: 0, miss: 0, failed: 0 };

  constructor({ url, token }) {
    this.#url = url;
    this.#token = token;
  }

  /** The entry, or null when it's absent there or that cache is down. */
  async get(key) {
    const match = KEY.exec(key);
    if (match === null || Date.now() < this.#skipUntil) {
      return null;
    }
    const { repo, digest } = match.groups;
    const kind = key.startsWith("cas/") ? "cas" : "ac";
    try {
      const response = await fetch(new URL(`/${kind}/${digest}`, this.#url), {
        signal: AbortSignal.timeout(60_000),
        headers: {
          Authorization: `Bearer ${this.#token}`,
          ...(repo && { [REPO_HEADER]: repo }),
        },
      });
      const body = Buffer.from(await response.arrayBuffer());
      if (response.status === 404) {
        this.counts.miss++;
        return null;
      }
      const sound =
        kind === "ac" || createHash("sha256").update(body).digest("hex") === digest;
      if (!response.ok || !sound) {
        throw new Error("not usable");
      }
      this.counts.hit++;
      // Blobs may expire there at any time, so an action result that names
      // them is only kept for a day.
      const modified = new Date(Date.now() - (KEEP_DAYS["ac/main/"] - 1) * DAY);
      return { body, modified: kind === "ac" ? modified : new Date() };
    } catch {
      this.counts.failed++;
      this.#skipUntil = Date.now() + 30_000;
      return null;
    }
  }
}
