// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import "@tbhb-dev/components/button";
import "@tbhb-dev/tokens-css/tokens.css";
import { createRoot } from "react-dom/client";
import {
  createBrowserRouter,
  RouterProvider,
  useLoaderData,
} from "react-router";
import { type Identity, loadLogin, SessionPanel } from "./session.tsx";
import { loadVersions, VersionPage } from "./version.tsx";

const router = createBrowserRouter([
  {
    path: "/",
    // Both loaders share request.signal, so the adapter gives them one
    // refresh deadline and one retry.
    loader: async ({ request }) => {
      const [versions, login] = await Promise.all([
        loadVersions(request.signal),
        loadLogin(request.signal),
      ]);
      return { versions, login };
    },
    Component: () => {
      const { versions, login } = useLoaderData<{
        versions: Awaited<ReturnType<typeof loadVersions>>;
        login: Identity;
      }>();
      return (
        <>
          <SessionPanel identity={login} />
          <VersionPage {...versions} />
        </>
      );
    },
    HydrateFallback: () => <main role="status">Loading versions…</main>,
  },
]);
createRoot(document.body).render(<RouterProvider router={router} />);
