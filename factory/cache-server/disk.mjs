// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// The cache's store on a local disk, with an optional copy of its blobs in an
// S3 store.
// Every read and write answers from the disk. A blob is copied to S3 in the
// background, and S3 is read only for a blob that the disk doesn't have, so a
// slow or absent S3 store never fails a request. Action results stay on the
// disk alone, so one that's deleted there can't come back.

import { createHash, randomUUID } from "node:crypto";
import * as fs from "node:fs/promises";
import { dirname, join, sep } from "node:path";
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
  #queue = [];
  #copying = false;
  #pauseMs;
  #queueLimit;
  #retryMs;
  /** Set while the disk is short of space, which refuses uploads. */
  full = false;
  copies = { done: 0, failed: 0, dropped: 0 };

  constructor(root, s3 = null, { retryMs = 15_000, pauseMs = 250, queue = 100_000 } = {}) {
    this.#root = root;
    this.#s3 = s3;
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
    const copy = key.startsWith("cas/") ? await this.#s3?.get(key) : null;
    if (!copy) {
      return null;
    }
    await this.#write(key, copy);
    return this.#stat(key);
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

  async #write(key, value) {
    const path = this.#path(key);
    const part = join(this.#root, "tmp", randomUUID());
    await fs.mkdir(dirname(part), { recursive: true });
    await fs.mkdir(dirname(path), { recursive: true });
    try {
      await fs.writeFile(part, value);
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
    if (this.#s3 === null || !key.startsWith("cas/")) {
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

// The paths of all files below a folder, which doesn't have to exist.
async function* files(base) {
  let folder;
  try {
    folder = await fs.opendir(base, { recursive: true });
  } catch (error) {
    if (error.code === "ENOENT") {
      return;
    }
    throw error;
  }
  for await (const entry of folder) {
    if (entry.isFile()) {
      yield join(entry.parentPath, entry.name);
    }
  }
}

/** Deletes what KEEP_DAYS no longer keeps, and uploads that never finished. */
export async function sweep(root, now = Date.now()) {
  let removed = 0;
  for (const [prefix, days] of Object.entries({ ...KEEP_DAYS, "tmp/": 1 })) {
    for await (const path of files(join(root, prefix))) {
      const found = await stat(path);
      if (found !== null && now - found.mtimeMs > days * DAY) {
        await fs.rm(path, { force: true });
        removed++;
      }
    }
  }
  return removed;
}

/**
 * Deletes one repository's action results, those of its pull requests too, or
 * only the ones for one action. Returns how many it deleted.
 */
export async function forget(root, repository, action = "") {
  let removed = 0;
  for (const scope of ["main", "pr"]) {
    for await (const path of files(join(root, "ac", scope, repository))) {
      if (path.split(sep).slice(-2).join("").endsWith(action)) {
        await fs.rm(path, { force: true });
        removed++;
      }
    }
  }
  return removed;
}

// The fields of a Protobuf message that hold bytes, with their numbers.
function* fields(message) {
  let at = 0;
  const number = () => {
    let value = 0;
    for (let scale = 1; at < message.length; scale *= 128) {
      const byte = message[at++];
      value += (byte & 127) * scale;
      if (byte < 128) {
        break;
      }
    }
    return value;
  };
  while (at < message.length) {
    const tag = number();
    const kind = tag & 7;
    // Kind 0 is a number, 1 and 5 have a fixed length, and 2 names its length.
    if (kind === 0) {
      number();
      continue;
    }
    const length = { 1: 8, 5: 4 }[kind] ?? number();
    if (kind === 2) {
      yield [tag >>> 3, message.subarray(at, at + length)];
    }
    at += length;
  }
}

// What a message holds at a path of field numbers, each of which can repeat.
const values = (message, ...path) =>
  path.reduce(
    (found, number) =>
      found.flatMap((m) => [...fields(m)].filter(([n]) => n === number).map(([, v]) => v)),
    [message],
  );

// Bazel never uploads the empty blob.
const EMPTY = createHash("sha256").digest("hex");

/**
 * Deletes every action result that names a blob which the disk doesn't have,
 * directly or in a folder's listing. Bazel trusts such a result, and its build
 * fails later. The numbers are those of Bazel's remote execution API.
 */
export async function check(root) {
  const counts = { results: 0, removed: 0 };
  const present = new Set([EMPTY]);
  const blob = (digest) => join(root, "cas", digest.slice(0, 2), digest.slice(2));
  const read = (path) => fs.readFile(path).catch(() => Buffer.alloc(0));
  // A pull request can store any bytes as a result, so a digest can be a path.
  const valid = (digest) => /^[0-9a-f]{64}$/.test(digest);
  for await (const path of files(join(root, "ac"))) {
    counts.results++;
    const result = await read(path);
    const folders = values(result, 3, 3, 1).map(String);
    // Output files, and what the action printed.
    const named = [[2, 2, 1], [6, 1], [8, 1]].flatMap((at) => values(result, ...at));
    for (const folder of folders.filter(valid)) {
      const listing = await read(blob(folder));
      // The files of the folder and of each subfolder. A listing also has a
      // digest for each subfolder, which isn't a blob in the cache.
      named.push(...values(listing, 1, 1, 2, 1), ...values(listing, 2, 1, 2, 1));
    }
    for (const digest of [...folders, ...named.map(String)]) {
      if (!present.has(digest) && !(valid(digest) && (await stat(blob(digest))))) {
        await fs.rm(path, { force: true });
        counts.removed++;
        break;
      }
      present.add(digest);
    }
  }
  return counts;
}
