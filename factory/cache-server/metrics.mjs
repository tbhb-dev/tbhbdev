// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// The server's numbers in Prometheus's text format. Each process counts for
// itself and sends its counts to the first process, which adds them up. So the
// totals outlive a process that ends.

import { createServer } from "node:http";

/** Upper bounds in seconds. CI gives up on a request after 15. */
const BUCKETS = [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 15];

const type = (name) =>
  /_(bucket|sum|count)$/.test(name) ? "histogram" : name.endsWith("_total") ? "counter" : "gauge";

export class Metrics {
  // Each series by its full name with labels, such as `x_total{kind="ac"}`.
  // Callers pass label values from fixed lists, never from a request.
  #series = new Map();

  #key(name, labels) {
    const list = Object.entries(labels).map(([label, value]) => `${label}="${value}"`);
    return `bazel_cache_${name}${list.length > 0 ? `{${list.join(",")}}` : ""}`;
  }

  set(name, value, labels = {}) {
    this.#series.set(this.#key(name, labels), value);
  }

  add(name, labels = {}, value = 1) {
    this.merge([[this.#key(name, labels), value]]);
  }

  time(name, seconds, labels) {
    for (const bound of [...BUCKETS, "+Inf"]) {
      this.add(`${name}_bucket`, { ...labels, le: bound }, Number(!(seconds > bound)));
    }
    this.add(`${name}_sum`, labels, seconds);
    this.add(`${name}_count`, labels);
  }

  /** Hands over all counts and starts again from zero. */
  take() {
    const counts = [...this.#series];
    this.#series.clear();
    return counts;
  }

  merge(counts) {
    for (const [key, value] of counts) {
      this.#series.set(key, (this.#series.get(key) ?? 0) + value);
    }
  }

  text() {
    let last = "";
    let text = "";
    // The order of a histogram's buckets stays, from small to large.
    const order = ([key]) => key.replace(/,le="[^"]*"/, "");
    const series = [...this.#series].sort((a, b) => order(a).localeCompare(order(b), "en"));
    for (const [key, value] of series) {
      const name = key.split("{", 1)[0];
      const family = type(name) === "histogram" ? name.replace(/_[a-z]+$/, "") : name;
      if (family !== last) {
        text += `# TYPE ${family} ${type(name)}\n`;
        last = family;
      }
      text += `${key} ${value}\n`;
    }
    return text;
  }

  /** A server that answers every request with the numbers. */
  server() {
    return createServer((_, res) => {
      res.writeHead(200, { "Content-Type": "text/plain; version=0.0.4; charset=utf-8" });
      res.end(this.text());
    });
  }
}
