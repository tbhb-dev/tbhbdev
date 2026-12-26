// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// The cache's store on a local disk.

import { randomUUID } from "node:crypto";
import * as fs from "node:fs/promises";
import { dirname, join } from "node:path";
import { Readable } from "node:stream";

/** Files up to this size are read whole, which is faster than a stream. */
const SMALL = 1024 * 1024;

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
  /** Set while the disk is short of space, which refuses uploads. */
  full = false;

  constructor(root) {
    this.#root = root;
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
    return { path, size: found.size };
  }

  async head(key) {
    const found = await this.#stat(key);
    return found && { size: found.size };
  }

  async get(key) {
    const found = await this.#stat(key);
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

  async put(key, value) {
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

  /** Whether the disk has less than `bytes` free. */
  async checkSpace(bytes) {
    const { bavail, bsize } = await fs.statfs(this.#root);
    this.full = bavail * bsize < bytes;
  }
}
