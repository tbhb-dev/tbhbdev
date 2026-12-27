// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  type CacheEnv,
  handle,
  MAX_RESULT_BYTES,
  MAX_UPLOAD_BYTES,
  PR_HEADER,
  REPO_HEADER,
} from "./cache.ts";
import { sha256Hex } from "./digest.ts";
import worker, { type Env, VERSION_HEADER } from "./index.ts";
import { MemoryStore } from "./testing.ts";

// SHA-256 of "hello".
const HELLO =
  "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824";
const OTHER = "a".repeat(64);

let store: MemoryStore;
let env: CacheEnv;

beforeEach(() => {
  store = new MemoryStore();
  env = {
    CACHE: store,
    READ_TOKENS: "read-secret",
    HOST_TOKENS: "host-secret",
    MAIN_TOKEN: "main-secret",
    PR_TOKEN: "pr-secret",
    E2E_TOKEN: "e2e-secret",
    REPO_MAIN_TOKENS: "o/r=r-secret, o/q=q-secret",
  };
});

interface Options {
  readonly token?: string | null;
  readonly body?: string;
  readonly pr?: string;
  readonly repo?: string;
}

function request(method: string, path: string, options: Options = {}) {
  const headers = new Headers();
  const token = options.token === undefined ? "main-secret" : options.token;
  if (token !== null) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  if (options.pr !== undefined) {
    headers.set(PR_HEADER, options.pr);
  }
  if (options.repo !== undefined) {
    headers.set(REPO_HEADER, options.repo);
  }
  const init: RequestInit = { method, headers };
  if (options.body !== undefined) {
    init.body = options.body;
  }
  return new Request(`https://cache.test${path}`, init);
}

function put(key: string, text: string): void {
  store.objects.set(key, new TextEncoder().encode(text));
}

function stored(key: string): string | undefined {
  const value = store.objects.get(key);
  return value === undefined ? undefined : new TextDecoder().decode(value);
}

describe("cache counters", () => {
  it("records one read and hit, a write, and a read and miss", async () => {
    const writeDataPoint = vi.fn();
    const measured = { ...env, CACHE_METRICS: { writeDataPoint } };
    put(`ac/main/${HELLO}`, "hello");
    await handle(request("GET", `/ac/${HELLO}`), measured);
    await handle(request("PUT", `/ac/${OTHER}`, { body: "result" }), measured);
    await handle(request("HEAD", `/cas/${HELLO}`), measured);

    expect(writeDataPoint.mock.calls).toEqual([
      [{ indexes: ["main"], blobs: ["main", "ac"], doubles: [1, 1, 0, 0] }],
      [{ indexes: ["main"], blobs: ["main", "ac"], doubles: [0, 0, 0, 1] }],
      [{ indexes: ["main"], blobs: ["main", "cas"], doubles: [1, 0, 1, 0] }],
    ]);
  });

  it("keeps only the namespace class across fallback reads and shared blobs", async () => {
    const writeDataPoint = vi.fn();
    const measured = { ...env, CACHE_METRICS: { writeDataPoint } };
    put(`ac/main/o/r/${HELLO}`, "hello");
    for (const pr of ["o/r/42", "o/q/99"]) {
      await handle(
        request("HEAD", `/ac/${HELLO}`, { token: "pr-secret", pr }),
        measured,
      );
    }
    await handle(
      request("PUT", `/cas/${HELLO}`, { token: "r-secret", body: "hello" }),
      measured,
    );
    expect(writeDataPoint.mock.calls).toEqual([
      [{ indexes: ["pr"], blobs: ["pr", "ac"], doubles: [1, 1, 0, 0] }],
      [{ indexes: ["pr"], blobs: ["pr", "ac"], doubles: [1, 0, 1, 0] }],
      [{ indexes: ["repo"], blobs: ["repo", "cas"], doubles: [0, 0, 0, 1] }],
    ]);
  });

  it("leaves duplicate uploads, refusals, and deployment checks out of counters", async () => {
    const writeDataPoint = vi.fn();
    const measured = { ...env, CACHE_METRICS: { writeDataPoint } };
    put(`cas/${HELLO}`, "hello");
    await handle(request("PUT", `/cas/${HELLO}`, { body: "hello" }), measured);
    await handle(request("PUT", `/cas/${OTHER}`, { body: "hello" }), measured);
    await handle(request("GET", `/cas/${HELLO}`, { token: null }), measured);
    await handle(
      request("PUT", `/cas/${HELLO}`, { token: "e2e-secret", body: "hello" }),
      measured,
    );
    expect(writeDataPoint).not.toHaveBeenCalled();
  });

  it("keeps serving cache requests when recording fails", async () => {
    const warning = vi
      .spyOn(console, "warn")
      .mockImplementation(() => undefined);
    const writeDataPoint = vi.fn(() => {
      throw new Error("metrics unavailable");
    });
    try {
      await handle(request("HEAD", `/cas/${HELLO}`), env);
      expect(warning).not.toHaveBeenCalled();
      const response = await handle(request("GET", `/cas/${HELLO}`), {
        ...env,
        CACHE_METRICS: { writeDataPoint },
      });
      expect(response.status).toBe(404);
      expect(warning).toHaveBeenCalledWith(
        "Bazel cache metrics recording failed",
      );
    } finally {
      warning.mockRestore();
    }
  });
});

