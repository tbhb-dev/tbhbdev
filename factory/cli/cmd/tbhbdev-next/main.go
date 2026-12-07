// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-next is the Go command-line entry point.
package main

import (
	"os"
	"runtime"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/telemetry"
)

func main() {
	managedPath := "/etc/claude-code/managed-settings.json"
	if runtime.GOOS == "darwin" {
		managedPath = "/Library/Application Support/ClaudeCode/managed-settings.json"
	}

	// The invocation exporter will consume the resolved endpoint when it is wired in.
	_ = telemetry.Discover(os.Getenv, managedPath)
}
