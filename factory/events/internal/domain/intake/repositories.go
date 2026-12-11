// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package intake

import (
	"errors"
	"fmt"
	"regexp"
	"strings"
)

var (
	repositoryPatternSyntax = regexp.MustCompile(`^[a-zA-Z0-9*-]+/[a-zA-Z0-9._*-]+$`)
	errRepositoryPattern    = errors.New("expected a nonempty owner/name pattern with optional * glob or ! exclusion")
)

// Repositories authorizes repository events according to the configured patterns.
type Repositories struct {
	patterns []repositoryPattern
}

type repositoryPattern struct {
	glob    *regexp.Regexp
	exclude bool
}

// ParseRepositories compiles a comma-separated list of repository patterns.
func ParseRepositories(list string) (Repositories, error) {
	var repositories Repositories

	for entry := range strings.SplitSeq(list, ",") {
		entry = strings.TrimSpace(entry)
		pattern, exclude := strings.CutPrefix(entry, "!")

		if !repositoryPatternSyntax.MatchString(pattern) {
			return Repositories{}, fmt.Errorf("repository pattern %q: %w", entry, errRepositoryPattern)
		}

		glob := strings.ReplaceAll(regexp.QuoteMeta(pattern), `\*`, `[^/]*`)
		repositories.patterns = append(repositories.patterns, repositoryPattern{
			glob:    regexp.MustCompile(`(?i)^` + glob + `$`),
			exclude: exclude,
		})
	}

	return repositories, nil
}

func (r Repositories) allows(repository string) bool {
	included := false

	for _, pattern := range r.patterns {
		if pattern.glob.MatchString(repository) {
			if pattern.exclude {
				return false
			}

			included = true
		}
	}

	return included
}