describe("routing", () => {
  it.each([
    "/",
    "/cas",
    `/blob/${HELLO}`,
    `/cas/${HELLO.slice(1)}`,
    `/cas/${HELLO}0`,
    `/cas/${HELLO.toUpperCase()}`,
    `/cas/${"g".repeat(64)}`,
    `/cas/${HELLO}/extra`,
    `/x/cas/${HELLO}`,
    `/ac/main/${HELLO}`,
  ])("doesn't serve %s", async (path) => {
    // An authorized write, so a path that slipped through would store
    // something or fail differently.
    const response = await handle(request("PUT", path, { body: "hello" }), env);
    expect(response.status).toBe(404);
    expect(await response.text()).toBe("not found");
    expect(store.objects.size).toBe(0);
  });

  it("asks for a bearer token", async () => {
    const response = await handle(
      request("GET", `/cas/${HELLO}`, { token: null }),
      env,
    );
    expect(response.status).toBe(401);
    expect(response.headers.get("WWW-Authenticate")).toBe("Bearer");
    expect(await response.text()).toBe("unauthorized");
  });

  it("allows only GET, HEAD and PUT", async () => {
    const response = await handle(request("DELETE", `/cas/${HELLO}`), env);
    expect(response.status).toBe(405);
    expect(response.headers.get("Allow")).toBe("GET, HEAD, PUT");
    expect(await response.text()).toBe("method not allowed");
  });
});

describe("the pull request header", () => {
  it("is required with a pr token", async () => {
    const response = await handle(
      request("GET", `/ac/${HELLO}`, { token: "pr-secret" }),
      env,
    );
    expect(response.status).toBe(400);
    expect(await response.text()).toBe(
      `${PR_HEADER} goes with a pr token, and only with one`,
    );
  });

  it.each(["read-secret", "main-secret", "host-secret", "e2e-secret"])(
    "is refused with %s",
    async (token) => {
      const response = await handle(
        request("GET", `/ac/${HELLO}`, { token, pr: "o/r/42" }),
        env,
      );
      expect(response.status).toBe(400);
      expect(await response.text()).toBe(
        `${PR_HEADER} goes with a pr token, and only with one`,
      );
    },
  );

  it.each([
    "42",
    "o/r",
    "o/r/0",
    "o/r/042",
    "o/r/-1",
    "o/r/4.2",
    "o/r/1234567890",
    "o/r/4 2",
    "o/r/42/x",
    "o//42",
    "/r/42",
    "-o/r/42",
    "o.x/r/42",
    `${"o".repeat(40)}/r/42`,
    `o/${"r".repeat(101)}/42`,
    "o/./42",
    "o/../42",
    "o/r#1/42",
    "",
  ])("must be owner/repo/number, not %j", async (pr) => {
    const response = await handle(
      request("PUT", `/ac/${HELLO}`, { token: "pr-secret", pr, body: "x" }),
      env,
    );
    expect(response.status).toBe(400);
    expect(await response.text()).toBe(
      `${PR_HEADER} must be owner/repo/number`,
    );
    expect(store.objects.size).toBe(0);
  });

  it("accepts nine digits", async () => {
    const response = await handle(
      request("PUT", `/ac/${HELLO}`, {
        token: "pr-secret",
        pr: "o/r/123456789",
        body: "x",
      }),
      env,
    );
    expect(response.status).toBe(200);
    expect(stored(`ac/pr/o/r/123456789/${HELLO}`)).toBe("x");
  });

  it("files the entry under the repository in lowercase", async () => {
    const response = await handle(
      request("PUT", `/ac/${HELLO}`, {
        token: "pr-secret",
        pr: "TBHB-dev/.Bazel_R2-cache/7",
        body: "x",
      }),
      env,
    );
    expect(response.status).toBe(200);
    expect(stored(`ac/pr/tbhb-dev/.bazel_r2-cache/7/${HELLO}`)).toBe("x");
  });

  it("keeps the same number in two repositories apart", async () => {
    put(`ac/pr/o/a/3/${HELLO}`, "repository a");
    put(`ac/main/${HELLO}`, "main");
    const get = await handle(
      request("GET", `/ac/${HELLO}`, { token: "pr-secret", pr: "o/b/3" }),
      env,
    );
    expect(await get.text()).toBe("main");
  });
});

