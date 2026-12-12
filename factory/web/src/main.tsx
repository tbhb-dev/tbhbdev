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
import { loadLogin, SessionPanel } from "./session.tsx";
import { loadVersions, VersionPage } from "./version.tsx";

const router = createBrowserRouter([
  {
    path: "/",
    loader: async () => ({
      versions: await loadVersions(),
      login: await loadLogin(),
    }),
    Component: () => {
      const { versions, login } = useLoaderData<{
        versions: Awaited<ReturnType<typeof loadVersions>>;
        login: string | undefined;
      }>();
      return (
        <>
          <SessionPanel login={login} />
          <VersionPage {...versions} />
        </>
      );
    },
    HydrateFallback: () => <main role="status">Loading versions…</main>,
  },
]);
createRoot(document.body).render(<RouterProvider router={router} />);
