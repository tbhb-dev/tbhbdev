// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package version is the version leaf: it prints the build version.
package version

import (
	"fmt"
	"io"
)

// Run prints version to stdout.
func Run(stdout io.Writer, version string) error {
	_, err := fmt.Fprintln(stdout, version)
	if err != nil {
		return fmt.Errorf("print version: %w", err)
	}

	return nil
}
