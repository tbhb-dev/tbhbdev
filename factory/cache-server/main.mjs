// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Runs the cache server: one process per WORKERS, and a first process that
// restarts them, deletes expired and broken entries, and offers the numbers of
// all processes on METRICS_PORT. CONFIG_FILE is a JSON file with the tokens.

import cluster from "node:cluster";
import { readFileSync } from "node:fs";
import { check, DiskStore, sweep } from "./disk.mjs";
import { Metrics } from "./metrics.mjs";
import { serve } from "./server.mjs";

const {
  CONFIG_FILE = "/run/cache/config.json",
  DATA_DIR = "/data",
  PORT = "8080",
  METRICS_PORT = "9464",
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

const metrics = new Metrics();
const store = new DiskStore(DATA_DIR);

if (cluster.isPrimary) {
  cluster.on("message", (_, counts) => metrics.merge(counts));
  metrics.server().listen(Number(METRICS_PORT));
  // A counter has to be there with 0 first, or nobody sees its first event.
  metrics.add("worker_exits_total", {}, 0);
  for (const part of ["main", "pr"]) {
    metrics.add("incomplete_results_total", { part }, 0);
  }
  // The time of the last check, and before the first one, that of the start.
  metrics.set("check_finished_seconds", Date.now() / 1000);
  const measure = async () => {
    metrics.set("disk_free_bytes", await store.checkSpace(Number(MIN_FREE_BYTES)));
    metrics.set("disk_reserve_bytes", Number(MIN_FREE_BYTES));
  };
  await measure();
  setInterval(measure, 60_000);
  for (let i = 0; i < Number(WORKERS); i++) {
    cluster.fork();
  }
  cluster.on("exit", (worker, code) => {
    log({ event: "worker exited", pid: worker.process.pid, code });
    metrics.add("worker_exits_total");
    setTimeout(() => cluster.fork(), 1_000);
  });
  const clean = async () => {
    try {
      const expired = await sweep(DATA_DIR);
      log({ event: "sweep", removed: expired });
      metrics.add("expired_total", {}, expired);
      const { results, ...removed } = await check(DATA_DIR);
      log({ event: "check", results, removed });
      for (const [part, count] of Object.entries(removed)) {
        metrics.add("incomplete_results_total", { part }, count);
      }
      metrics.set("results", results);
      metrics.set("check_finished_seconds", Date.now() / 1000);
    } catch (error) {
      log({ event: "sweep failed", error: error.message });
    }
    setTimeout(clean, 6 * 3_600_000);
  };
  setTimeout(clean, 60_000);
} else {
  const server = serve({ ...config, CACHE: store }, { version: VERSION, metrics });
  await store.checkSpace(Number(MIN_FREE_BYTES));
  setInterval(() => store.checkSpace(Number(MIN_FREE_BYTES)), 60_000);
  setInterval(() => process.send(metrics.take()), 10_000);
  server.listen(Number(PORT));
}
