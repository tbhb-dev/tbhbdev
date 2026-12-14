// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import createClient, { type ClientOptions } from "openapi-fetch";
import type { components, paths } from "./schema.d.ts";

export type { components, paths } from "./schema.d.ts";

/** A typed client of the web frontend backend. */
export function createBffClient(options: ClientOptions) {
  return createClient<paths>(options);
}

type HttpFailure =
  | "unauthenticated"
  | "forbidden"
  | "conflict"
  | "rate-limited"
  | "timeout"
  | "unavailable"
  | "http-error";

const httpFailures = new Map<number, HttpFailure>([
  [401, "unauthenticated"],
  [403, "forbidden"],
  [408, "timeout"],
  [409, "conflict"],
  [429, "rate-limited"],
  [502, "unavailable"],
  [503, "unavailable"],
  [504, "timeout"],
]);

type BffResult<T> =
  | { kind: "ok"; data: T }
  | { kind: HttpFailure; status: number }
  | { kind: "cancelled" | "timeout" | "network-error" | "invalid-response" };

// Calls sharing a loader's signal share its refresh deadline and retry.
const refreshes = new WeakMap<AbortSignal, { deadline: number; retried: boolean }>();

async function get<T>(
  path: keyof paths,
  signal: AbortSignal,
  isData: (body: unknown) => body is T,
): Promise<BffResult<T>> {
  const start = performance.now();
  const refresh = refreshes.get(signal) ?? { deadline: start + 5000, retried: false };
  refreshes.set(signal, refresh);
  const remaining = refresh.deadline - start;
  if (remaining <= 0) return { kind: "timeout" };

  const deadline = new AbortController();
  const requestSignal = AbortSignal.any([signal, deadline.signal]);
  const timer = setTimeout(() => {
    deadline.abort(new DOMException("Refresh timed out", "TimeoutError"));
  }, remaining);

  try {
    const client = createBffClient({
      baseUrl: globalThis.location.origin,
      credentials: "same-origin",
      mode: "same-origin",
    });
    const request = () => {
      requestSignal.throwIfAborted();
      return client.GET(path, { signal: requestSignal, parseAs: "stream" });
    };
    let { response } = await request();
    const retryAfter = response.headers.get("Retry-After") ?? "0";
    const delay = /^\d+$/.test(retryAfter)
      ? Number(retryAfter) * 1000
      : Math.max(0, Date.parse(retryAfter) - Date.now() || 0);
    // The BFF also uses 502 to mask upstream credential rejection.
    if (!refresh.retried && [429, 503, 504].includes(response.status) &&
        delay < refresh.deadline - performance.now()) {
      refresh.retried = true;
      await new Promise<void>((resolve) => {
        const wait = setTimeout(done, delay);
        function done() {
          clearTimeout(wait);
          requestSignal.removeEventListener("abort", done);
          resolve();
        }
        requestSignal.addEventListener("abort", done, { once: true });
      });
      ({ response } = await request());
    }
    requestSignal.throwIfAborted();
    if (!response.ok) {
      return {
        kind: httpFailures.get(response.status) ?? "http-error",
        status: response.status,
      };
    }
    const body: unknown = await response.json();
    return isData(body) ? { kind: "ok", data: body } : { kind: "invalid-response" };
  } catch (error) {
    if (requestSignal.aborted) {
      const reason: unknown = requestSignal.reason;
      const timedOut = reason instanceof DOMException && reason.name === "TimeoutError";
      return { kind: timedOut ? "timeout" : "cancelled" };
    }
    return { kind: error instanceof SyntaxError ? "invalid-response" : "network-error" };
  } finally {
    clearTimeout(timer);
  }
}

/** Read the backend versions during the refresh identified by signal. */
export function getVersion(signal: AbortSignal) {
  return get("/api/v1/version", signal, (body): body is components["schemas"]["Version"] => (
    typeof body === "object" && body !== null &&
    "version" in body && typeof body.version === "string" &&
    "apiVersion" in body && typeof body.apiVersion === "string"
  ));
}

/** Read the session during the refresh identified by signal. */
export function getMe(signal: AbortSignal) {
  return get("/api/v1/me", signal, (body): body is components["schemas"]["Me"] => (
    typeof body === "object" && body !== null &&
    "id" in body && typeof body.id === "string" &&
    "login" in body && typeof body.login === "string"
  ));
}
