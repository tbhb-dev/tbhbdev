// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

// ExitCode exposes the exit class mapping to the external tests.
func ExitCode(err error) int { return exitCode(err) }
