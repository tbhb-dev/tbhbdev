// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package budget holds the pure checks behind the startup budgets in the Go performance standard.
package budget

import (
	"regexp"
	"slices"
	"strconv"
	"strings"
)

const percent = 100

// Trace is the total of a `GODEBUG=inittrace=1` run.
type Trace struct {
	Packages []string
	Bytes    int
	Allocs   int
}

var initLine = regexp.MustCompile(`^init (\S+) @\S+ ms, \S+ ms clock, (\d+) bytes, (\d+) allocs$`)

// ParseTrace sums the init lines in text and ignores every other line.
func ParseTrace(text string) Trace {
	var trace Trace

	for line := range strings.SplitSeq(text, "\n") {
		match := initLine.FindStringSubmatch(strings.TrimSpace(line))
		if match == nil {
			continue
		}

		size, _ := strconv.Atoi(match[2])
		allocs, _ := strconv.Atoi(match[3])
		trace.Packages = append(trace.Packages, match[1])
		trace.Bytes += size
		trace.Allocs += allocs
	}

	return trace
}

// Unlisted returns the packages in got that are not in the allowlist.
func Unlisted(got, allowed []string) []string {
	var extra []string

	for _, pkg := range got {
		if !slices.Contains(allowed, pkg) {
			extra = append(extra, pkg)
		}
	}

	return extra
}

// Forbidden returns the labels that contain any of the forbidden fragments.
func Forbidden(labels, fragments []string) []string {
	var found []string

	for _, label := range labels {
		for _, fragment := range fragments {
			if strings.Contains(label, fragment) {
				found = append(found, label)

				break
			}
		}
	}

	return found
}

// Ceiling returns the baseline plus the margin in percent, rounded up.
func Ceiling(baseline, margin int) int {
	return baseline + (baseline*margin+percent-1)/percent
}