describe("the repository header", () => {
  describe.each(["read-secret", "host-secret"])("with %s", (token) => {
    it.each(["o/r", "O/R"])("reads %s's main entry first", async (repo) => {
      put(`ac/main/o/r/${HELLO}`, "entry");
      put(`ac/main/${HELLO}`, "shared");
      put(`ac/host/${HELLO}`, "host");
      const get = await handle(
        request("GET", `/ac/${HELLO}`, { token, repo }),
        env,
      );
      expect(get.status).toBe(200);
      expect(await get.text()).toBe("entry");
      const head = await handle(
        request("HEAD", `/ac/${HELLO}`, { token, repo }),
        env,
      );
      expect(head.status).toBe(200);
      expect(head.headers.get("Content-Length")).toBe("5");
      expect(await head.text()).toBe("");
    });

    it.each(["o/unknown", "o/q"])(
      "misses for %s when only o/r has an entry",
      async (repo) => {
        put(`ac/main/o/r/${HELLO}`, "entry");
        const get = await handle(
          request("GET", `/ac/${HELLO}`, { token, repo }),
          env,
        );
        expect(get.status).toBe(404);
        expect(await get.text()).toBe("not found");
        const head = await handle(
          request("HEAD", `/ac/${HELLO}`, { token, repo }),
          env,
        );
        expect(head.status).toBe(404);
      },
    );

    it("uses the first repository when the header comes twice", async () => {
      put(`ac/main/o/r/${HELLO}`, "first");
      put(`ac/main/o/q/${HELLO}`, "second");
      const headers = new Headers({ Authorization: `Bearer ${token}` });
      headers.append(REPO_HEADER, "o/r");
      headers.append(REPO_HEADER, "o/q");
      const get = await handle(
        new Request(`https://cache.test/ac/${HELLO}`, { headers }),
        env,
      );
      expect(await get.text()).toBe("first");
    });

    it("keeps pull request entries private to the pull request role", async () => {
      put(`ac/pr/o/r/42/${HELLO}`, "pull request");
      const get = await handle(
        request("GET", `/ac/${HELLO}`, { token, repo: "o/r" }),
        env,
      );
      expect(get.status).toBe(404);
    });

    it("falls back to the shared main entry", async () => {
      put(`ac/main/${HELLO}`, "shared");
      put(`ac/host/${HELLO}`, "host");
      const get = await handle(
        request("GET", `/ac/${HELLO}`, { token, repo: "o/unknown" }),
        env,
      );
      expect(await get.text()).toBe("shared");
    });

    it.each([
      "o",
      "o/r/42",
      "o/.",
      "o/..",
      "",
      "../x",
      "-o/r",
      "o.x/r",
      "/r",
      "o/",
      "o/r#1",
      `${"o".repeat(40)}/r`,
      `o/${"r".repeat(101)}`,
    ])("refuses repository %j", async (repo) => {
      const response = await handle(
        request("GET", `/ac/${HELLO}`, { token, repo }),
        env,
      );
      expect(response.status).toBe(400);
      expect(await response.text()).toBe(
        "Bazel-Cache-Repository must be owner/repo",
      );
    });

    it.each(["o/r", "o/..", "o"])(
      "ignores the header %j on upload",
      async (repo) => {
        const response = await handle(
          request("PUT", `/ac/${HELLO}`, { token, repo, body: "x" }),
          env,
        );
        if (token === "host-secret") {
          expect(response.status).toBe(200);
          expect(stored(`ac/host/${HELLO}`)).toBe("x");
        } else {
          expect(response.status).toBe(403);
          expect(await response.text()).toBe("forbidden");
        }
      },
    );

    it.each(["o/r", "o/.."])("ignores the blob header %j", async (repo) => {
      put(`cas/${HELLO}`, "hello");
      const response = await handle(
        request("GET", `/cas/${HELLO}`, { token, repo }),
        env,
      );
      expect(response.status).toBe(200);
      expect(response.headers.get("Content-Length")).toBe("5");
      expect(await response.text()).toBe("hello");
    });
  });

  it("accepts a 39-character owner and a 100-character repository", async () => {
    const repo = `0${"o-".repeat(18)}o1/.0${"r_-".repeat(32)}rr`;
    put(`ac/main/${repo}/${HELLO}`, "entry");
    const response = await handle(
      request("GET", `/ac/${HELLO}`, { token: "read-secret", repo }),
      env,
    );
    expect(response.status).toBe(200);
    expect(await response.text()).toBe("entry");
  });

  it("falls back to the hosts' entry for a host", async () => {
    put(`ac/host/${HELLO}`, "host");
    const get = await handle(
      request("GET", `/ac/${HELLO}`, {
        token: "host-secret",
        repo: "o/unknown",
      }),
      env,
    );
    expect(await get.text()).toBe("host");
  });

  it.each(["ac", "cas"])("keeps a read token from writing %s", async (kind) => {
    const response = await handle(
      request("PUT", `/${kind}/${HELLO}`, {
        token: "read-secret",
        repo: "o/r",
        body: "hello",
      }),
      env,
    );
    expect(response.status).toBe(403);
    expect(store.objects.size).toBe(0);
  });

  it("keeps a host's write in the host action cache", async () => {
    const main = `ac/main/o/r/${HELLO}`;
    const host = `ac/host/${HELLO}`;
    put(main, "entry");
    const response = await handle(
      request("PUT", `/ac/${HELLO}`, {
        token: "host-secret",
        repo: "o/r",
        body: "host",
      }),
      env,
    );
    expect(response.status).toBe(200);
    expect([...store.objects.keys()]).toEqual([main, host]);
    expect(stored(main)).toBe("entry");
    expect(stored(host)).toBe("host");
  });

  it("keeps a host's blob write in the shared pool", async () => {
    const response = await handle(
      request("PUT", `/cas/${HELLO}`, {
        token: "host-secret",
        repo: "o/..",
        body: "hello",
      }),
      env,
    );
    expect(response.status).toBe(200);
    expect([...store.objects.keys()]).toEqual([`cas/${HELLO}`]);
    expect(stored(`cas/${HELLO}`)).toBe("hello");
  });

  it.each([
    ["main-secret", undefined, `ac/main/${HELLO}`],
    ["r-secret", undefined, `ac/main/o/r/${HELLO}`],
    ["pr-secret", "o/r/42", `ac/pr/o/r/42/${HELLO}`],
    ["e2e-secret", undefined, `e2e/ac/${HELLO}`],
  ])("does not affect requests with %s", async (token, pr, key) => {
    const options = pr === undefined ? { token } : { token, pr };
    const write = await handle(
      request("PUT", `/ac/${HELLO}`, {
        ...options,
        repo: "o/q",
        body: "entry",
      }),
      env,
    );
    expect(write.status).toBe(200);
    expect([...store.objects.keys()]).toEqual([key]);
    const read = await handle(
      request("GET", `/ac/${HELLO}`, { ...options, repo: "o/.." }),
      env,
    );
    expect(read.status).toBe(200);
    expect(await read.text()).toBe("entry");
  });
});

