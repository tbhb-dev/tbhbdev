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
	"regexp"
	"strings"
)

const (
	siblingPrefix      = "go.tbhb.dev/tbhbdev/factory/"
	manifestFieldCount = 4
)

var (
	errPinCheck     = errors.New("siblingpin")
	releaseSemverRe = regexp.MustCompile(`^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$`)
)

type manifestEntry struct {
	version, state string
}

// Check verifies that sibling module pins in goModPath and goSumPath match
// manifestPath, rejecting local replacements, stale pins, stale sums, and
// (when release is true) untagged release source changes.
func Check(manifestPath, goModPath, goSumPath string, release bool) error {
	modBytes, err := readFile(goModPath)
	if err != nil {
		return err
	}

	requires, err := parseGoMod(string(modBytes))
	if err != nil || len(requires) == 0 {
		return err
	}

	manifestBytes, err := readFile(manifestPath)
	if err != nil {
		return err
	}

	manifest, err := parseManifest(string(manifestBytes))
	if err != nil {
		return err
	}

	sumBytes, err := readFile(goSumPath)
	if err != nil {
		return err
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
	if closeErr := root.Close(); err == nil {
		err = closeErr
	}

	if err != nil {
		return nil, fmt.Errorf("read %s: %w", file, err)
	}

	return data, nil
}

func verifyRequires(
	requires map[string]string, manifest map[string]manifestEntry, sums map[string]bool, release bool,
) error {
	for mod, wantVer := range requires {
		entry, ok := manifest[mod]
		if !ok || entry.version == "none" {
			return fmt.Errorf("%w: %s has no ancestor tag in manifest", errPinCheck, mod)
		}

		if wantVer != entry.version {
			return fmt.Errorf("%w: %s pin %s does not match manifest %s", errPinCheck, mod, wantVer, entry.version)
		}

		if release && entry.state != "clean" {
			return fmt.Errorf("%w: release source for %s has untagged changes", errPinCheck, mod)
		}

		if !sums[mod+" "+wantVer] || !sums[mod+" "+wantVer+"/go.mod"] {
			return fmt.Errorf("%w: stale or missing go.sum entries for %s %s", errPinCheck, mod, wantVer)
		}
	}

	return nil
}

func parseManifest(content string) (map[string]manifestEntry, error) {
	entries := make(map[string]manifestEntry)

	for raw := range strings.SplitSeq(content, "\n") {
		line := strings.TrimSpace(raw)
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}

		fields := strings.Fields(line)
		if len(fields) != manifestFieldCount {
			return nil, fmt.Errorf("%w: invalid manifest line %q", errPinCheck, line)
		}

		entries[fields[0]] = manifestEntry{version: fields[1], state: fields[3]}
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
		return fmt.Errorf("%w: sibling replace directive is forbidden: %s", errPinCheck, leftFields[0])
	}

	target := rightFields[0]
	if strings.HasPrefix(target, "./") || strings.HasPrefix(target, "../") || strings.HasPrefix(target, "/") {
		return fmt.Errorf("%w: local replace directive is forbidden: %s", errPinCheck, target)
	}

	return nil
}

func parseRequireLine(line, comment string, requires map[string]string) error {
	fields := strings.Fields(strings.TrimPrefix(line, "require "))
	if len(fields) < 2 || !strings.HasPrefix(fields[0], siblingPrefix) {
		return nil
	}

	if strings.Contains(comment, "indirect") {
		return fmt.Errorf("%w: %s must be a direct dependency", errPinCheck, fields[0])
	}

	if !releaseSemverRe.MatchString(fields[1]) {
		return fmt.Errorf("%w: %s uses untagged version %s", errPinCheck, fields[0], fields[1])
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
