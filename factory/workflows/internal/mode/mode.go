// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package mode selects how the workflows service runs.
package mode

// Skeleton reports whether to serve HTTP without starting a Temporal worker.
func Skeleton(deploymentName, buildID string) bool {
	return deploymentName == "" && buildID == ""
}