describe("reads", () => {
  it("serves a blob with its length", async () => {
    put(`cas/${HELLO}`, "hello");
    const response = await handle(
      request("GET", `/cas/${HELLO}`, { token: "read-secret" }),
      env,
    );
    expect(response.status).toBe(200);
    expect(response.headers.get("Content-Length")).toBe("5");
    expect(await response.text()).toBe("hello");
  });

  it("serves main's action cache to a read token", async () => {
    put(`ac/main/${HELLO}`, "entry");
    const response = await handle(
      request("GET", `/ac/${HELLO}`, { token: "read-secret" }),
      env,
    );
    expect(await response.text()).toBe("entry");
  });

  it("answers 404 for a missing entry", async () => {
    put(`ac/pr/o/r/1/${HELLO}`, "elsewhere");
    const response = await handle(
      request("GET", `/ac/${HELLO}`, { token: "read-secret" }),
      env,
    );
    expect(response.status).toBe(404);
    expect(await response.text()).toBe("not found");
  });

  it("answers HEAD with the length and no body", async () => {
    put(`ac/main/${HELLO}`, "entry");
    const response = await handle(request("HEAD", `/ac/${HELLO}`), env);
    expect(response.status).toBe(200);
    expect(response.headers.get("Content-Length")).toBe("5");
    expect(await response.text()).toBe("");
  });

  it("answers HEAD for a missing entry with 404", async () => {
    const response = await handle(request("HEAD", `/cas/${HELLO}`), env);
    expect(response.status).toBe(404);
    expect(await response.text()).toBe("");
  });

  it("gives a pull request its own entry before main's", async () => {
    put(`ac/pr/o/r/7/${HELLO}`, "own");
    put(`ac/main/${HELLO}`, "main");
    const pr = { token: "pr-secret", pr: "o/r/7" };
    const get = await handle(request("GET", `/ac/${HELLO}`, pr), env);
    expect(await get.text()).toBe("own");
    const head = await handle(request("HEAD", `/ac/${HELLO}`, pr), env);
    expect(head.headers.get("Content-Length")).toBe("3");
  });

  it("falls back to main's entry for a pull request", async () => {
    put(`ac/pr/o/r/8/${HELLO}`, "another pull request");
    put(`ac/main/${HELLO}`, "main");
    const pr = { token: "pr-secret", pr: "o/r/7" };
    const get = await handle(request("GET", `/ac/${HELLO}`, pr), env);
    expect(await get.text()).toBe("main");
    const head = await handle(request("HEAD", `/ac/${HELLO}`, pr), env);
    expect(head.headers.get("Content-Length")).toBe("4");
  });

  it("gives a host main's entry before the hosts'", async () => {
    put(`ac/main/${HELLO}`, "main");
    put(`ac/host/${HELLO}`, "host");
    const host = { token: "host-secret" };
    const get = await handle(request("GET", `/ac/${HELLO}`, host), env);
    expect(await get.text()).toBe("main");
  });

  it("falls back to the hosts' entry for a host", async () => {
    put(`ac/host/${HELLO}`, "host");
    const host = { token: "host-secret" };
    const get = await handle(request("GET", `/ac/${HELLO}`, host), env);
    expect(await get.text()).toBe("host");
    const head = await handle(request("HEAD", `/ac/${HELLO}`, host), env);
    expect(head.headers.get("Content-Length")).toBe("4");
  });

  it.each([
    ["read-secret", undefined],
    ["main-secret", undefined],
    ["pr-secret", "o/r/7"],
  ])("keeps the hosts' entries from %s", async (token, pr) => {
    put(`ac/host/${HELLO}`, "host");
    const options = pr === undefined ? { token } : { token, pr };
    const get = await handle(request("GET", `/ac/${HELLO}`, options), env);
    expect(get.status).toBe(404);
  });

  it("writes a repository's main token to that repository's part of main", async () => {
    const put1 = await handle(
      request("PUT", `/ac/${HELLO}`, { token: "r-secret", body: "r" }),
      env,
    );
    expect(put1.status).toBe(200);
    expect(stored(`ac/main/o/r/${HELLO}`)).toBe("r");
    expect(stored(`ac/main/${HELLO}`)).toBeUndefined();
  });

  it("keeps a repository's main entries from another repository's token", async () => {
    put(`ac/main/o/r/${HELLO}`, "r");
    put(`ac/main/${HELLO}`, "shared");
    const r = await handle(
      request("GET", `/ac/${HELLO}`, { token: "r-secret" }),
      env,
    );
    expect(await r.text()).toBe("r");
    const q = await handle(
      request("GET", `/ac/${HELLO}`, { token: "q-secret" }),
      env,
    );
    expect(q.status).toBe(404);
    const w = await handle(
      request("PUT", `/ac/${HELLO}`, { token: "q-secret", body: "q" }),
      env,
    );
    expect(w.status).toBe(200);
    expect(stored(`ac/main/o/r/${HELLO}`)).toBe("r");
    expect(stored(`ac/main/o/q/${HELLO}`)).toBe("q");
  });

  it("gives a pull request its repository's main entry before the shared one", async () => {
    put(`ac/main/o/r/${HELLO}`, "repo");
    put(`ac/main/${HELLO}`, "shared");
    const pr = { token: "pr-secret", pr: "o/r/7" };
    const get = await handle(request("GET", `/ac/${HELLO}`, pr), env);
    expect(await get.text()).toBe("repo");
    const other = { token: "pr-secret", pr: "o/z/7" };
    const shared = await handle(request("GET", `/ac/${HELLO}`, other), env);
    expect(await shared.text()).toBe("shared");
  });

  it("refuses a pull request header with a repository's main token", async () => {
    const response = await handle(
      request("GET", `/ac/${HELLO}`, { token: "r-secret", pr: "o/r/7" }),
      env,
    );
    expect(response.status).toBe(400);
  });

  it("keeps the end-to-end tests to their own namespace", async () => {
    put(`ac/main/${HELLO}`, "main");
    put(`cas/${HELLO}`, "hello");
    const e2e = { token: "e2e-secret" };
    const ac = await handle(request("GET", `/ac/${HELLO}`, e2e), env);
    expect(ac.status).toBe(404);
    const cas = await handle(request("HEAD", `/cas/${HELLO}`, e2e), env);
    expect(cas.status).toBe(404);
    put(`e2e/ac/${HELLO}`, "test");
    const own = await handle(request("GET", `/ac/${HELLO}`, e2e), env);
    expect(await own.text()).toBe("test");
  });
});

