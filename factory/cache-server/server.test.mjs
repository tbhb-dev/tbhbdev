// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { spawnSync } from "node:child_process";
import { createHash, randomBytes } from "node:crypto";
import { once } from "node:events";
import * as fs from "node:fs/promises";
import { createServer } from "node:http";
import { connect } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { run } from "../bazel-r2-cache/e2e/check.mjs";
import { DiskStore, KEEP_DAYS, sweep } from "./disk.mjs";
import { S3 } from "./s3.mjs";
import { budget, serve } from "./server.mjs";
import { Upstream } from "./upstream.mjs";

const DAY = 86_400_000;
const sha = (data) => createHash("sha256").update(data).digest("hex");
const cas = (data) => `cas/${sha(data)}`;
const auth = (token, extra) => ({ Authorization: `Bearer ${token}`, ...extra });
const PR = auth("pr", { "Bazel-Cache-Pull-Request": "o/r/7" });
const MAIN = auth("repo-main");

let root;
const servers = [];
const listen = async (server) => {
  servers.push(server);
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  return `http://127.0.0.1:${server.address().port}`;
};
const start = (store, options) =>
  listen(
    serve(
      { CACHE: store, E2E_TOKEN: "e2e", PR_TOKEN: "pr", REPO_MAIN_TOKENS: "o/r=repo-main" },
      options,
    ),
  );
// Where the store keeps a key's file.
const file = (key) => join(root, key.replace(/(..)(.{62})$/, "$1/$2"));
const age = (key, days) => {
  const time = new Date(Date.now() - days * DAY);
  return fs.utimes(file(key), time, time);
};

beforeEach(async () => {
  root = await fs.mkdtemp(join(tmpdir(), "cache-"));
});
afterEach(async () => {
  for (const server of servers.splice(0)) {
    server.closeAllConnections();
    server.close();
  }
  await fs.rm(root, { recursive: true, force: true });
});

// An S3 store in memory that refuses while `down` is set.
async function fakeS3() {
  const objects = new Map();
  const state = { objects, down: false, calls: [] };
  const url = await listen(
    createServer(async (req, res) => {
      const chunks = await Array.fromAsync(req);
      state.calls.push(req);
      if (state.down) {
        res.writeHead(503).end();
      } else if (req.method === "PUT") {
        objects.set(req.url, Buffer.concat(chunks));
        res.end();
      } else if (objects.has(req.url)) {
        const modified = new Date(Date.now() - 3 * DAY).toUTCString();
        res.writeHead(200, { "Last-Modified": modified }).end(objects.get(req.url));
      } else {
        res.writeHead(404).end();
      }
    }),
  );
  state.client = new S3({ endpoint: url, bucket: "b", accessKey: "id", secretKey: "s" });
  return state;
}

