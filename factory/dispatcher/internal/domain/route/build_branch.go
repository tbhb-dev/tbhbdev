// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package route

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

// buildBranchKey derives build/<issue>/<k> from a canonical agent/build/<issue>/<k>[/<part>] branch.
func buildBranchKey(branch string) string {
	suffix, hasPrefix := strings.CutPrefix(branch, buildBranchPrefix)
	if !hasPrefix {
		return ""
	}

	parts := strings.Split(suffix, "/")
	if len(parts) < minBuildSegments || len(parts) > maxBuildSegments {
		return ""
	}

	issue, attempt := parts[0], parts[1]
	if !isBranchToken(issue) || !isPositiveCanonicalInt(attempt) {
		return ""
	}

	if len(parts) == maxBuildSegments && !isBranchToken(parts[partSegmentIndex]) {
		return ""
	}

	return "build/" + issue + "/" + attempt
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

func isPositiveCanonicalInt(raw string) bool {
	if raw == "" || raw[0] < '1' || raw[0] > '9' {
		return false
	}

	for idx := range len(raw) {
		if raw[idx] < '0' || raw[idx] > '9' {
			return false
		}
	}

	value, err := strconv.Atoi(raw)

	return err == nil && value > 0
}
