// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package siblingpin compares sibling Go module pins in go.mod and go.sum
// against a generated tag manifest.
package siblingpin

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"strings"
)

const (
	siblingPrefix      = "go.tbhb.dev/tbhbdev/factory/"
	manifestFieldCount = 4
)

var (
	errNoAncestorTag   = errors.New("sibling has no ancestor tag in manifest")
	errPinMismatch     = errors.New("sibling pin does not match manifest")
	errUntaggedChanges = errors.New("release source for sibling has untagged changes")
	errStaleGoSum      = errors.New("stale or missing go.sum entries")
	errInvalidManifest = errors.New("invalid manifest line")
	errSiblingReplace  = errors.New("sibling replace directive is forbidden")
	errLocalReplace    = errors.New("local replace directive is forbidden")
	errIndirectSibling = errors.New("sibling must be a direct dependency")
	errUntaggedSibling = errors.New("sibling uses untagged version")
)

// ManifestEntry describes the latest ancestor tag for one sibling module.
type ManifestEntry struct {
	Version string
	State   string
}

// Check verifies that sibling module pins in goModPath and goSumPath match
// manifestPath, rejecting local replacements, stale pins, stale sums, and
// (when release is true) untagged release source changes.
func Check(manifestPath, goModPath, goSumPath string, release bool) error {
	modBytes, err := readFile(goModPath)
	if err != nil {
		return fmt.Errorf("read go.mod: %w", err)
	}

	requires, err := parseGoMod(string(modBytes))
	if err != nil || len(requires) == 0 {
		return err
	}

	manifestBytes, err := readFile(manifestPath)
	if err != nil {
		return fmt.Errorf("read manifest: %w", err)
	}

	manifest, err := parseManifest(string(manifestBytes))
	if err != nil {
		return err
	}

	sumBytes, err := readFile(goSumPath)
	if err != nil {
		return fmt.Errorf("read go.sum: %w", err)
	}

	return verifyRequires(requires, manifest, parseGoSum(string(sumBytes)), release)
}

func readFile(path string) ([]byte, error) {
	resolved, err := filepath.EvalSymlinks(path)
	if err != nil {
		return nil, fmt.Errorf("resolve %s: %w", path, err)
	}

	dir, file := filepath.Split(resolved)
	if dir == "" {
		dir = "."
	}

	root, err := os.OpenRoot(dir)
	if err != nil {
		return nil, fmt.Errorf("open root %s: %w", dir, err)
	}

	data, err := root.ReadFile(file)
	closeErr := root.Close()

	if err != nil {
		return nil, fmt.Errorf("read %s: %w", file, err)
	}

	if closeErr != nil {
		return nil, fmt.Errorf("close root %s: %w", dir, closeErr)
	}

	return data, nil
}

func verifyRequires(
	requires map[string]string,
	manifest map[string]ManifestEntry,
	sums map[string]bool,
	release bool,
) error {
	for mod, wantVer := range requires {
		entry, ok := manifest[mod]
		if !ok || entry.Version == "none" {
			return fmt.Errorf("%w: %s", errNoAncestorTag, mod)
		}

		if wantVer != entry.Version {
			return fmt.Errorf("%w: %s pin %s != %s", errPinMismatch, mod, wantVer, entry.Version)
		}

		if release && entry.State != "clean" {
			return fmt.Errorf("%w: %s", errUntaggedChanges, mod)
		}

		if !sums[mod+" "+wantVer] || !sums[mod+" "+wantVer+"/go.mod"] {
			return fmt.Errorf("%w: %s %s", errStaleGoSum, mod, wantVer)
		}
	}

	return nil
}

func parseManifest(content string) (map[string]ManifestEntry, error) {
	entries := make(map[string]ManifestEntry)

	for raw := range strings.SplitSeq(content, "\n") {
		line := strings.TrimSpace(raw)
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}

		fields := strings.Fields(line)
		if len(fields) != manifestFieldCount {
			return nil, fmt.Errorf("%w: %q", errInvalidManifest, line)
		}

		entries[fields[0]] = ManifestEntry{Version: fields[1], State: fields[3]}
	}

	return entries, nil
}

func parseGoMod(content string) (map[string]string, error) {
	requires := make(map[string]string)
	section := ""

	for raw := range strings.SplitSeq(content, "\n") {
		code, comment, _ := strings.Cut(raw, "//")
		line := strings.TrimSpace(code)

		switch {
		case line == "", line == ")":
			if line == ")" {
				section = ""
			}
		case strings.HasPrefix(line, "require ("):
			section = "require"
		case strings.HasPrefix(line, "replace ("):
			section = "replace"
		case section == "replace" || strings.HasPrefix(line, "replace "):
			err := checkReplaceLine(line)
			if err != nil {
				return nil, err
			}
		case section == "require" || strings.HasPrefix(line, "require "):
			err := parseRequireLine(line, comment, requires)
			if err != nil {
				return nil, err
			}
		}
	}

	return requires, nil
}

func checkReplaceLine(line string) error {
	left, right, ok := strings.Cut(strings.TrimPrefix(line, "replace "), "=>")
	leftFields, rightFields := strings.Fields(left), strings.Fields(right)

	if !ok || len(leftFields) == 0 || len(rightFields) == 0 {
		return nil
	}

	if strings.HasPrefix(leftFields[0], siblingPrefix) {
		return fmt.Errorf("%w: %s", errSiblingReplace, leftFields[0])
	}

	if strings.HasPrefix(rightFields[0], "./") ||
		strings.HasPrefix(rightFields[0], "../") ||
		strings.HasPrefix(rightFields[0], "/") {
		return fmt.Errorf("%w: %s", errLocalReplace, rightFields[0])
	}

	return nil
}

func parseRequireLine(line, comment string, requires map[string]string) error {
	fields := strings.Fields(strings.TrimPrefix(line, "require "))
	if len(fields) < 2 || !strings.HasPrefix(fields[0], siblingPrefix) {
		return nil
	}

	if strings.Contains(comment, "indirect") {
		return fmt.Errorf("%w: %s", errIndirectSibling, fields[0])
	}

	if !isReleaseSemver(fields[1]) {
		return fmt.Errorf("%w: %s %s", errUntaggedSibling, fields[0], fields[1])
	}

	requires[fields[0]] = fields[1]

	return nil
}

func parseGoSum(content string) map[string]bool {
	sums := make(map[string]bool)

	for raw := range strings.SplitSeq(content, "\n") {
		if fields := strings.Fields(raw); len(fields) == 3 && strings.HasPrefix(fields[2], "h1:") {
			sums[fields[0]+" "+fields[1]] = true
		}
	}

	return sums
}

func isReleaseSemver(version string) bool {
	rest, ok := strings.CutPrefix(version, "v")

	parts := strings.Split(rest, ".")
	if !ok || len(parts) != 3 {
		return false
	}

	for _, part := range parts {
		if part == "" || (len(part) > 1 && part[0] == '0') {
			return false
		}

		_, err := strconv.Atoi(part)
		if err != nil {
			return false
		}
	}

	return true
}
