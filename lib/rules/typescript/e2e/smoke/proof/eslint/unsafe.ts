// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Planted: a member read on a value typed `any`, which only a type-aware
// rule can see.
export function planted(value: any): unknown {
  return value.name;
}
