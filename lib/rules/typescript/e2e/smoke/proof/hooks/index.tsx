// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

import { useState } from "react";

// Planted: a hook called under a condition.
export function Planted({ show }: { show: boolean }) {
  if (show) {
    useState(0);
  }
  return null;
}
