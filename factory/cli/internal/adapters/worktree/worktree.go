// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package worktree discovers Git worktrees from filesystem metadata.
package worktree

import (
	"bytes"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"strings"
)

// Paths gives the absolute worktree root, per-worktree Git directory, and shared Git directory.
type Paths struct {
	Root, GitDir, CommonDir string
}

// Resolve walks up from a directory. Inside Git metadata or outside a checkout it returns empty paths.
func Resolve(start string) (Paths, error) {
	var none Paths

	dir, err := filepath.Abs(start)
	if err != nil {
		return none, fmt.Errorf("absolute start: %w", err)
	}

	dir, err = filepath.EvalSymlinks(dir)
	if err != nil {
		return none, fmt.Errorf("resolve start: %w", err)
	}

	for {
		marker := filepath.Join(dir, ".git")

		_, markerErr := os.Lstat(marker)
		if !errors.Is(markerErr, fs.ErrNotExist) {
			return resolveMarker(dir, marker)
		}

		_, gitErr := commonDirectory(dir)
		if gitErr == nil || filepath.Dir(dir) == dir {
			return none, nil
		}

		dir = filepath.Dir(dir)
	}
}

var (
	errMetadata = errors.New("invalid Git metadata")
	headPattern = regexp.MustCompile(`^(ref:[ \t]*refs/\S+|[[:xdigit:]]{40}|[[:xdigit:]]{64})$`)
)

func resolveMarker(dir, marker string) (Paths, error) {
	var paths Paths

	info, err := os.Stat(marker)
	if err != nil {
		return paths, fmt.Errorf("inspect Git marker: %w", err)
	}

	gitDir := marker

	if !info.IsDir() {
		if !info.Mode().IsRegular() {
			return paths, fmt.Errorf("%s: %w", marker, errMetadata)
		}

		gitDir, err = pathFromFile(marker, "gitdir: ")
		if err != nil {
			return paths, err
		}
	}

	common, err := commonDirectory(gitDir)
	if err != nil {
		return paths, err
	}

	return Paths{Root: dir, GitDir: gitDir, CommonDir: common}, nil
}

func commonDirectory(dir string) (string, error) {
	head := filepath.Join(dir, "HEAD")
	data, headErr := os.ReadFile(filepath.Clean(head))

	if headErr != nil || !headPattern.Match(bytes.TrimSpace(data)) {
		return "", fmt.Errorf("%s: %w", head, errMetadata)
	}

	common, err := pathFromFile(filepath.Join(dir, "commondir"), "")
	switch {
	case errors.Is(err, fs.ErrNotExist):
		common = dir
	case err != nil:
		return "", err
	}

	for _, name := range []string{"objects", "refs"} {
		path := filepath.Join(common, name)
		info, statErr := os.Stat(path)

		if statErr != nil || !info.IsDir() {
			return "", fmt.Errorf("%s: %w", path, errMetadata)
		}
	}

	return common, nil
}

func pathFromFile(file, prefix string) (string, error) {
	data, err := os.ReadFile(filepath.Clean(file))
	if err != nil {
		return "", fmt.Errorf("read Git metadata: %w", err)
	}

	path, ok := strings.CutPrefix(strings.TrimRight(string(data), "\r\n"), prefix)
	if !ok || path == "" {
		return "", fmt.Errorf("%s: %w", file, errMetadata)
	}

	if filepath.IsAbs(path) {
		return filepath.Clean(path), nil
	}

	return filepath.Join(filepath.Dir(file), path), nil
}
