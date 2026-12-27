// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Serves the Worker's request handler from Node, so tokens, namespaces and
// digest checks are the same code in both places.

import { createServer } from "node:http";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { constants, createZstdCompress } from "node:zlib";
import { authorize } from "../bazel-r2-cache/src/auth.ts";
import { handle, MAX_UPLOAD_BYTES } from "../bazel-r2-cache/src/cache.ts";
import { VERSION_HEADER } from "../bazel-r2-cache/src/index.ts";

/** Lets uploads hold at most `bytes` of memory together; the rest wait. */
export function budget(bytes) {
  let free = bytes;
  const waiting = [];
  const next = () => {
    while (waiting.length > 0 && waiting[0].n <= free) {
      const { n, start } = waiting.shift();
      free -= n;
      start();
    }
  };
  return {
    take: (n) =>
      new Promise((start) => {
        waiting.push({ n, start });
        next();
      }),
    give: (n) => {
      free += n;
      next();
    },
  };
}

async function read(req, length) {
  const body = Buffer.allocUnsafe(length);
  let at = 0;
  // Node ends the body at its Content-Length, and throws if it's cut short.
  for await (const chunk of req) {
    at += chunk.copy(body, at);
  }
  return body;
}

/**
 * Whether to compress the blob that answers `req`. Bazel asks everywhere, but
 * only CI's runners fetch over a slow line, and their files shrink to a third.
 */
async function compresses(req, size, env) {
  if (
    req.method !== "GET" ||
    !req.url.startsWith("/cas/") ||
    size < 4096 ||
    !req.headers["accept-encoding"]?.includes("zstd")
  ) {
    return false;
  }
  const { role } = await authorize(req.headers.authorization, env);
  return role !== "read" && role !== "host";
}

/** A server for `env`, whose CACHE is a DiskStore. `counts` totals its answers. */
export function serve(env, { version = "dev", memory = 1024 ** 3 } = {}) {
  const uploads = budget(Math.max(memory, MAX_UPLOAD_BYTES));
  const counts = { hit: 0, miss: 0, put: 0, refused: 0, error: 0, bytes: 0 };

  async function answer(req, res) {
    if (req.url === "/healthz") {
      res.writeHead(200).end("ok");
      return;
    }
    const length = Number(req.headers["content-length"]);
    if (req.method === "PUT" && !Number.isSafeInteger(length)) {
      res.writeHead(411).end("Content-Length is required");
      return;
    }
    if (req.method === "PUT" && env.CACHE.full) {
      res.writeHead(507).end("the cache's disk is full");
      return;
    }
    let held = 0;
    try {
      // The handler reads a body only after it has checked token and size.
      const response = await handle(
        {
          url: `http://cache${req.url}`,
          method: req.method,
          headers: new Headers(req.headers),
          arrayBuffer: async () => {
            await uploads.take(length);
            held = length;
            return read(req, length);
          },
        },
        env,
      );
      const { status } = response;
      if (status === 200) {
        counts[req.method === "PUT" ? "put" : "hit"]++;
      } else {
        counts[status === 404 ? "miss" : "refused"]++;
      }
      const size = Number(response.headers.get("Content-Length") ?? 0);
      const zstd = status === 200 && (await compresses(req, size, env));
      if (zstd) {
        response.headers.delete("Content-Length");
        response.headers.set("Content-Encoding", "zstd");
      }
      res.writeHead(status, {
        ...Object.fromEntries(response.headers),
        [VERSION_HEADER]: version,
      });
      if (response.body === null || req.method === "HEAD") {
        res.end();
      } else if (zstd) {
        const params = { [constants.ZSTD_c_compressionLevel]: 1 };
        await pipeline(Readable.fromWeb(response.body), createZstdCompress({ params }), res);
      } else if (size > 1024 * 1024) {
        await pipeline(Readable.fromWeb(response.body), res);
      } else {
        res.end(Buffer.from(await response.arrayBuffer()));
      }
      counts.bytes += req.method === "GET" ? size : 0;
    } finally {
      uploads.give(held);
    }
  }

  const server = createServer((req, res) => {
    answer(req, res).catch((error) => {
      counts.error++;
      if (!req.destroyed && error.code !== "ERR_STREAM_PREMATURE_CLOSE") {
        console.error(`${req.method} failed: ${error.message}`);
      }
      if (res.headersSent) {
        res.destroy();
      } else {
        res.writeHead(500).end("error");
      }
    });
  });
  // Bazel reuses idle connections, so close them later than it does.
  server.keepAliveTimeout = 120_000;
  return Object.assign(server, { counts });
}
