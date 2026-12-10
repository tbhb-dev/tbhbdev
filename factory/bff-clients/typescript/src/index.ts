// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import createClient, { type ClientOptions } from "openapi-fetch";
import type { paths } from "./schema.d.ts";

export type { components, paths } from "./schema.d.ts";

/** A typed client of the web frontend backend. */
export function createBffClient(options: ClientOptions) {
  return createClient<paths>(options);
}
