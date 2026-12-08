// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package exit holds the process exit codes of host-health.
package exit

// Exit codes of the host-health process.
const (
	// OK means the worker stopped after a stop signal.
	OK = 0
	// Failure means the worker could not serve and stopped.
	Failure = 1
	// Usage means a flag is missing or invalid.
	Usage = 2
)
