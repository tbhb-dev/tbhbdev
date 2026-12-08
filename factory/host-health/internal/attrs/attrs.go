// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package attrs holds the host-health attribute names and values.
//
// The registry in lib/semconv generates Python only, so these constants are
// written by hand. A test fails when one differs from the registry model.
package attrs

const (
	// Target names the host a health check ran against.
	Target = "tbhb.host_health.target"
	// Check names the health check that ran.
	Check = "tbhb.host_health.check"
)

// The values of the Check attribute.
const (
	CheckReachable = "reachable"
	CheckDisk      = "disk"
	CheckMemory    = "memory"
)
