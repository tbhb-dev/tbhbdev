// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package attrs holds the host-health attribute names and values the worker
// reads. The attribute registry generates Python only, so a test compares
// these constants with the model file.
package attrs

const (
	// Target names the host a health check ran against.
	Target = "tbhb.host_health.target"
	// Check names the health check that ran.
	Check = "tbhb.host_health.check"

	// CheckReachable is a Check value: the host answered a probe.
	CheckReachable = "reachable"
	// CheckDisk is a Check value: the disk has room.
	CheckDisk = "disk"
	// CheckMemory is a Check value: the host has memory available.
	CheckMemory = "memory"
)