describe("serve", () => {
  test("passes the Worker's own deploy check", async () => {
    const url = await start(new DiskStore(root), { version: "v1" });
    const out = { log() {}, error: vi.fn() };
    const env = { WORKER_URL: url, E2E_TOKEN: "e2e", WORKER_VERSION_ID: "v1" };
    expect(await run(env, out), out.error.mock.calls.join()).toBe(0);
  });

  test("a pull request can't change what main reads", async () => {
    const url = `${await start(new DiskStore(root))}/ac/${sha("action")}`;
    await fetch(url, { method: "PUT", headers: MAIN, body: "good" });
    await fetch(url, { method: "PUT", headers: PR, body: "bad" });
    const read = async (headers) => (await fetch(url, { headers })).text();
    expect(await read(MAIN)).toBe("good");
    expect(await read({ ...PR, "Bazel-Cache-Pull-Request": "o/r/8" })).toBe("good");
    expect(await read(PR)).toBe("bad");
  });

  test("streams a large blob back unchanged", async () => {
    const url = await start(new DiskStore(root));
    const blob = randomBytes(3 << 20);
    await fetch(`${url}/${cas(blob)}`, { method: "PUT", headers: PR, body: blob });
    const response = await fetch(`${url}/${cas(blob)}`, { headers: PR });
    expect(sha(await response.bytes())).toBe(sha(blob));
  });

  test("refuses uploads while the disk is full and still answers reads", async () => {
    const store = new DiskStore(root);
    const url = await start(store);
    const put = (body) => fetch(`${url}/${cas(body)}`, { method: "PUT", headers: PR, body });
    expect((await put("before")).status).toBe(200);
    await store.checkSpace(Number.MAX_SAFE_INTEGER);
    expect((await put("after")).status).toBe(507);
    expect((await fetch(`${url}/${cas("before")}`, { headers: PR })).status).toBe(200);
    await store.checkSpace(1);
    expect((await put("after")).status).toBe(200);
  });

  test("needs a length for an upload, and answers the health check", async () => {
    const url = await start(new DiskStore(root));
    const body = new Blob(["x"]).stream();
    const options = { method: "PUT", headers: PR, body, duplex: "half" };
    expect((await fetch(`${url}/${cas("x")}`, options)).status).toBe(411);
    expect((await fetch(`${url}/healthz`)).status).toBe(200);
  });

  test("drops an upload that ends early", async () => {
    vi.spyOn(console, "error").mockImplementationOnce(() => {});
    const store = new DiskStore(root);
    const url = new URL(await start(store));
    const socket = connect(url.port, url.hostname);
    const head = Object.entries({ ...PR, "Content-Length": 9, Host: "x" });
    socket.write(
      `PUT /ac/${sha("cut")} HTTP/1.1\r\n${head.map((h) => h.join(": ")).join("\r\n")}\r\n\r\ntoo`,
    );
    socket.end();
    await once(socket.resume(), "close");
    expect(await store.head(`ac/pr/o/r/7/${sha("cut")}`)).toBeNull();
  });

  test("answers 500 when the disk fails", async () => {
    vi.spyOn(console, "error").mockImplementationOnce(() => {});
    const store = new DiskStore(root);
    store.get = () => Promise.reject(new Error("disk"));
    const url = await start(store);
    expect((await fetch(`${url}/${cas("x")}`, { headers: PR })).status).toBe(500);
  });
});

test("uploads wait for memory in the order they came", async () => {
  const memory = budget(10);
  const order = [];
  await memory.take(8);
  const second = memory.take(5).then(() => order.push("second"));
  const third = memory.take(1).then(() => order.push("third"));
  await Promise.resolve();
  expect(order).toEqual([]);
  memory.give(8);
  await Promise.all([second, third]);
  expect(order).toEqual(["second", "third"]);
});

describe("expiry", () => {
  test("a blob outlives every action result that names it", () => {
    // A blob is renewed at most a day late, so it needs a day more.
    for (const [prefix, days] of Object.entries(KEEP_DAYS)) {
      if (prefix.startsWith("ac/")) {
        expect(KEEP_DAYS["cas/"]).toBeGreaterThan(days + 1);
      }
    }
  });

  test("using a blob renews it, and reading an action result doesn't", async () => {
    const store = new DiskStore(root);
    const keys = [cas("used"), cas("unused"), `ac/main/${sha("action")}`];
    for (const key of keys) {
      await store.put(key, Buffer.from("x"));
      await age(key, 30);
    }
    await store.head(keys[0]);
    await store.get(keys[2]);
    expect(await sweep(root)).toBe(2);
    expect(await Promise.all(keys.map((key) => store.head(key)))).toEqual([
      { size: 1 },
      null,
      null,
    ]);
  });
});

test("breaks off the answer when a blob can't be read to its end", async () => {
  vi.spyOn(console, "error").mockImplementationOnce(() => {});
  const store = new DiskStore(root);
  const size = 2 << 20;
  const body = new ReadableStream({
    start: (stream) => stream.enqueue(new Uint8Array(size / 2)),
    pull: (stream) => stream.error(new Error("disk")),
  });
  store.get = () => Promise.resolve({ body, size });
  const url = `${await start(store)}/${cas("x")}`;
  const read = fetch(url, { headers: PR }).then((r) => r.bytes());
  await expect(read).rejects.toThrow();
});

