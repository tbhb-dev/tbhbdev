// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// The cache's store on a local disk, with an optional copy in an S3 store and
// an optional upstream cache to read from.
// Every read and write answers from the disk. A write is copied to S3 in the
// background, and S3 is read only for a key that the disk doesn't have, so a
// slow or absent S3 store never fails a request.

import { randomUUID } from "node:crypto";
import * as fs from "node:fs/promises";
import { dirname, join } from "node:path";
import { Readable } from "node:stream";
import { setTimeout } from "node:timers/promises";

const DAY = 86_400_000;
/** Files up to this size are read whole, which is faster than a stream. */
const SMALL = 1024 * 1024;

/**
 * How long each prefix keeps an entry after its last use, in days. Reading or
 * uploading a blob again renews it, and an action result only counts from its
 * upload. So a blob always outlives the action results that name it, which
 * builds that don't download every output rely on.
 */
export const KEEP_DAYS = {
  "cas/": 21,
  "ac/main/": 14,
  "ac/pr/": 7,
  "ac/host/": 7,
  "e2e/": 1,
};

// A file's status, or null when it doesn't exist.
async function stat(path) {
  try {
    return await fs.stat(path);
  } catch (error) {
    if (error.code === "ENOENT") {
      return null;
    }
    throw error;
  }
}

export class DiskStore {
  #root;
  #s3;
  #upstream;
  #queue = [];
  #copying = false;
  #pauseMs;
  #queueLimit;
  #retryMs;
  /** Set while the disk is short of space, which refuses uploads. */
  full = false;
  copies = { done: 0, failed: 0, dropped: 0 };

  constructor(
    root,
    s3 = null,
    { upstream = null, retryMs = 15_000, pauseMs = 250, queue = 100_000 } = {},
  ) {
    this.#root = root;
    this.#s3 = s3;
    this.#upstream = upstream;
    this.#retryMs = retryMs;
    this.#pauseMs = pauseMs;
    this.#queueLimit = queue;
  }

  // Keys come from namespace(), which only builds them from checked names.
  // Two digits of the digest make a folder, so no folder grows too large.
  #path(key) {
    return join(this.#root, key.replace(/([0-9a-f]{2})([0-9a-f]{62})$/, "$1/$2"));
  }

  async #stat(key) {
    const path = this.#path(key);
    const found = await stat(path);
    if (found === null) {
      return null;
    }
    if (key.startsWith("cas/") && Date.now() - found.mtimeMs > DAY) {
      await fs.utimes(path, new Date(), new Date());
    }
    return { path, size: found.size };
  }

  async #find(key) {
    const found = await this.#stat(key);
    if (found !== null) {
      return found;
    }
    for (const source of [this.#s3, this.#upstream]) {
      const copy = (await source?.get(key)) ?? null;
      if (copy !== null) {
        await this.#write(key, copy.body, copy.modified);
        // An action result would come back from S3 as if it were new, and
        // stay longer than the upstream keeps the blobs that it names.
        if (source === this.#upstream && key.startsWith("cas/")) {
          this.#enqueue(key);
        }
        return this.#stat(key);
      }
    }
    return null;
  }

  /** Looks at the disk alone, because every upload of a blob asks this first. */
  async head(key) {
    const found = await this.#stat(key);
    return found && { size: found.size };
  }

  async get(key) {
    const found = await this.#find(key);
    if (found === null) {
      return null;
    }
    if (found.size <= SMALL) {
      const body = await fs.readFile(found.path);
      return { body, size: body.byteLength };
    }
    const file = await fs.open(found.path);
    return { body: Readable.toWeb(file.createReadStream()), size: found.size };
  }

  async #write(key, value, modified) {
    const path = this.#path(key);
    const part = join(this.#root, "tmp", randomUUID());
    await fs.mkdir(dirname(part), { recursive: true });
    await fs.mkdir(dirname(path), { recursive: true });
    try {
      await fs.writeFile(part, value);
      if (modified !== undefined) {
        await fs.utimes(part, modified, modified);
      }
      await fs.rename(part, path);
    } catch (error) {
      await fs.rm(part, { force: true });
      throw error;
    }
  }

  async put(key, value) {
    await this.#write(key, value);
    this.#enqueue(key);
  }

  #enqueue(key) {
    if (this.#s3 === null || key.startsWith("e2e/")) {
      return;
    }
    // The queue holds keys, not bodies, so a slow S3 store costs no memory.
    if (this.#queue.length >= this.#queueLimit) {
      this.copies.dropped++;
      return;
    }
    this.#queue.push(key);
    this.#copy();
  }

  // One copy at a time with a pause after each, because the S3 store syncs every
  // object to the same disks. A failed copy waits and is tried again, so a
  // restart of that store loses nothing. A file that has expired is skipped.
  async #copy() {
    if (this.#copying) {
      return;
    }
    this.#copying = true;
    for (let key = this.#queue.shift(); key; key = this.#queue.shift()) {
      const body = await fs.readFile(this.#path(key)).catch(() => null);
      if (body === null) {
        continue;
      }
      try {
        await this.#s3.put(key, body);
        this.copies.done++;
        await setTimeout(this.#pauseMs);
      } catch {
        this.copies.failed++;
        this.#queue.unshift(key);
        await setTimeout(this.#retryMs);
      }
    }
    this.#copying = false;
  }

  /** Whether the disk has less than `bytes` free. */
  async checkSpace(bytes) {
    const { bavail, bsize } = await fs.statfs(this.#root);
    this.full = bavail * bsize < bytes;
  }
}

/** Deletes what KEEP_DAYS no longer keeps, and uploads that never finished. */
export async function sweep(root, now = Date.now()) {
  let removed = 0;
  for (const [prefix, days] of Object.entries({ ...KEEP_DAYS, "tmp/": 1 })) {
    const base = join(root, prefix);
    let folder;
    try {
      folder = await fs.opendir(base, { recursive: true });
    } catch (error) {
      if (error.code === "ENOENT") {
        continue;
      }
      throw error;
    }
    for await (const entry of folder) {
      if (!entry.isFile()) {
        continue;
      }
      const path = join(entry.parentPath, entry.name);
      const found = await stat(path);
      if (found !== null && now - found.mtimeMs > days * DAY) {
        await fs.rm(path, { force: true });
        removed++;
      }
    }
  }
  return removed;
}
