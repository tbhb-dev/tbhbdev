// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package sandbox

import (
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"maps"
	"os"
	"slices"
	"strings"

	_ "embed"
)

//go:embed srt_stubs.json
var srtStubsManifest []byte

const (
	gitInfoDirMode     = 0o700
	gitExcludeFileMode = 0o600
)

var (
	errNotGitClone        = errors.New("workspace is not a git clone")
	errInvalidGitMetadata = errors.New("unexpected git metadata")
)

type stubManifest struct {
	Paths []string `json:"paths"`
}

// ExcludeText returns the root-anchored info/exclude lines for the pinned srt release.
func ExcludeText() (string, error) {
	var manifest stubManifest

	err := json.Unmarshal(srtStubsManifest, &manifest)
	if err != nil {
		return "", fmt.Errorf("parse srt_stubs.json: %w", err)
	}

	unique := map[string]struct{}{
		".claude/agents":   {},
		".claude/commands": {},
	}
	for _, entry := range manifest.Paths {
		unique[entry] = struct{}{}
	}

	var builder strings.Builder

	for _, entry := range slices.Sorted(maps.Keys(unique)) {
		builder.WriteByte('/')
		builder.WriteString(entry)
		builder.WriteByte('\n')
	}

	return builder.String(), nil
}

// WriteInfoExclude writes the pinned srt stub exclusions into workspace/.git/info/exclude
// before srt starts, preserving any existing entries.
func WriteInfoExclude(workspace string) (retErr error) {
	exclude, err := ExcludeText()
	if err != nil {
		return err
	}

	root, err := os.OpenRoot(workspace)
	if err != nil {
		return fmt.Errorf("open workspace %q: %w", workspace, err)
	}

	defer func() {
		closeErr := root.Close()
		if retErr == nil && closeErr != nil {
			retErr = fmt.Errorf("close workspace root: %w", closeErr)
		}
	}()

	err = requireDir(root, ".git", errNotGitClone)
	if err != nil {
		return err
	}

	err = ensureInfoDir(root)
	if err != nil {
		return err
	}

	existing, err := readExistingExclude(root)
	if err != nil {
		return err
	}

	merged, changed := mergeExcludeLines(existing, exclude)
	if !changed {
		return nil
	}

	err = root.WriteFile(".git/info/exclude", []byte(merged), gitExcludeFileMode)
	if err != nil {
		return fmt.Errorf("write .git/info/exclude: %w", err)
	}

	return nil
}

func requireDir(root *os.Root, name string, missingErr error) error {
	info, err := root.Lstat(name)
	if err != nil {
		if errors.Is(err, fs.ErrNotExist) {
			return fmt.Errorf("%w: %s", missingErr, name)
		}

		return fmt.Errorf("stat %s: %w", name, err)
	}

	if info.Mode()&os.ModeSymlink != 0 || !info.IsDir() {
		return fmt.Errorf("%w: %s", errInvalidGitMetadata, name)
	}

	return nil
}

func ensureInfoDir(root *os.Root) error {
	err := requireDir(root, ".git/info", fs.ErrNotExist)
	if !errors.Is(err, fs.ErrNotExist) {
		return err
	}

	mkdirErr := root.Mkdir(".git/info", gitInfoDirMode)
	if mkdirErr != nil {
		return fmt.Errorf("create .git/info: %w", mkdirErr)
	}

	return nil
}

func readExistingExclude(root *os.Root) (string, error) {
	info, err := root.Lstat(".git/info/exclude")
	if err != nil {
		if errors.Is(err, fs.ErrNotExist) {
			return "", nil
		}

		return "", fmt.Errorf("stat .git/info/exclude: %w", err)
	}

	if info.Mode()&os.ModeSymlink != 0 || !info.Mode().IsRegular() {
		return "", fmt.Errorf("%w: .git/info/exclude", errInvalidGitMetadata)
	}

	raw, readErr := root.ReadFile(".git/info/exclude")
	if readErr != nil {
		return "", fmt.Errorf("read .git/info/exclude: %w", readErr)
	}

	return string(raw), nil
}

func mergeExcludeLines(existing, exclude string) (string, bool) {
	if existing == "" {
		return exclude, true
	}

	seen := make(map[string]struct{})
	for line := range strings.SplitSeq(existing, "\n") {
		seen[line] = struct{}{}
	}

	var builder strings.Builder
	builder.WriteString(existing)

	if !strings.HasSuffix(existing, "\n") {
		builder.WriteByte('\n')
	}

	added := false

	for line := range strings.SplitSeq(strings.TrimSuffix(exclude, "\n"), "\n") {
		if _, ok := seen[line]; line != "" && !ok {
			builder.WriteString(line)
			builder.WriteByte('\n')

			added = true
		}
	}

	if !added {
		return existing, false
	}

	return builder.String(), true
}
