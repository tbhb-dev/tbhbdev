// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Runs the cache server: one process per WORKERS, and a first process that
// restarts them and deletes expired entries. CONFIG_FILE is a JSON file with
// the token secrets of the Worker and optional `s3` and `upstream`
// objects.

import cluster from "node:cluster";
import { readFileSync } from "node:fs";
import { DiskStore, sweep } from "./disk.mjs";
import { S3 } from "./s3.mjs";
import { serve } from "./server.mjs";
import { Upstream } from "./upstream.mjs";

const {
  CONFIG_FILE = "/run/cache/config.json",
  DATA_DIR = "/data",
  PORT = "8080",
  VERSION = "dev",
  WORKERS = "4",
  MIN_FREE_BYTES = String(2 * 1024 ** 4),
} = process.env;
const log = (line) => console.log(JSON.stringify(line));

let config;
try {
  config = JSON.parse(readFileSync(CONFIG_FILE, "utf8"));
} catch (error) {
  // The parser's message quotes the file, which holds tokens.
  log({ event: "config unusable", file: CONFIG_FILE, reason: error.code ?? "invalid JSON" });
  process.exit(1);
}

if (cluster.isPrimary) {
  for (let i = 0; i < Number(WORKERS); i++) {
    cluster.fork();
  }
  cluster.on("exit", (worker, code) => {
    log({ event: "worker exited", pid: worker.process.pid, code });
    setTimeout(() => cluster.fork(), 1_000);
  });
  const clean = async () => {
    try {
      log({ event: "sweep", removed: await sweep(DATA_DIR) });
    } catch (error) {
      log({ event: "sweep failed", error: error.message });
    }
    setTimeout(clean, 6 * 3_600_000);
  };
  setTimeout(clean, 60_000);
} else {
  const { s3, upstream: other, ...tokens } = config;
  const upstream = other ? new Upstream(other) : null;
  const store = new DiskStore(DATA_DIR, s3 ? new S3(s3) : null, { upstream });
  const server = serve({ ...tokens, CACHE: store }, { version: VERSION });
  await store.checkSpace(Number(MIN_FREE_BYTES));
  setInterval(() => store.checkSpace(Number(MIN_FREE_BYTES)), 60_000);
  setInterval(() => {
    log({ event: "totals", ...server.counts, copies: store.copies, upstream: upstream?.counts });
  }, 60_000);
  server.listen(Number(PORT));
}
