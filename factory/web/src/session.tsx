// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { getMe } from "@tbhb-dev/bff-client";

/** Read the signed-in GitHub login, or nothing without a live session. */
export async function loadLogin(signal: AbortSignal) {
  const session = await getMe(signal);
  return session.kind === "ok" ? session.data.login : undefined;
}

export function SessionPanel({ login }: { login: string | undefined }) {
  if (login === undefined) return <a href="/auth/login/github">Log in</a>;
  return (
    <div>
      <span>{login}</span>
      <form method="post" action="/auth/logout">
        <button type="submit">Log out</button>
      </form>
    </div>
  );
}
