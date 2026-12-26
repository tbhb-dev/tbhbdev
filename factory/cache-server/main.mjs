// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Runs the cache server: one process per WORKERS, and a first process that
// restarts them. CONFIG_FILE is a JSON file with
// the token secrets of the Worker.

import cluster from "node:cluster";
import { readFileSync } from "node:fs";
import { DiskStore } from "./disk.mjs";
import { serve } from "./server.mjs";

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
} else {
  const store = new DiskStore(DATA_DIR);
  const server = serve({ ...config, CACHE: store }, { version: VERSION });
  await store.checkSpace(Number(MIN_FREE_BYTES));
  setInterval(() => store.checkSpace(Number(MIN_FREE_BYTES)), 60_000);
  setInterval(() => log({ event: "totals", ...server.counts }), 60_000);
  server.listen(Number(PORT));
}
