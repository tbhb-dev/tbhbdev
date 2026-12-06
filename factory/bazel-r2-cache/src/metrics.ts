// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { authorize } from "./auth.ts";

interface Config {
  readonly account: string;
  readonly apiToken: string;
  readonly scrapeToken: string;
  readonly environment: "stg" | "prd";
}

const OPERATIONS = ["reads", "hits", "misses", "writes"] as const;
type Counts = Record<(typeof OPERATIONS)[number], number> & {
  readonly namespace: string;
  readonly kind: string;
};
interface Storage {
  readonly objectCount: number;
  readonly payloadSize: number;
  readonly metadataSize: number;
}

/** Exposes Analytics Engine counts and an R2 storage snapshot for Alloy. */
export async function scrape(
  request: Request,
  secret: string | undefined,
): Promise<Response> {
  if (secret === undefined) {
    return new Response(null, { status: 404 });
  }
  try {
    const config = JSON.parse(secret) as Config;
    if (
      (await authorize(request.headers.get("Authorization"), {
        MAIN_TOKEN: config.scrapeToken,
      })) === null
    ) {
      return new Response(null, { status: 401 });
    }
    const api = "https://api.cloudflare.com/client/v4";
    const headers = { Authorization: `Bearer ${config.apiToken}` };
    const now = Date.now();
    // Give Analytics Engine time to ingest events and hold the epoch fixed
    // through midnight until the last minutes of the previous day are visible.
    const through = Math.floor(now / 1_000) - 300;
    const start = Math.floor(through / 86_400) * 86_400;
    const columns = OPERATIONS.map(
      (name, index) =>
        `sum(_sample_interval * double${String(index + 1)}) AS ${name}`,
    );
    const [counters, storage] = await Promise.all([
      fetch(`${api}/accounts/${config.account}/analytics_engine/sql`, {
        method: "POST",
        headers,
        body: `SELECT blob1 AS namespace, blob2 AS kind, ${columns.join(", ")}
FROM bazel_r2_cache_${config.environment}
WHERE timestamp >= toDateTime(${String(start)}) AND timestamp < toDateTime(${String(through)})
GROUP BY blob1, blob2`,
      }),
      fetch(`${api}/graphql`, {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({
          query: `{
  viewer {
    accounts(filter: {accountTag: ${JSON.stringify(config.account)}}) {
      r2StorageAdaptiveGroups(limit: 1, orderBy: [datetime_DESC], filter: {
        bucketName: "bazel-r2-cache-${config.environment}",
        datetime_geq: "${new Date(now - 86_400_000).toISOString()}"
      }) {
        dimensions { datetime }
        max { objectCount payloadSize metadataSize }
      }
    }
  }
}`,
        }),
      }),
    ]);
    if (!counters.ok || !storage.ok) {
      return new Response(null, { status: 502 });
    }
    const counts = await counters.json<{ data: Counts[] }>();
    // GraphQL errors can arrive with HTTP 200 and no data.
    const snapshot = await storage.json<{
      data: {
        viewer: { accounts: [{ r2StorageAdaptiveGroups: { max: Storage }[] }] };
      };
    }>();
    const lines: string[] = [];
    for (const operation of OPERATIONS) {
      const metric = `bazel_cache_${operation}_total`;
      lines.push(`# TYPE ${metric} counter`);
      for (const namespace of ["main", "pr", "repo"]) {
        for (const kind of ["ac", "cas"]) {
          const count = counts.data.find(
            (row) => row.namespace === namespace && row.kind === kind,
          );
          lines.push(
            `${metric}{namespace="${namespace}",kind="${kind}"} ${String(count?.[operation] ?? 0)}`,
          );
        }
      }
    }
    const sample = snapshot.data.viewer.accounts[0].r2StorageAdaptiveGroups[0];
    if (sample !== undefined) {
      const { objectCount, payloadSize, metadataSize } = sample.max;
      lines.push(
        "# TYPE bazel_cache_r2_objects gauge",
        `bazel_cache_r2_objects ${String(objectCount)}`,
      );
      lines.push(
        "# TYPE bazel_cache_r2_bytes gauge",
        `bazel_cache_r2_bytes ${String(payloadSize + metadataSize)}`,
      );
    }
    return new Response(`${lines.join("\n")}\n`, {
      headers: {
        "Cache-Control": "no-store",
        "Content-Type": "text/plain; version=0.0.4; charset=utf-8",
      },
    });
  } catch {
    return new Response(null, { status: 502 });
  }
}
