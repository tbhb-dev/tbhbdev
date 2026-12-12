// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package repofilter parses the repository scope that factory services take
// from TBHBDEV_<SERVICE>_REPOSITORIES and --repositories, and matches
// repositories against it.
//
// # Production callers
//
// factory/events/internal/cmd/serve, factory/events/internal/domain/intake,
// factory/github-metrics/internal/adapters/receiver,
// factory/github-metrics/internal/cli, factory/github-metrics/internal/domain/reconcile.
//
// # Test callers
//
// factory/events/internal/adapters/httpin,
// factory/github-metrics/internal/adapters/receiver, factory/github-metrics/internal/cli,
// factory/github-metrics/internal/domain/reconcile, factory/support/repofilter.
//
// # Planned consumers
//
// None recorded.
package repofilter

import (
	"errors"
	"fmt"
	"regexp"
	"strings"
)

var (
	patternSyntax = regexp.MustCompile(`^[a-zA-Z0-9*-]+/[a-zA-Z0-9._*-]+$`)
	errPattern    = errors.New("expected a nonempty owner/name pattern with optional * glob or ! exclusion")
)

// Filter is a parsed repository scope. The zero value allows nothing.
type Filter struct {
	patterns []pattern
}

type pattern struct {
	glob    *regexp.Regexp
	exclude bool
}

// Parse compiles a comma-separated list of owner/name patterns. A * matches any
// run of characters inside the owner or the name, and a leading ! excludes.
// An empty list or an invalid pattern is an error that quotes the entry.
func Parse(list string) (Filter, error) {
	var filter Filter

	for entry := range strings.SplitSeq(list, ",") {
		entry = strings.TrimSpace(entry)
		text, exclude := strings.CutPrefix(entry, "!")

		if !patternSyntax.MatchString(text) {
			return Filter{}, fmt.Errorf("repository pattern %q: %w", entry, errPattern)
		}

		glob := strings.ReplaceAll(regexp.QuoteMeta(text), `\*`, `[^/]*`)
		filter.patterns = append(filter.patterns, pattern{
			glob:    regexp.MustCompile(`(?i)^` + glob + `$`),
			exclude: exclude,
		})
	}

	return filter, nil
}

// Allows reports whether an include pattern matches repository and no
// exclusion does, whatever their order in the list.
func (f Filter) Allows(repository string) bool {
	included := false

	for _, pattern := range f.patterns {
		if pattern.glob.MatchString(repository) {
			if pattern.exclude {
				return false
			}

			included = true
		}
	}

	return included
}