describe("a disk that fails", () => {
  // A plain file where a folder should be makes every call under it fail.
  test("reports the error rather than a miss", async () => {
    await fs.writeFile(join(root, "cas"), "");
    const store = new DiskStore(root);
    await expect(store.head(cas("x"))).rejects.toThrow("ENOTDIR");
    await expect(store.put(cas("x"), Buffer.from("x"))).rejects.toThrow();
    await expect(sweep(root)).rejects.toThrow("ENOTDIR");
  });

  test("leaves no part of a failed write", async () => {
    const store = new DiskStore(root);
    await fs.mkdir(file(cas("x")), { recursive: true });
    await expect(store.put(cas("x"), Buffer.from("x"))).rejects.toThrow();
    expect(await fs.readdir(join(root, "tmp"))).toEqual([]);
  });
});

describe("the S3 copy", () => {
  test("gets every write, and fills an empty disk with the entry's own age", async () => {
    const s3 = await fakeS3();
    const key = `ac/main/o/r/${sha("action")}`;
    await new DiskStore(root, s3.client).put(key, Buffer.from("result"));
    await vi.waitFor(() => expect(s3.objects.size).toBe(1));
    expect([...s3.objects.keys()]).toEqual([`/b/${key}`]);
    await fs.rm(root, { recursive: true });
    const store = new DiskStore(root, s3.client);
    expect(await store.get(key)).toMatchObject({ size: 6 });
    expect(await store.get(cas("absent"))).toBeNull();
    const { mtimeMs } = await fs.stat(file(key));
    expect(Date.now() - mtimeMs).toBeGreaterThan(2 * DAY);
  });

  test("skips what is gone from the disk, and what a full queue can't hold", async () => {
    const gate = Promise.withResolvers();
    const copied = [];
    const put = (key) => {
      copied.push(key);
      return gate.promise;
    };
    const client = { get: () => Promise.resolve(null), put };
    const store = new DiskStore(root, client, { pauseMs: 0, queue: 1 });
    const [first, gone, dropped] = ["first", "gone", "dropped"].map(cas);
    await store.put(first, Buffer.from("first"));
    await vi.waitFor(() => expect(copied).toEqual([first]));
    await store.put(gone, Buffer.from("gone"));
    await store.put(dropped, Buffer.from("dropped"));
    await fs.rm(file(gone));
    gate.resolve();
    const last = cas("last");
    await vi.waitFor(async () => {
      await store.put(last, Buffer.from("last"));
      expect(new Set(copied)).toEqual(new Set([first, last]));
    });
    expect(store.copies.dropped).toBeGreaterThan(0);
  });

  test("an outage fails no request, and the write is copied afterward", async () => {
    const s3 = await fakeS3();
    s3.down = true;
    const store = new DiskStore(root, s3.client, { retryMs: 10 });
    await store.put(cas("x"), Buffer.from("x"));
    expect(await store.head(cas("x"))).toEqual({ size: 1 });
    expect(await store.get(cas("absent"))).toBeNull();
    const reads = () => s3.calls.filter((r) => r.method === "GET").length;
    const before = reads();
    expect(await store.get(cas("absent"))).toBeNull();
    expect(reads()).toBe(before);
    await vi.waitFor(() => expect(store.copies.failed).toBeGreaterThan(0));
    s3.down = false;
    await vi.waitFor(() => expect(s3.objects.size).toBe(1));
  });
});

