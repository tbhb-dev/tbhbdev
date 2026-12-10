// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package contentschemas finds the CUE schema files a content schema
// selection names. The shared schemas live with the CLI and the issue
// variants with the project-management templates.
package contentschemas

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
)

// Paths returns the absolute path of each named file under the checkout at
// root. A name is a bare file name, looked up in the shared schemas first.
func Paths(root string, names []string) ([]string, error) {
	dirs := []string{
		filepath.Join(root, "factory", "cli", "schemas"),
		filepath.Join(root, "factory", "cli", "src", "tbhbdev", "pm", "schemas"),
	}
	paths := make([]string, 0, len(names))

	for _, name := range names {
		if filepath.Base(name) != name {
			return nil, fmt.Errorf("schema name %q is not a bare file name", name)
		}

		found := false

		for _, dir := range dirs {
			path := filepath.Join(dir, name)
			if _, err := os.Stat(path); err == nil {
				paths, found = append(paths, path), true

				break
			}
		}

		if !found {
			return nil, errors.New("no schema file named " + name)
		}
	}

	return paths, nil
}
