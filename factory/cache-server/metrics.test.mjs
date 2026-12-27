// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { expect, test } from "vitest";
import { Metrics } from "./metrics.mjs";

test("adds up what several processes hand over", () => {
  const [all, one, two] = [new Metrics(), new Metrics(), new Metrics()];
  one.add("requests_total", { kind: "ac" });
  two.add("requests_total", { kind: "ac" }, 2);
  two.add("exits_total");
  all.merge(one.take());
  all.merge(two.take());
  all.merge(two.take());
  all.set("results", 7);
  all.set("results", 5);
  expect(all.text()).toBe(
    [
      "# TYPE bazel_cache_exits_total counter",
      "bazel_cache_exits_total 1",
      "# TYPE bazel_cache_requests_total counter",
      'bazel_cache_requests_total{kind="ac"} 3',
      "# TYPE bazel_cache_results gauge",
      "bazel_cache_results 5",
      "",
    ].join("\n"),
  );
});

test("counts a time in each bucket that it fits", () => {
  const metrics = new Metrics();
  for (const seconds of [0.005, 0.3, 20]) {
    metrics.time("request_seconds", seconds, { kind: "ac" });
  }
  metrics.time("request_seconds", 1, { kind: "cas" });
  const lines = metrics.text().trim().split("\n");
  // The format wants each histogram's buckets together, from small to large.
  expect(lines.flatMap((l) => l.match(/kind="(?:ac|cas)",le="[^"]+/) ?? [])).toEqual(
    ["ac", "cas"].flatMap((kind) =>
      [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 15, "+Inf"].map(
        (le) => `kind="${kind}",le="${le}`,
      ),
    ),
  );
  expect(lines[0]).toBe("# TYPE bazel_cache_request_seconds histogram");
  const bucket = (le) =>
    Number(lines.find((l) => l.includes(`_bucket{kind="ac",le="${le}"}`)).split(" ")[1]);
  expect(["0.005", "0.25", "0.5", "15", "+Inf"].map(bucket)).toEqual([1, 1, 2, 2, 3]);
  expect(lines).toContain('bazel_cache_request_seconds_count{kind="ac"} 3');
  expect(lines).toContain('bazel_cache_request_seconds_sum{kind="ac"} 20.305');
  expect(lines.filter((l) => l.startsWith("#"))).toHaveLength(1);
});

test("offers the numbers over HTTP", async () => {
  const metrics = new Metrics();
  metrics.add("exits_total");
  const server = metrics.server();
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  const response = await fetch(`http://127.0.0.1:${server.address().port}/metrics`);
  expect(response.headers.get("Content-Type")).toMatch(/^text\/plain; version=0\.0\.4/);
  expect(await response.text()).toBe(metrics.text());
  server.close();
});
