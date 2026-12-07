// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package siblingpin compares sibling Go module pins in go.mod and go.sum
// against a generated tag manifest.
package siblingpin

import (
	"fmt"
	"os"
	"strconv"
	"strings"
)

const siblingPrefix = "go.tbhb.dev/tbhbdev/factory/"

// ManifestEntry describes the latest ancestor tag for one sibling module.
type ManifestEntry struct {
	Module  string
	Version string
	Commit  string
	State   string
}

// Check verifies that sibling module pins in goModPath and goSumPath match
// manifestPath, rejecting local replacements, stale pins, stale sums, and
// (when release is true) untagged release source changes.
func Check(manifestPath, goModPath, goSumPath string, release bool) error {
	modBytes, err := os.ReadFile(goModPath)
	if err != nil {
		return fmt.Errorf("read go.mod: %w", err)
	}
	requires, err := parseGoMod(string(modBytes))
	if err != nil {
		return err
	}
	if len(requires) == 0 {
		return nil
	}

	manifestBytes, err := os.ReadFile(manifestPath)
	if err != nil {
		return fmt.Errorf("read manifest: %w", err)
	}
	manifest, err := parseManifest(string(manifestBytes))
	if err != nil {
		return err
	}

	sumBytes, err := os.ReadFile(goSumPath)
	if err != nil {
		return fmt.Errorf("read go.sum: %w", err)
	}
	sums := parseGoSum(string(sumBytes))

	for mod, wantVer := range requires {
		entry, ok := manifest[mod]
		if !ok || entry.Version == "none" {
			return fmt.Errorf("sibling %s has no ancestor tag in manifest", mod)
		}
		if wantVer != entry.Version {
			return fmt.Errorf("sibling %s pin %s does not match manifest %s", mod, wantVer, entry.Version)
		}
		if release && entry.State != "clean" {
			return fmt.Errorf("release source for sibling %s has untagged changes", mod)
		}
		if !sums[mod+" "+wantVer] || !sums[mod+" "+wantVer+"/go.mod"] {
			return fmt.Errorf("stale or missing go.sum entries for %s %s", mod, wantVer)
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
		if len(fields) != 4 {
			return nil, fmt.Errorf("invalid manifest line %q", line)
		}
		entries[fields[0]] = ManifestEntry{
			Module:  fields[0],
			Version: fields[1],
			Commit:  fields[2],
			State:   fields[3],
		}
	}
	return entries, nil
}

func parseGoMod(content string) (map[string]string, error) {
	requires := make(map[string]string)
	inRequire := false
	inReplace := false

	for raw := range strings.SplitSeq(content, "\n") {
		code, comment, _ := strings.Cut(raw, "//")
		line := strings.TrimSpace(code)
		if line == "" {
			continue
		}
		if line == ")" {
			inRequire = false
			inReplace = false
			continue
		}
		if strings.HasPrefix(line, "require (") {
			inRequire = true
			continue
		}
		if strings.HasPrefix(line, "replace (") {
			inReplace = true
			continue
		}

		if inReplace || strings.HasPrefix(line, "replace ") {
			spec := strings.TrimPrefix(line, "replace ")
			if err := checkReplace(spec); err != nil {
				return nil, err
			}
			continue
		}

		if inRequire || strings.HasPrefix(line, "require ") {
			spec := strings.TrimPrefix(line, "require ")
			fields := strings.Fields(spec)
			if len(fields) < 2 {
				continue
			}
			mod, ver := fields[0], fields[1]
			if !strings.HasPrefix(mod, siblingPrefix) {
				continue
			}
			if strings.Contains(comment, "indirect") {
				return nil, fmt.Errorf("sibling %s must be a direct dependency", mod)
			}
			if !isReleaseSemver(ver) {
				return nil, fmt.Errorf("sibling %s uses untagged version %s", mod, ver)
			}
			requires[mod] = ver
		}
	}
	return requires, nil
}

func checkReplace(spec string) error {
	left, right, ok := strings.Cut(spec, "=>")
	if !ok {
		return nil
	}
	leftFields := strings.Fields(left)
	rightFields := strings.Fields(right)
	if len(leftFields) == 0 || len(rightFields) == 0 {
		return nil
	}
	if strings.HasPrefix(leftFields[0], siblingPrefix) {
		return fmt.Errorf("sibling replace directive is forbidden: %s", leftFields[0])
	}
	target := rightFields[0]
	if strings.HasPrefix(target, "./") || strings.HasPrefix(target, "../") || strings.HasPrefix(target, "/") {
		return fmt.Errorf("local replace directive is forbidden: %s", target)
	}
	return nil
}

func parseGoSum(content string) map[string]bool {
	sums := make(map[string]bool)
	for raw := range strings.SplitSeq(content, "\n") {
		fields := strings.Fields(raw)
		if len(fields) != 3 || !strings.HasPrefix(fields[2], "h1:") {
			continue
		}
		sums[fields[0]+" "+fields[1]] = true
	}
	return sums
}

func isReleaseSemver(v string) bool {
	rest, ok := strings.CutPrefix(v, "v")
	if !ok {
		return false
	}
	parts := strings.Split(rest, ".")
	if len(parts) != 3 {
		return false
	}
	for _, p := range parts {
		if p == "" {
			return false
		}
		if len(p) > 1 && p[0] == '0' {
			return false
		}
		if _, err := strconv.Atoi(p); err != nil {
			return false
		}
	}
	return true
}
