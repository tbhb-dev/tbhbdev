// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

/** Read the signed-in GitHub login, or nothing without a live session. */
export async function loadLogin() {
  try {
    const response = await fetch("/api/v1/me", { credentials: "same-origin" });
    if (!response.ok) return;
    const body: unknown = await response.json();
    if (!body || typeof body !== "object" || !("login" in body)) return;
    return typeof body.login === "string" ? body.login : undefined;
  } catch {
    return;
  }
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
