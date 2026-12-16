// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package ids

import (
	"strconv"
	"strings"
)

const (
	buildBranchPrefix = "agent/build/"
	minBuildSegments  = 2
	maxBuildSegments  = 3
	partSegmentIndex  = 2
)

// BuildBranch holds the issue and attempt parsed from a canonical agent/build branch.
type BuildBranch struct {
	Issue string
	K     int
}

// ParseBuildBranch parses agent/build/<issue>/<k> with at most one optional /<part> suffix.
func ParseBuildBranch(branch string) (BuildBranch, bool) {
	suffix, hasPrefix := strings.CutPrefix(branch, buildBranchPrefix)
	if !hasPrefix {
		return BuildBranch{Issue: "", K: 0}, false
	}

	parts := strings.Split(suffix, "/")
	if len(parts) < minBuildSegments || len(parts) > maxBuildSegments {
		return BuildBranch{Issue: "", K: 0}, false
	}

	issue, rawAttempt := parts[0], parts[1]
	if !isBranchToken(issue) {
		return BuildBranch{Issue: "", K: 0}, false
	}

	attempt, validAttempt := parsePositiveCanonicalInt(rawAttempt)
	if !validAttempt {
		return BuildBranch{Issue: "", K: 0}, false
	}

	if len(parts) == maxBuildSegments && !isBranchToken(parts[partSegmentIndex]) {
		return BuildBranch{Issue: "", K: 0}, false
	}

	return BuildBranch{Issue: issue, K: attempt}, true
}

func isBranchToken(token string) bool {
	if token == "" || !isASCIIAlphaNum(token[0]) {
		return false
	}

	for idx := range len(token) {
		char := token[idx]
		if !isASCIIAlphaNum(char) && char != '-' && char != '_' {
			return false
		}
	}

	return true
}

func isASCIIAlphaNum(char byte) bool {
	return (char >= 'a' && char <= 'z') || (char >= 'A' && char <= 'Z') || (char >= '0' && char <= '9')
}

func parsePositiveCanonicalInt(raw string) (int, bool) {
	if raw == "" || raw[0] < '1' || raw[0] > '9' {
		return 0, false
	}

	for idx := range len(raw) {
		if raw[idx] < '0' || raw[idx] > '9' {
			return 0, false
		}
	}

	value, err := strconv.Atoi(raw)
	if err != nil || value <= 0 {
		return 0, false
	}

	return value, true
}
