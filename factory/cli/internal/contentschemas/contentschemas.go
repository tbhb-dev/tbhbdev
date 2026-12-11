// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package contentschemas finds the CUE schema files a content schema
// selection names. Every schema lives in the CLI schemas folder.
package contentschemas

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
)

// ErrName means a schema name is not a bare file name, or no schema has it.
var ErrName = errors.New("unusable schema name")

// Paths returns the absolute path of each named file under the checkout at
// root. A name is a bare file name in the CLI schemas folder.
func Paths(root string, names []string) ([]string, error) {
	dir := filepath.Join(root, "factory", "cli", "schemas")
	paths := make([]string, 0, len(names))

	for _, name := range names {
		if filepath.Base(name) != name {
			return nil, fmt.Errorf("%w: %q is not a bare file name", ErrName, name)
		}

		path := filepath.Join(dir, name)

		_, err := os.Stat(path)
		if err != nil {
			return nil, fmt.Errorf("%w: no schema file named %q", ErrName, name)
		}

		paths = append(paths, path)
	}

	return paths, nil
}
