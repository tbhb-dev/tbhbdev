// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// The two S3 calls that the disk store needs, signed with AWS Signature
// Version 4. After a failed call, reads skip the store for a while, so an S3
// store that is down doesn't slow every miss.

import { createHash, createHmac } from "node:crypto";

const hash = (data) => createHash("sha256").update(data).digest("hex");
const hmac = (key, data) => createHmac("sha256", key).update(data).digest();

export class S3 {
  #skipUntil = 0;

  constructor({ endpoint, bucket, accessKey, secretKey, region = "us-east-1" }) {
    Object.assign(this, { endpoint, bucket, accessKey, secretKey, region });
  }

  async #call(method, key, body, timeout) {
    const url = new URL(`/${this.bucket}/${key}`, this.endpoint);
    const time = new Date().toISOString().replace(/[-:]|\.\d{3}/g, "");
    const day = time.slice(0, 8);
    const payload = hash(body ?? "");
    const signed = "host;x-amz-content-sha256;x-amz-date";
    const request = [
      method,
      url.pathname,
      "",
      `host:${url.host}`,
      `x-amz-content-sha256:${payload}`,
      `x-amz-date:${time}`,
      "",
      signed,
      payload,
    ].join("\n");
    const scope = `${day}/${this.region}/s3/aws4_request`;
    const text = `AWS4-HMAC-SHA256\n${time}\n${scope}\n${hash(request)}`;
    const signature = [this.region, "s3", "aws4_request", text]
      .reduce(hmac, hmac(`AWS4${this.secretKey}`, day))
      .toString("hex");
    return fetch(url, {
      method,
      body,
      signal: AbortSignal.timeout(timeout),
      headers: {
        "x-amz-content-sha256": payload,
        "x-amz-date": time,
        Authorization: `AWS4-HMAC-SHA256 Credential=${this.accessKey}/${scope}, SignedHeaders=${signed}, Signature=${signature}`,
      },
    });
  }

  /** The object and when it was stored, or null when it's absent or S3 is down. */
  async get(key) {
    if (Date.now() < this.#skipUntil) {
      return null;
    }
    try {
      const response = await this.#call("GET", key, undefined, 5_000);
      const body = Buffer.from(await response.arrayBuffer());
      if (response.status === 404) {
        return null;
      }
      if (!response.ok) {
        throw new Error(`S3 answered ${response.status}`);
      }
      const modified = new Date(response.headers.get("Last-Modified"));
      return { body, modified };
    } catch {
      this.#skipUntil = Date.now() + 30_000;
      return null;
    }
  }

  async put(key, body) {
    const response = await this.#call("PUT", key, body, 60_000);
    await response.arrayBuffer();
    if (!response.ok) {
      throw new Error(`S3 answered ${response.status}`);
    }
  }
}
