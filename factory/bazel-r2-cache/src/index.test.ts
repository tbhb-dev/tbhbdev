// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { afterEach, expect, it, vi } from "vitest";
import worker, { type Env } from "./index.ts";

const writeDataPoint = vi.fn();
const env: Env = {
  CACHE: { head: () => Promise.resolve(null) } as unknown as R2Bucket,
  CACHE_METRICS: { writeDataPoint },
  CF_VERSION_METADATA: { id: "test-version" },
  MAIN_TOKEN: "cache-secret",
};
const configured = {
  ...env,
  CACHE_METRICS_CONFIG: JSON.stringify({
    account: "account-id",
    apiToken: "analytics-secret",
    scrapeToken: "scrape-secret",
    environment: "prd",
  }),
};
const url = "https://cache.test/metrics";
const scrape = new Request(url, {
  headers: { Authorization: "Bearer scrape-secret" },
});
const counters = { data: [] };
const storage = {
  data: { viewer: { accounts: [{ r2StorageAdaptiveGroups: [] }] } },
};

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  writeDataPoint.mockClear();
});

it("scrapes weighted request counters and the latest R2 storage gauges", async () => {
  vi.useFakeTimers({ now: new Date("2026-12-01T00:03:00Z") });
  const counts = { reads: 18, hits: 12, misses: 6, writes: 2 };
  const max = { objectCount: 27, payloadSize: 45, metadataSize: 5 };
  const upstream = vi
    .fn<typeof fetch>()
    .mockResolvedValueOnce(
      Response.json({ data: [{ namespace: "pr", kind: "ac", ...counts }] }),
    )
    .mockResolvedValueOnce(
      Response.json({
        data: {
          viewer: {
            accounts: [{ r2StorageAdaptiveGroups: [{ max }] }],
          },
        },
      }),
    );
  vi.stubGlobal("fetch", upstream);

  const response = await worker.fetch(scrape, configured);
  expect(response.status).toBe(200);
  expect(response.headers.get("Cache-Control")).toBe("no-store");
  expect(response.headers.get("Content-Type")).toBe(
    "text/plain; version=0.0.4; charset=utf-8",
  );
  const body = await response.text();
  expect(body.split("\n")[0]).toBe("# TYPE bazel_cache_reads_total counter");
  for (const [operation, count] of Object.entries(counts)) {
    const metric = `bazel_cache_${operation}_total`;
    expect(body).toContain(
      `${metric}{namespace="pr",kind="ac"} ${String(count)}\n`,
    );
    expect(body).toContain(`${metric}{namespace="main",kind="ac"} 0\n`);
    expect(body).toContain(`${metric}{namespace="pr",kind="cas"} 0\n`);
    expect(body).toContain(`${metric}{namespace="repo",kind="cas"} 0\n`);
  }
  expect(body.match(/^bazel_cache_\w+_total\{/gm)).toHaveLength(24);
  expect(body).toContain(
    "# TYPE bazel_cache_r2_objects gauge\nbazel_cache_r2_objects 27\n",
  );
  expect(body).toContain(
    "# TYPE bazel_cache_r2_bytes gauge\nbazel_cache_r2_bytes 50\n",
  );
  expect(
    upstream.mock.calls.map(([target, init]) => [
      target,
      init?.method,
      init?.headers,
    ]),
  ).toEqual([
    [
      "https://api.cloudflare.com/client/v4/accounts/account-id/analytics_engine/sql",
      "POST",
      { Authorization: "Bearer analytics-secret" },
    ],
    [
      "https://api.cloudflare.com/client/v4/graphql",
      "POST",
      {
        Authorization: "Bearer analytics-secret",
        "Content-Type": "application/json",
      },
    ],
  ]);
  const sql = upstream.mock.calls[0]?.[1]?.body as string;
  expect(sql).toContain("FROM bazel_r2_cache_prd");
  expect(sql).toContain(
    "sum(_sample_interval * double1) AS reads, sum(_sample_interval * double2) AS hits",
  );
  expect(sql).toContain("timestamp >= toDateTime(1795996800)");
  expect(sql).toContain("timestamp < toDateTime(1796083080)");
  const { query: graph } = JSON.parse(
    upstream.mock.calls[1]?.[1]?.body as string,
  ) as { query: string };
  expect(graph).toContain('bucketName: "bazel-r2-cache-prd"');
  expect(graph).toContain('datetime_geq: "2026-11-30T00:03:00.000Z"');
  expect(graph).toContain("dimensions { datetime }");
});

it("keeps the scrape route disabled until configured and requires the scrape token", async () => {
  const upstream = vi.fn();
  vi.stubGlobal("fetch", upstream);
  expect((await worker.fetch(scrape, env)).status).toBe(404);
  expect((await worker.fetch(new Request(url), configured)).status).toBe(401);
  const cacheToken = new Request(url, {
    headers: { Authorization: "Bearer cache-secret" },
  });
  expect((await worker.fetch(cacheToken, configured)).status).toBe(401);
  expect(
    (await worker.fetch(new Request(url, { method: "POST" }), configured))
      .status,
  ).toBe(404);
  expect(upstream).not.toHaveBeenCalled();
});

it("reports failed upstream queries and omits unavailable storage snapshots", async () => {
  const upstream = vi
    .fn<typeof fetch>()
    .mockResolvedValueOnce(Response.json(counters, { status: 429 }))
    .mockResolvedValueOnce(Response.json(storage))
    .mockResolvedValueOnce(Response.json(counters))
    .mockResolvedValueOnce(Response.json(storage, { status: 429 }))
    .mockResolvedValueOnce(Response.json(counters))
    .mockResolvedValueOnce(
      Response.json({ errors: [{ message: "unavailable" }] }),
    )
    .mockResolvedValueOnce(Response.json(counters))
    .mockResolvedValueOnce(Response.json(storage));
  vi.stubGlobal("fetch", upstream);
  expect((await worker.fetch(scrape, configured)).status).toBe(502);
  expect((await worker.fetch(scrape, configured)).status).toBe(502);
  expect((await worker.fetch(scrape, configured)).status).toBe(502);
  const response = await worker.fetch(scrape, configured);
  expect(response.status).toBe(200);
  expect(await response.text()).not.toContain("bazel_cache_r2_");
});

it("writes datapoints only after metrics are configured", async () => {
  const request = new Request(`https://cache.test/cas/${"a".repeat(64)}`, {
    method: "HEAD",
    headers: { Authorization: "Bearer cache-secret" },
  });
  expect((await worker.fetch(request, env)).status).toBe(404);
  expect(writeDataPoint).not.toHaveBeenCalled();
  expect((await worker.fetch(request, configured)).status).toBe(404);
  expect(writeDataPoint).toHaveBeenCalledOnce();
});