describe("an upstream cache", () => {
  const tokens = { READ_TOKENS: "reader", REPO_MAIN_TOKENS: "o/r=repo-main", PR_TOKEN: "pr" };
  // The upstream is another server with its own folder.
  const pair = async () => {
    const far = new DiskStore(join(root, "far"));
    const url = await listen(serve({ CACHE: far, ...tokens }));
    const upstream = new Upstream({ url, token: "reader" });
    const store = new DiskStore(join(root, "near"), null, { upstream });
    return { far, upstream, store, near: await listen(serve({ CACHE: store, ...tokens })) };
  };
  const READER = auth("reader", { "Bazel-Cache-Repository": "o/r" });

  test("gives a reader what CI wrote there, and is asked once", async () => {
    const { far, upstream, near } = await pair();
    const [blob, action, shared] = [cas("blob"), sha("action"), sha("shared")];
    await far.put(blob, Buffer.from("blob"));
    await far.put(`ac/main/o/r/${action}`, Buffer.from("repo"));
    await far.put(`ac/main/${shared}`, Buffer.from("all"));
    const read = async (path) => (await fetch(`${near}/${path}`, { headers: READER })).text();
    for (const _ of [1, 2]) {
      expect(await read(blob)).toBe("blob");
      expect(await read(`ac/${action}`)).toBe("repo");
      expect(await read(`ac/${shared}`)).toBe("all");
    }
    expect(upstream.counts).toEqual({ hit: 3, miss: 0, failed: 0 });
  });

  test("keeps an action result for a day and a blob for longer", async () => {
    const { far, store } = await pair();
    const [blob, action] = [cas("blob"), `ac/main/${sha("action")}`];
    for (const key of [blob, action]) {
      await far.put(key, Buffer.from("blob"));
      await store.get(key);
    }
    expect(await sweep(join(root, "near"), Date.now() + DAY / 2)).toBe(0);
    expect(await sweep(join(root, "near"), Date.now() + 1.5 * DAY)).toBe(1);
    expect(await store.head(blob)).toEqual({ size: 4 });
  });

  test("isn't asked for what a pull request or a host wrote, or for uploads", async () => {
    const { upstream, store, near } = await pair();
    await store.get(`ac/host/${sha("x")}`);
    await store.get(`ac/pr/o/r/7/${sha("x")}`);
    await fetch(`${near}/${cas("new")}`, { method: "PUT", headers: PR, body: "new" });
    expect(upstream.counts).toEqual({ hit: 0, miss: 0, failed: 0 });
    expect(await store.get(cas("absent"))).toBeNull();
    expect(upstream.counts.miss).toBe(1);
  });

  test("a wrong blob or a refused token is a miss, and then it rests", async () => {
    const { far, store, upstream } = await pair();
    await far.put(cas("right"), Buffer.from("wrong"));
    expect(await store.get(cas("right"))).toBeNull();
    await far.put(cas("good"), Buffer.from("good"));
    expect(await store.get(cas("good"))).toBeNull();
    expect(upstream.counts).toEqual({ hit: 0, miss: 0, failed: 1 });
  });

  test("copies blobs to S3, and action results neither go there nor last longer", async () => {
    const s3 = await fakeS3();
    const { far, upstream } = await pair();
    const store = new DiskStore(root, s3.client, { upstream, pauseMs: 0 });
    const [action, blob] = [`ac/main/${sha("action")}`, cas("blob")];
    for (const key of [action, blob]) {
      await far.put(key, Buffer.from("blob"));
      await store.get(key);
    }
    await vi.waitFor(() => expect(s3.objects.has(`/b/${blob}`)).toBe(true));
    expect([...s3.objects.keys()]).toEqual([`/b/${blob}`]);
    await sweep(root, Date.now() + 1.5 * DAY);
    await store.get(action);
    expect(upstream.counts.hit).toBe(3);
  });
});

describe("main.mjs", () => {
  test.each([
    ["invalid JSON", '{ "E2E_TOKEN": "secret", }'],
    ["EISDIR", null],
  ])("names a config that it can't use, and never quotes it: %s", async (reason, content) => {
    const config = content === null ? root : join(root, "config.json");
    if (content !== null) {
      await fs.writeFile(config, content);
    }
    const main = fileURLToPath(new URL("main.mjs", import.meta.url));
    const env = { ...process.env, CONFIG_FILE: config };
    const { status, stdout, stderr } = spawnSync(process.execPath, [main], { env, timeout: 5000 });
    expect(JSON.parse(stdout)).toEqual({ event: "config unusable", file: config, reason });
    expect([status, String(stderr)]).toEqual([1, ""]);
  });
});
