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
import { loadVersions, VersionPage } from "./version.tsx";

const router = createBrowserRouter([
  {
    path: "/",
    loader: loadVersions,
    Component: () => <VersionPage {...useLoaderData<typeof loadVersions>()} />,
    HydrateFallback: () => <main role="status">Loading versions…</main>,
  },
]);
createRoot(document.body).render(<RouterProvider router={router} />);
