// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Serves the cache's request handler over HTTP.

import { createServer } from "node:http";
import { Readable } from "node:stream";
import { finished, pipeline } from "node:stream/promises";
import { constants, createZstdCompress } from "node:zlib";
import { repositories } from "./handler/src/auth.ts";
import { handle, MAX_UPLOAD_BYTES } from "./handler/src/cache.ts";
import { Metrics } from "./metrics.mjs";

/** Names the deployed commit in every response, which the deploy's check reads. */
const VERSION_HEADER = "Bazel-Cache-Version";

/**
 * What Node reports when a client hangs up, which depends on its version. Any
 * other error is the server's.
 */
const HUNG_UP = new Set([
  "ABORT_ERR",
  "ECONNRESET",
  "ERR_STREAM_PREMATURE_CLOSE",
  "ERR_STREAM_UNABLE_TO_PIPE",
]);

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
 * Whether to compress the blob that answers `req`. Files shrink to a third, and
 * both CI's line and the hosts' tunnel are slower than the compression.
 */
function compresses(req, size) {
  return (
    req.method === "GET" &&
    req.url.startsWith("/cas/") &&
    size >= 4096 &&
    Boolean(req.headers["accept-encoding"]?.includes("zstd"))
  );
}

/** A server for `env`, whose CACHE is a DiskStore. It counts into `metrics`. */
export function serve(
  env,
  { version = "dev", memory = 1024 ** 3, metrics = new Metrics() } = {},
) {
  const uploads = budget(Math.max(memory, MAX_UPLOAD_BYTES));
  const known = repositories(env);
  // Prometheus sees an increase only from a number that was there before.
  for (const cause of ["client", "server"]) {
    metrics.add("errors_total", { cause }, 0);
  }

  // `served` is null for a request that the handler refused right away. The
  // entries of the deploy's check don't count.
  function count(served, result, start, bytes) {
    if (served?.role === "e2e") {
      return;
    }
    const { role = "none", repo = null, kind = "none" } = served ?? {};
    // Any client can make up a name, and each new one would cost memory.
    const repository = known.has(repo) ? repo : "other";
    metrics.add("requests_total", { repository, role, kind, result });
    const direction = result === "hit" ? "read" : result === "stored" ? "written" : null;
    if (direction !== null) {
      metrics.add("bytes_total", { repository, direction }, bytes);
    }
    metrics.time("request_seconds", (performance.now() - start) / 1000, { kind, result });
  }

  async function answer(req, res) {
    if (req.url === "/healthz") {
      res.writeHead(200).end("ok");
      return;
    }
    const start = performance.now();
    const refuse = (status, text) => {
      res.writeHead(status).end(text);
      count(null, "refused", start, 0);
    };
    const length = Number(req.headers["content-length"]);
    if (req.method === "PUT" && !Number.isSafeInteger(length)) {
      refuse(411, "Content-Length is required");
      return;
    }
    if (req.method === "PUT" && env.CACHE.full) {
      refuse(507, "the cache's disk is full");
      return;
    }
    let held = null;
    let served = null;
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
        (request) => {
          served = request;
        },
      );
      const { status } = response;
      // The handler leaves the body of a blob that's already there. Bazel sends its
      // next request on a connection once it has the answer, even while this body is
      // still on its way. On a slow line, that request then times out.
      if (req.method === "PUT" && status === 200 && held === null) {
        await finished(req.resume());
      }
      const size = Number(response.headers.get("Content-Length") ?? 0);
      const zstd = status === 200 && compresses(req, size);
      let sent = zstd ? 0 : size;
      async function* tally(chunks) {
        for await (const chunk of chunks) {
          sent += chunk.length;
          yield chunk;
        }
      }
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
        sent = 0;
      } else if (zstd || size > 1024 * 1024) {
        const blob = Readable.fromWeb(response.body);
        const params = { [constants.ZSTD_c_compressionLevel]: 1 };
        const steps = zstd ? [createZstdCompress({ params }), tally] : [];
        try {
          await pipeline(blob, ...steps, res);
        } finally {
          // When the client is already gone, pipeline leaves the file open.
          blob.destroy();
        }
      } else {
        res.end(Buffer.from(await response.arrayBuffer()));
      }
      // The handler doesn't read the body of a blob that's already there.
      const upload = held === null ? "present" : "stored";
      const found = req.method === "PUT" ? upload : "hit";
      const result = { 200: found, 404: "miss" }[status] ?? "refused";
      count(served, result, start, held ?? sent);
    } finally {
      uploads.give(held ?? 0);
    }
  }

  const server = createServer((req, res) => {
    answer(req, res).catch((error) => {
      const gone = HUNG_UP.has(error.code);
      metrics.add("errors_total", { cause: gone ? "client" : "server" });
      if (!gone) {
        // An error's text can hold paths on the disk, so the log gets its code.
        const { code = error.name } = error;
        console.error(JSON.stringify({ event: "request failed", method: req.method, error: code }));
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
  return server;
}