describe("writes", () => {
  it("stores a blob under its own digest", async () => {
    const response = await handle(
      request("PUT", `/cas/${HELLO}`, { body: "hello" }),
      env,
    );
    expect(response.status).toBe(200);
    expect(await response.text()).toBe("");
    expect(stored(`cas/${HELLO}`)).toBe("hello");
  });

  it("skips writing a blob that is already stored", async () => {
    put(`cas/${HELLO}`, "hello");
    const write = vi.spyOn(store, "put");
    const response = await handle(
      request("PUT", `/cas/${HELLO}`, { body: "hello" }),
      env,
    );
    expect(response.status).toBe(200);
    expect(await response.text()).toBe("");
    expect(write).not.toHaveBeenCalled();
  });

  it("replaces a stored action cache entry", async () => {
    put(`ac/main/${HELLO}`, "old");
    const response = await handle(
      request("PUT", `/ac/${HELLO}`, { body: "new" }),
      env,
    );
    expect(response.status).toBe(200);
    expect(stored(`ac/main/${HELLO}`)).toBe("new");
  });

  it("rejects a blob whose body doesn't match its digest", async () => {
    const response = await handle(
      request("PUT", `/cas/${OTHER}`, {
        token: "pr-secret",
        pr: "o/r/1",
        body: "hello",
      }),
      env,
    );
    expect(response.status).toBe(400);
    expect(await response.text()).toBe("body does not match its digest");
    expect(store.objects.size).toBe(0);
  });

  it.each([
    ["main-secret", undefined, `ac/main/${OTHER}`],
    ["pr-secret", "o/r/42", `ac/pr/o/r/42/${OTHER}`],
    ["host-secret", undefined, `ac/host/${OTHER}`],
    ["e2e-secret", undefined, `e2e/ac/${OTHER}`],
  ])(
    "stores %s's action cache entries in its namespace",
    async (token, pr, key) => {
      const options =
        pr === undefined
          ? { token, body: "result" }
          : { token, pr, body: "result" };
      const response = await handle(
        request("PUT", `/ac/${OTHER}`, options),
        env,
      );
      expect(response.status).toBe(200);
      expect([...store.objects.keys()]).toEqual([key]);
      expect(stored(key)).toBe("result");
    },
  );

  it("caps an upload at 64 MiB, and a result at 4 MiB", () => {
    expect(MAX_UPLOAD_BYTES).toBe(67_108_864);
    expect(MAX_RESULT_BYTES).toBe(4_194_304);
  });

  it.each([
    [0, 200],
    [1, 413],
  ])("answers a result of its cap and %d more with %d", async (more, code) => {
    const upload = request("PUT", `/ac/${HELLO}`, {
      body: "x".repeat(MAX_RESULT_BYTES + more),
    });
    const response = await handle(upload, env);
    expect(response.status).toBe(code);
    expect(store.objects.size).toBe(1 - more);
  });

  it("refuses an upload whose length is over the cap, unread", async () => {
    const lookup = vi.spyOn(store, "head");
    const upload = request("PUT", `/cas/${HELLO}`, { body: "hello" });
    upload.headers.set("Content-Length", String(MAX_UPLOAD_BYTES + 1));
    const response = await handle(upload, env);
    expect(response.status).toBe(413);
    expect(await response.text()).toBe(
      `upload is larger than ${String(MAX_UPLOAD_BYTES)} bytes`,
    );
    expect(upload.bodyUsed).toBe(false);
    expect(lookup).not.toHaveBeenCalled();
    expect(store.objects.size).toBe(0);
  });

  it("refuses a body over the cap when no length is given", async () => {
    const upload = new Request(`https://cache.test/ac/${HELLO}`, {
      method: "PUT",
      headers: { Authorization: "Bearer main-secret" },
      body: new Uint8Array(MAX_UPLOAD_BYTES + 1),
    });
    const response = await handle(upload, env);
    expect(response.status).toBe(413);
    expect(store.objects.size).toBe(0);
  });

  it("stores an upload of exactly the cap", async () => {
    const body = new Uint8Array(MAX_UPLOAD_BYTES);
    const digest = await sha256Hex(body);
    const upload = new Request(`https://cache.test/cas/${digest}`, {
      method: "PUT",
      headers: {
        Authorization: "Bearer main-secret",
        "Content-Length": String(MAX_UPLOAD_BYTES),
      },
      body,
    });
    const response = await handle(upload, env);
    expect(response.status).toBe(200);
    expect(store.objects.get(`cas/${digest}`)?.byteLength).toBe(
      MAX_UPLOAD_BYTES,
    );
  });

  it("stores a host's blob in the shared pool", async () => {
    await handle(
      request("PUT", `/cas/${HELLO}`, { token: "host-secret", body: "hello" }),
      env,
    );
    expect([...store.objects.keys()]).toEqual([`cas/${HELLO}`]);
  });

  it("stores an end-to-end blob in its namespace", async () => {
    await handle(
      request("PUT", `/cas/${HELLO}`, { token: "e2e-secret", body: "hello" }),
      env,
    );
    expect([...store.objects.keys()]).toEqual([`e2e/cas/${HELLO}`]);
  });

  it.each(["cas", "ac"])(
    "refuses %s writes with a read token",
    async (kind) => {
      const response = await handle(
        request("PUT", `/${kind}/${HELLO}`, {
          token: "read-secret",
          body: "hello",
        }),
        env,
      );
      expect(response.status).toBe(403);
      expect(await response.text()).toBe("forbidden");
      expect(store.objects.size).toBe(0);
    },
  );
});

