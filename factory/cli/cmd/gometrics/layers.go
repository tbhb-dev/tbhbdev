// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"strings"
)

const archConfig = ".go-arch-lint.yml"

var component = regexp.MustCompile(`^ {2}(\w[\w-]*):\s*\{\s*in:\s*([^\s,}]+)`)

// layers maps each package of the module in root to the go-arch-lint component
// whose directory holds it. A module without a config has no layers.
func layers(root string, packages []string) (map[string]string, error) {
	text, err := os.ReadFile(filepath.Clean(filepath.Join(root, archConfig)))
	if errors.Is(err, fs.ErrNotExist) {
		return map[string]string{}, nil
	}

	if err != nil {
		return nil, fmt.Errorf("read %s: %w", archConfig, err)
	}

	found := map[string]string{}

	for path, name := range components(string(text)) {
		for _, pkg := range packages {
			if pkg == path || strings.HasPrefix(pkg, path+".") {
				found[pkg] = name
			}
		}
	}

	return found, nil
}

// components reads the dotted package path of each component directory from
// the components section of a go-arch-lint config.
func components(text string) map[string]string {
	found := map[string]string{}
	inside := false

	for line := range strings.SplitSeq(text, "\n") {
		if line != "" && line[0] != ' ' && line[0] != '#' {
			inside = line == "components:"
		}

		if match := component.FindStringSubmatch(line); inside && match != nil {
			found[strings.ReplaceAll(strings.Trim(match[2], "/"), "/", ".")] = match[1]
		}
	}

	return found
}
