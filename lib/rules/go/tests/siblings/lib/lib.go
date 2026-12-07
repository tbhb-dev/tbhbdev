// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package lib is the sibling module app depends on.
package lib

// Positive names a number above zero.
func Positive() string { return "positive" }

// NonPositive names zero and the numbers below it.
func NonPositive() string { return "non-positive" }