describe("the Worker", () => {
  const VERSION = "0f6c1d2e-8a4b-4c3d-9e5f-1a2b3c4d5e6f";
  function bindings(): Env {
    return {
      ...env,
      CF_VERSION_METADATA: { id: VERSION },
    } as unknown as Env;
  }

  it.each([
    "READ_TOKENS",
    "HOST_TOKENS",
    "MAIN_TOKEN",
    "PR_TOKEN",
    "E2E_TOKEN",
    "REPO_MAIN_TOKENS",
  ] as const)("answers 401, not 500, when %s is unset", async (key) => {
    const unset = Object.fromEntries(
      Object.entries(bindings()).filter(([name]) => name !== key),
    ) as unknown as Env;
    const call = (token: string) =>
      worker.fetch(request("GET", `/cas/${HELLO}`, { token }), unset);
    expect((await call("nobody")).status).toBe(401);
    expect((await call("e2e-secret")).status).toBe(
      key === "E2E_TOKEN" ? 401 : 404,
    );
  });

  it("serves requests through the cache and names its version", async () => {
    put(`cas/${HELLO}`, "hello");
    const response = await worker.fetch(
      request("GET", `/cas/${HELLO}`),
      bindings(),
    );
    expect(response.status).toBe(200);
    expect(response.headers.get(VERSION_HEADER)).toBe(VERSION);
    expect(await response.text()).toBe("hello");
  });

  it("names its version on a refusal too, keeping the other headers", async () => {
    const response = await worker.fetch(
      request("GET", `/cas/${HELLO}`, { token: null }),
      bindings(),
    );
    expect(response.status).toBe(401);
    expect(response.headers.get(VERSION_HEADER)).toBe(VERSION);
    expect(response.headers.get("WWW-Authenticate")).toBe("Bearer");
  });
});
