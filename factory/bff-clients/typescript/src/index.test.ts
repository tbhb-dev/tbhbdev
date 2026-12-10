// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { describe, expect, it } from "vitest";
import { createBffClient } from "./index.ts";

describe("createBffClient", () => {
  it("types a call to the web version path", async () => {
    const requested: string[] = [];
    const client = createBffClient({
      baseUrl: "https://app.example",
      fetch: async (request) => {
        requested.push(new URL(request.url).pathname);
        return Response.json({ version: "1.2.3", apiVersion: "4.5.6" });
      },
    });

    const { data, error } = await client.GET("/bff/web/v1/version");

    expect(requested).toEqual(["/bff/web/v1/version"]);
    expect(error).toBeUndefined();
    expect(data?.version).toBe("1.2.3");
    expect(data?.apiVersion).toBe("4.5.6");
  });

  it("calls the session path", async () => {
    const client = createBffClient({
      baseUrl: "https://app.example",
      fetch: async () => new Response(null, { status: 401 }),
    });

    const { response } = await client.GET("/bff/web/v1/me");

    expect(response.status).toBe(401);
  });
});
