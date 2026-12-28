// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { spawnSync } from "node:child_process";
import { createHash, randomBytes } from "node:crypto";
import { once } from "node:events";
import * as fs from "node:fs/promises";
import { get } from "node:http";
import { connect } from "node:net";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { Readable } from "node:stream";
import { fileURLToPath } from "node:url";
import { zstdDecompressSync } from "node:zlib";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { check, DiskStore, forget, KEEP_DAYS, sweep } from "./disk.mjs";
import { run } from "./e2e.mjs";
import { Metrics } from "./metrics.mjs";
import { budget, serve } from "./server.mjs";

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

describe("serve", () => {
  describe("the deploy's check", () => {
    const verify = async (store, options) => {
      const url = await start(store, { version: "v1" });
      const out = { log: vi.fn(), error: vi.fn() };
      const code = await run({ url, token: "e2e", version: "v1", ...options }, out);
      const lines = [...out.log.mock.calls, ...out.error.mock.calls].join("\n");
      expect(lines).not.toContain(options?.token ?? "Bearer");
      return [code, lines];
    };

    test("passes on this server", async () => {
      expect(await verify(new DiskStore(root))).toEqual([0, expect.stringMatching(/passed$/)]);
    });

    test.each([
      ["a wrong token", { token: "wrong" }, "a missing blob is not found: status 401"],
      ["another version", { version: "v2" }, "version v1 answered, expected v2"],
      ["no server", { url: "http://127.0.0.1:1" }, "GET failed"],
    ])("fails for %s", async (_, options, reason) => {
      expect(await verify(new DiskStore(root), options)).toEqual([1, expect.stringContaining(reason)]);
    });

    test("fails when a blob reads back different", async () => {
      const store = new DiskStore(root);
      store.get = (key) =>
        Promise.resolve(key.includes("cas") ? { body: Buffer.from("x"), size: 1 } : null);
      expect(await verify(store)).toEqual([1, expect.stringContaining("the body differs")]);
    });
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

  test("compresses blobs for every client that asks for it", async () => {
    const env = { CACHE: new DiskStore(root), PR_TOKEN: "pr", READ_TOKENS: "host" };
    const metrics = new Metrics();
    const url = await listen(serve(env, { metrics }));
    const [blob, small] = [Buffer.alloc(2 << 20, "package "), Buffer.from("small")];
    for (const body of [blob, small]) {
      await fetch(`${url}/${cas(body)}`, { method: "PUT", headers: PR, body });
    }
    // Unlike fetch, this hands over the body as it was sent.
    const read = async (body, headers) => {
      const [response] = await once(get(`${url}/${cas(body)}`, { headers }), "response");
      const sent = Buffer.concat(await response.toArray());
      return { sent, encoding: response.headers["content-encoding"] };
    };
    const zstd = { "Accept-Encoding": "gzip,deflate,snappy,zstd" };
    let total = 0;
    for (const headers of [{ ...PR, ...zstd }, auth("host", zstd)]) {
      const { sent, encoding } = await read(blob, headers);
      expect(encoding).toBe("zstd");
      expect(sent.length).toBeLessThan(blob.length / 100);
      expect(sha(zstdDecompressSync(sent))).toBe(sha(blob));
      total += sent.length;
    }
    const bytes = `bytes_total{repository="other",direction="read"} ${total}\n`;
    await vi.waitFor(() => expect(metrics.text()).toContain(bytes));
    expect(await read(small, { ...PR, ...zstd })).toEqual({ sent: small });
    for (const headers of [PR, auth("host")]) {
      const plain = await read(blob, headers);
      expect(plain.encoding).toBeUndefined();
      expect(sha(plain.sent)).toBe(sha(blob));
    }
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

  test("takes the whole body of a blob that it has before it answers", async () => {
    const url = new URL(await start(new DiskStore(root)));
    const put = { method: "PUT", headers: MAIN, body: "twice" };
    expect((await fetch(new URL(cas("twice"), url), put)).status).toBe(200);
    const socket = connect(url.port, url.hostname);
    let answer = "";
    socket.setEncoding("utf8").on("data", (data) => {
      answer += data;
    });
    const head = Object.entries({ ...MAIN, "Content-Length": 5, Host: "x" });
    socket.write(
      `PUT /${cas("twice")} HTTP/1.1\r\n${head.map((h) => h.join(": ")).join("\r\n")}\r\n\r\ntwi`,
    );
    // Long enough for an answer that doesn't wait for the rest.
    await new Promise((r) => setTimeout(r, 200));
    expect(answer).toBe("");
    socket.write("ce");
    await vi.waitFor(() => expect(answer).toMatch(/^HTTP\/1\.1 200 /));
    socket.destroy();
  });

  test.each([
    ["get", {}, "EIO", Object.assign(new Error("/data"), { code: "EIO" })],
    ["put", { method: "PUT", body: "x" }, "TypeError", new TypeError("/data")],
  ])("answers 500 and logs it when the disk fails to %s", async (name, options, error, thrown) => {
    const log = vi.spyOn(console, "error").mockImplementationOnce(() => {});
    const store = new DiskStore(root);
    store[name] = () => Promise.reject(thrown);
    const metrics = new Metrics();
    const url = await start(store, { metrics });
    expect((await fetch(`${url}/${cas("x")}`, { headers: PR, ...options })).status).toBe(500);
    expect(metrics.text()).toContain('bazel_cache_errors_total{cause="server"} 1\n');
    const { method = "GET" } = options;
    expect(JSON.parse(log.mock.lastCall)).toEqual({ event: "request failed", method, error });
  });

  test("logs each stored result, and no blobs", async () => {
    const log = vi.spyOn(console, "log").mockImplementation(() => {});
    const url = await start(new DiskStore(root));
    const put = (path, headers) => fetch(`${url}/${path}`, { method: "PUT", headers, body: "x" });
    await put(cas("x"), PR);
    await put(`ac/${sha("a")}`, PR);
    await put(`ac/${sha("a")}`, MAIN);
    expect(log.mock.calls.map(([line]) => JSON.parse(line))).toEqual([
      { event: "result stored", key: `ac/pr/o/r/7/${sha("a")}`, bytes: 1 },
      { event: "result stored", key: `ac/main/o/r/${sha("a")}`, bytes: 1 },
    ]);
    log.mockRestore();
  });
});

describe("the numbers", () => {
  const put = (url, body, headers) => fetch(url, { method: "PUT", headers, body });
  const drive = async (use) => {
    const metrics = new Metrics();
    const url = await start(new DiskStore(root), { metrics });
    await use(url);
    return metrics.text().split("\n");
  };

  test("tell hits, misses, uploads and refusals apart", async () => {
    const action = `ac/${sha("action")}`;
    const lines = await drive(async (url) => {
      await fetch(`${url}/${action}`, { headers: MAIN });
      await put(`${url}/${action}`, "result", MAIN);
      await fetch(`${url}/${action}`, { headers: PR });
      await fetch(`${url}/${action}`, { method: "HEAD", headers: PR });
      await put(`${url}/${cas("blob")}`, "blob", PR);
      await put(`${url}/${cas("blob")}`, "blob", MAIN);
      await fetch(`${url}/${action}`);
    });
    const of = (labels) => `bazel_cache_requests_total{${labels}}`;
    expect(lines.filter((l) => /^bazel_cache_(requests|bytes)/.test(l))).toEqual([
      'bazel_cache_bytes_total{repository="o/r",direction="read"} 6',
      'bazel_cache_bytes_total{repository="o/r",direction="written"} 10',
      `${of('repository="o/r",role="main",kind="ac",result="miss"')} 1`,
      `${of('repository="o/r",role="main",kind="ac",result="stored"')} 1`,
      `${of('repository="o/r",role="main",kind="cas",result="present"')} 1`,
      `${of('repository="o/r",role="pr",kind="ac",result="hit"')} 2`,
      `${of('repository="o/r",role="pr",kind="cas",result="stored"')} 1`,
      `${of('repository="other",role="none",kind="none",result="refused"')} 1`,
    ]);
  });

  test("count uploads that the server refuses before it checks the token", async () => {
    const metrics = new Metrics();
    const store = new DiskStore(root);
    const url = `${await start(store, { metrics })}/${cas("x")}`;
    await fetch(url, { method: "PUT", body: new Blob(["x"]).stream(), duplex: "half" });
    await store.checkSpace(Number.MAX_SAFE_INTEGER);
    await put(url, "x", PR);
    expect(metrics.text()).toContain('role="none",kind="none",result="refused"} 2\n');
  });

  test("keep a made-up repository and the deploy's check out", async () => {
    const lines = await drive(async (url) => {
      const made = (n) => ({ ...PR, "Bazel-Cache-Pull-Request": `made/up${n}/1` });
      for (let n = 0; n < 5; n++) {
        await fetch(`${url}/${cas("x")}`, { headers: made(n) });
      }
      await fetch(`${url}/${cas("x")}`, { headers: auth("e2e") });
    });
    expect(lines.filter((l) => l.startsWith("bazel_cache_requests"))).toEqual([
      'bazel_cache_requests_total{repository="other",role="pr",kind="cas",result="miss"} 5',
    ]);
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
  const metrics = new Metrics();
  const url = `${await start(store, { metrics })}/${cas("x")}`;
  const read = fetch(url, { headers: PR }).then((r) => r.bytes());
  await expect(read).rejects.toThrow();
  expect(metrics.text()).toContain('errors_total{cause="server"} 1\n');
});

test("reports each cause of an error from the start, with 0", () => {
  const metrics = new Metrics();
  serve({ CACHE: new DiskStore(root), PR_TOKEN: "pr" }, { metrics });
  for (const cause of ["client", "server"]) {
    expect(metrics.text()).toContain(`errors_total{cause="${cause}"} 0\n`);
  }
});

test.each([
  ["before the answer", PR],
  ["before the answer", { ...PR, "Accept-Encoding": "zstd" }],
  ["in the middle", PR],
])(
  "closes a large blob's file when the client hangs up %s, with %o",
  async (moment, headers) => {
    const size = 64 << 20;
    await fs.writeFile(join(root, "large"), "");
    await fs.truncate(join(root, "large"), size);
    const large = await fs.open(join(root, "large"));
    const store = new DiskStore(root);
    const metrics = new Metrics();
    const url = await start(store, { metrics });
    const left = new Promise((r) => servers[0].on("request", (_, res) => res.on("close", r)));
    const abort = new AbortController();
    store.get = async () => {
      if (moment === "before the answer") {
        abort.abort();
        await left;
      }
      return { body: Readable.toWeb(large.createReadStream()), size };
    };
    const download = async () => {
      const answer = await fetch(`${url}/${cas("x")}`, { headers, signal: abort.signal });
      await answer.body.getReader().read();
      abort.abort();
    };
    await download().catch(() => {});
    // A closed file has the number -1.
    await vi.waitFor(() => expect(large.fd).toBe(-1));
    expect(metrics.text()).toContain('errors_total{cause="client"} 1\n');
  },
);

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

describe("a result that names a missing blob", () => {
  const length = (n) => (n < 128 ? [n] : [(n & 127) | 128, ...length(n >>> 7)]);
  // A Protobuf field that holds bytes.
  const field = (number, value) =>
    Buffer.concat([Buffer.from([(number << 3) | 2, ...length(value.length)]), Buffer.from(value)]);
  const digest = (data) => Buffer.concat([field(1, sha(data)), Buffer.from([0x10, 9])]);
  const node = (data) => Buffer.concat([field(1, "name"), field(2, digest(data))]);
  const output = (data) => field(2, node(data));
  const folder = (listing) =>
    field(3, Buffer.concat([field(1, "dir"), field(3, digest(listing))]));
  // A folder with a subfolder, which has a digest but is no blob, and with a
  // file in the subfolder.
  const listing = Buffer.concat([field(1, field(2, node("subfolder"))), field(2, field(1, node("inside")))]);

  test("goes, whether the blob is a file, a listing or a file in a listing", async () => {
    const store = new DiskStore(root);
    for (const blob of ["file", "inside", listing]) {
      await store.put(cas(blob), Buffer.from(blob));
    }
    const results = {
      // It also has an exit code and a time, which aren't bytes.
      whole: Buffer.concat([
        output("file"),
        folder(listing),
        output(""),
        folder(""),
        Buffer.from([0x20, 0x80, 1, 0x59, 1, 2, 3, 4, 5, 6, 7, 8, 0x5d, 1, 2, 3, 4]),
        field(6, digest("file")),
      ]),
      "no file": Buffer.concat([output("file"), output("gone")]),
      "no listing": folder("gone"),
      "no digest": Buffer.concat([
        field(2, field(2, field(1, "../../ac\0"))),
        field(3, field(3, field(1, "../ac"))),
      ]),
    };
    for (const [name, body] of Object.entries(results)) {
      await store.put(`ac/main/o/r/${sha(name)}`, body);
    }
    const left = () =>
      Promise.all(Object.keys(results).map((name) => store.head(`ac/main/o/r/${sha(name)}`)));
    expect(await check(root)).toEqual({ results: 4, main: 3, pr: 0 });
    expect(await left()).toEqual([{ size: results.whole.length }, null, null, null]);
    await fs.rm(file(cas("inside")));
    expect(await check(root)).toEqual({ results: 1, main: 1, pr: 0 });
    expect(await check(root)).toEqual({ results: 0, main: 0, pr: 0 });
  });

  test("stays when a build replaces it while the check reads it", async () => {
    const store = new DiskStore(root);
    const key = `ac/main/o/r/${sha("x")}`;
    await store.put(key, folder(listing));
    // The listing is a pipe, so the check waits until someone writes to it.
    const pipe = file(cas(listing));
    await fs.mkdir(dirname(pipe), { recursive: true });
    spawnSync("mkfifo", [pipe]);
    const checked = check(root);
    const writer = await fs.open(pipe, "w");
    await store.put(key, output(""));
    await writer.writeFile(listing);
    await writer.close();
    expect(await checked).toEqual({ results: 1, main: 0, pr: 0 });
    expect(await store.head(key)).toEqual({ size: output("").length });
  });

  test("goes when it names a folder with 200,000 files, over and over", async () => {
    const store = new DiskStore(root);
    const file = field(1, node("inside"));
    const large = field(1, Buffer.alloc(200_000 * file.length, file));
    for (const blob of ["inside", large]) {
      await store.put(cas(blob), Buffer.from(blob));
    }
    await store.put(`ac/pr/o/r/7/${sha("x")}`, Buffer.concat(Array(500).fill(folder(large))));
    expect(await check(root)).toEqual({ results: 1, main: 0, pr: 0 });
    await fs.rm(join(root, "cas", sha("inside").slice(0, 2)), { recursive: true });
    expect(await check(root)).toEqual({ results: 1, main: 0, pr: 1 });
  });

  test("a result with half a million fields doesn't fill the memory", async () => {
    // Output files without a name or a digest.
    const body = Buffer.alloc(2 ** 20, field(2, ""));
    await new DiskStore(root).put(`ac/pr/o/r/7/${sha("x")}`, body);
    const script = `import { check } from ${JSON.stringify(new URL("disk.mjs", import.meta.url))};
      console.log(JSON.stringify(await check(${JSON.stringify(root)})));`;
    const args = ["--max-old-space-size=32", "--input-type=module", "-e", script];
    const { status, stdout } = spawnSync(process.execPath, args);
    expect([status, String(stdout)]).toEqual([0, '{"results":1,"main":0,"pr":0}\n']);
  });
});

describe("deleting results", () => {
  const command = (...args) => {
    const script = fileURLToPath(new URL("forget.mjs", import.meta.url));
    const env = { ...process.env, DATA_DIR: root };
    const { status, stdout } = spawnSync(process.execPath, [script, ...args], { env });
    return [status, String(stdout)];
  };

  test("takes one result or all of a repository, and no blob", async () => {
    const store = new DiskStore(root);
    const [one, two] = [sha("one"), sha("two")];
    const keys = [`ac/main/o/r/${one}`, `ac/pr/o/r/7/${one}`, `ac/main/o/r/${two}`, `ac/main/o/r2/${one}`];
    for (const key of [...keys, cas("blob")]) {
      await store.put(key, Buffer.from("blob"));
    }
    const left = async () => (await Promise.all(keys.map((key) => store.get(key)))).map(Boolean);
    expect(await forget(root, "o/r", one)).toBe(2);
    expect(await left()).toEqual([false, false, true, true]);
    expect(await forget(root, "o/r")).toBe(1);
    expect(await left()).toEqual([false, false, false, true]);
    expect(await store.head(cas("blob"))).toEqual({ size: 4 });
    expect(command("o/r2", one)).toEqual([0, "deleted 1 results\n"]);
    expect(await left()).toEqual([false, false, false, false]);
  });

  test.each([[], ["o"], ["../r"], ["o/.."], ["o/r/7"], ["o/r", "abc"], ["o/r", sha("x"), "y"]])(
    "forget.mjs refuses %s %s %s",
    (...args) => {
      expect(command(...args.filter(Boolean))).toEqual([2, ""]);
    },
  );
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
