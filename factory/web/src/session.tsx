// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

export async function loadSession() {
  try {
    const response = await fetch("/api/v1/me", { credentials: "same-origin" });
    if (!response.ok) return { login: undefined };
    const body: unknown = await response.json();
    if (!body || typeof body !== "object" || !("login" in body)) {
      return { login: undefined };
    }
    return { login: typeof body.login === "string" ? body.login : undefined };
  } catch {
    return { login: undefined };
  }
}

export function SessionPanel({
  login,
}: Awaited<ReturnType<typeof loadSession>>) {
  if (login === undefined) return <a href="/auth/login/github">Log in</a>;
  return (
    <form method="post" action="/auth/logout">
      <p>{login}</p>
      <button type="submit">Log out</button>
    </form>
  );
}
