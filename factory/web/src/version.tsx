// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { Root as Separator } from "@radix-ui/react-separator";
import { createBffClient } from "@tbhb-dev/bff-client";
import { createElement } from "react";

const client = createBffClient({});

export async function loadVersions() {
  const [web, backend] = await Promise.allSettled([
    fetch("/version.json", { cache: "no-store" }).then(async (response) => {
      if (!response.ok) return;
      const body: unknown = await response.json();
      if (!body || typeof body !== "object" || !("version" in body)) return;
      return typeof body.version === "string" ? body.version : undefined;
    }),
    client.GET("/bff/web/v1/version"),
  ]);
  return {
    web: web.status === "fulfilled" ? web.value : undefined,
    backend: backend.status === "fulfilled" ? backend.value.data : undefined,
  };
}

export function VersionPage({
  web,
  backend,
}: Awaited<ReturnType<typeof loadVersions>>) {
  return (
    <main>
      <h1>Versions</h1>
      <Separator decorative />
      <dl>
        <dt>Web</dt>
        <dd>{web ?? "Unavailable"}</dd>
        <dt>Frontend backend</dt>
        <dd>{backend?.version ?? "Unavailable"}</dd>
        <dt>API</dt>
        <dd>{backend?.apiVersion ?? "Unavailable"}</dd>
      </dl>
      <form action="/">
        {createElement("tbhb-button", { type: "submit" }, "Refresh")}
      </form>
    </main>
  );
}
