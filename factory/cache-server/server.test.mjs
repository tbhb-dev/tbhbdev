// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { spawnSync } from "node:child_process";
import { createHash, randomBytes } from "node:crypto";
import { once } from "node:events";
import * as fs from "node:fs/promises";
import { connect } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { run } from "../bazel-r2-cache/e2e/check.mjs";
import { DiskStore } from "./disk.mjs";
import { budget, serve } from "./server.mjs";

const sha = (data) => createHash("sha256").update(data).digest("hex");
const cas = (data) => `cas/${sha(data)}`;
const auth = (token, extra) => ({ Authorization: `Bearer ${token}`, ...extra });
const PR = auth("pr", { "Bazel-Cache-Pull-Request": "o/r/7" });
const MAIN = auth("repo-main");

let root;
const servers = [];
const start = async (store, options) => {
  const tokens = { E2E_TOKEN: "e2e", PR_TOKEN: "pr", REPO_MAIN_TOKENS: "o/r=repo-main" };
  const server = serve({ CACHE: store, ...tokens }, options);
  servers.push(server);
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  return `http://127.0.0.1:${server.address().port}`;
};
// Where the store keeps a key's file.
const file = (key) => join(root, key.replace(/(..)(.{62})$/, "$1/$2"));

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
  });

  test("leaves no part of a failed write", async () => {
    const store = new DiskStore(root);
    await fs.mkdir(file(cas("x")), { recursive: true });
    await expect(store.put(cas("x"), Buffer.from("x"))).rejects.toThrow();
    expect(await fs.readdir(join(root, "tmp"))).toEqual([]);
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
