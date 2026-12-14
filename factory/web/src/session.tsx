// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { getMe } from "@tbhb-dev/bff-client";

/** What a failed or successful session read says about the visitor. */
export type Identity =
  | { kind: "signed-in"; login: string }
  | { kind: "signed-out" }
  | { kind: "unavailable" };

/**
 * Read the signed-in GitHub login. Only a rejected session (401) is signed
 * out; every other failure leaves the identity unknown.
 */
export async function loadLogin(signal: AbortSignal): Promise<Identity> {
  const session = await getMe(signal);
  if (session.kind === "ok") {
    return { kind: "signed-in", login: session.data.login };
  }
  return session.kind === "unauthenticated"
    ? { kind: "signed-out" }
    : { kind: "unavailable" };
}

export function SessionPanel({ identity }: { identity: Identity }) {
  if (identity.kind === "signed-out") {
    return <a href="/auth/login/github">Log in</a>;
  }
  if (identity.kind === "unavailable") {
    return (
      <form action="/" role="status">
        <span>Session unavailable</span>
        <button type="submit">Retry</button>
      </form>
    );
  }
  return (
    <div>
      <span>{identity.login}</span>
      <form method="post" action="/auth/logout">
        <button type="submit">Log out</button>
      </form>
    </div>
  );
}
