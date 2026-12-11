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
import { loadSession, SessionPanel } from "./session.tsx";
import { loadVersions, VersionPage } from "./version.tsx";

const router = createBrowserRouter([
  {
    path: "/",
    loader: async () => ({
      session: await loadSession(),
      versions: await loadVersions(),
    }),
    Component: () => {
      const { session, versions } = useLoaderData<{
        session: Awaited<ReturnType<typeof loadSession>>;
        versions: Awaited<ReturnType<typeof loadVersions>>;
      }>();
      return (
        <>
          <SessionPanel {...session} />
          <VersionPage {...versions} />
        </>
      );
    },
    HydrateFallback: () => <main role="status">Loading versions…</main>,
  },
]);
createRoot(document.body).render(<RouterProvider router={router} />);
