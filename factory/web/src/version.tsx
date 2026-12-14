// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { Root as Separator } from "@radix-ui/react-separator";
import { getVersion } from "@tbhb-dev/bff-client";
import { createElement } from "react";

export async function loadVersions(signal: AbortSignal) {
  const [web, backend] = await Promise.all([
    fetch("/version.json", { cache: "no-store", signal })
      .then(async (response) => {
        if (!response.ok) return;
        const body: unknown = await response.json();
        if (!body || typeof body !== "object" || !("version" in body)) return;
        return typeof body.version === "string" ? body.version : undefined;
      })
      .catch(() => undefined),
    getVersion(signal),
  ]);
  return {
    web,
    backend: backend.kind === "ok" ? backend.data : undefined,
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
