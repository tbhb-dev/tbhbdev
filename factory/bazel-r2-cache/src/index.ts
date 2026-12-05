// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { type CacheEnv, handle } from "./cache.ts";
import { scrape } from "./metrics.ts";

/**
 * The response header that names the Worker version that answered, so a
 * deploy's checks can confirm they reached the version they meant to test.
 */
export const VERSION_HEADER = "Bazel-Cache-Worker-Version";

/** The Worker's bindings: the R2 bucket, the token secrets, its version. */
export interface Env extends CacheEnv {
  readonly CACHE: R2Bucket;
  readonly CACHE_METRICS_CONFIG?: string;
  readonly CF_VERSION_METADATA: { readonly id: string };
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const secret = env.CACHE_METRICS_CONFIG;
    const response =
      request.method === "GET" && new URL(request.url).pathname === "/metrics"
        ? await scrape(request, secret)
        : await handle(
            request,
            secret === undefined ? { ...env, CACHE_METRICS: undefined } : env,
          );
    const headers = new Headers(response.headers);
    headers.set(VERSION_HEADER, env.CF_VERSION_METADATA.id);
    return new Response(response.body, { status: response.status, headers });
  },
} satisfies ExportedHandler<Env>;
