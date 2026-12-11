// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package version is the version leaf: it prints the build version.
package version

import (
	"fmt"

	"go.tbhb.dev/tbhbdev/factory/support/output"
)

// Run writes version as a result: a text line, or a JSON object in JSON mode.
func Run(writer output.Writer, version string) error {
	err := writer.Result(version, map[string]string{"version": version})
	if err != nil {
		return fmt.Errorf("print version: %w", err)
	}

	return nil
}
