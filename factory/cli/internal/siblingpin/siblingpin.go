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
	Version string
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
	if err != nil || len(requires) == 0 {
		return err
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
			left, right, ok := strings.Cut(strings.TrimPrefix(line, "replace "), "=>")
			lf, rf := strings.Fields(left), strings.Fields(right)
			if ok && len(lf) > 0 && len(rf) > 0 {
				if strings.HasPrefix(lf[0], siblingPrefix) {
					return nil, fmt.Errorf("sibling replace directive is forbidden: %s", lf[0])
				}
				if strings.HasPrefix(rf[0], "./") || strings.HasPrefix(rf[0], "../") || strings.HasPrefix(rf[0], "/") {
					return nil, fmt.Errorf("local replace directive is forbidden: %s", rf[0])
				}
			}
		case section == "require" || strings.HasPrefix(line, "require "):
			fields := strings.Fields(strings.TrimPrefix(line, "require "))
			if len(fields) < 2 || !strings.HasPrefix(fields[0], siblingPrefix) {
				continue
			}
			if strings.Contains(comment, "indirect") {
				return nil, fmt.Errorf("sibling %s must be a direct dependency", fields[0])
			}
			if !isReleaseSemver(fields[1]) {
				return nil, fmt.Errorf("sibling %s uses untagged version %s", fields[0], fields[1])
			}
			requires[fields[0]] = fields[1]
		}
	}
	return requires, nil
}

func parseGoSum(content string) map[string]bool {
	sums := make(map[string]bool)
	for raw := range strings.SplitSeq(content, "\n") {
		if f := strings.Fields(raw); len(f) == 3 && strings.HasPrefix(f[2], "h1:") {
			sums[f[0]+" "+f[1]] = true
		}
	}
	return sums
}

func isReleaseSemver(v string) bool {
	rest, ok := strings.CutPrefix(v, "v")
	parts := strings.Split(rest, ".")
	if !ok || len(parts) != 3 {
		return false
	}
	for _, p := range parts {
		if p == "" || (len(p) > 1 && p[0] == '0') {
			return false
		}
		if _, err := strconv.Atoi(p); err != nil {
			return false
		}
	}
	return true
}
