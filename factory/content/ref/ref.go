// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package ref identifies content targets and repositories.
package ref

import (
	"errors"
	"regexp"
	"strconv"
	"strings"
	"unicode"
	"unicode/utf8"
)

// Repo is a GitHub repository name and its owner.
type Repo struct {
	Owner string
	Name  string
}

func (r Repo) String() string { return r.Owner + "/" + r.Name }

// KindName names a content kind.
type KindName string

// The names of the content kinds.
const (
	Issue                      = "issue" // Also used as a Parent.
	RebaseRequest     KindName = "rebase-request"
	IssueComment      KindName = "issue-comment"
	IssueCheckComment KindName = "issue-check-comment"
	CloseComment      KindName = "close-comment"
	ReviewEvent       KindName = "review-event"
	ReviewVerdict     KindName = "review-verdict"
	ReviewReply       KindName = "review-reply"
	ReviewDismissal   KindName = "review-dismissal"
	Commit            KindName = "commit"
	MergeCommit       KindName = "merge-commit"
	DecisionRecord    KindName = "decision-record"
)

// Visibility describes access to a repository.
type Visibility string

// Repository visibility values.
const (
	Unknown Visibility = ""
	Public  Visibility = "public"
	Private Visibility = "private"
)

// Parent is the target type of a close comment: PR or Issue.
type Parent string

// Ref identifies the object being written. A zero number or ID represents
// creation for kinds keyed by that field.
type Ref struct {
	Repo   Repo
	Kind   KindName
	Parent Parent
	Commit string
	Path   string
	Number int
	ID     int64
}

const repoPattern = `([a-z0-9-]+)/([a-z0-9_.-]+)`

var (
	shorthand = regexp.MustCompile(`(?i)^` + repoPattern + `#([0-9]+)$`)
	githubURL = regexp.MustCompile(`(?i)^https?://github\.com/` + repoPattern + `/(issues|pull)/([0-9]+)/?$`)
	mention   = regexp.MustCompile(
		`(?i)(?:https?://github\.com/)?` + repoPattern + `(?:#[0-9]+|/(?:issues|pull|actions))`,
	)

	errInvalidRef = errors.New("ref: expected a repository and issue number or a GitHub issue or pull request URL")
)

// PR identifies a pull request as a KindName or a Parent.
const PR = "pr"

// ParseRef parses a GitHub issue shorthand or an issue or pull request URL.
func ParseRef(text string) (Ref, error) {
	kind := KindName(PR)
	match := githubURL.FindStringSubmatch(text)

	switch {
	case match == nil:
		kind, match = Issue, shorthand.FindStringSubmatch(text)
	case strings.EqualFold(match[3], "issues"):
		kind = Issue
	}

	if match == nil {
		return Ref{}, errInvalidRef
	}

	number, err := strconv.Atoi(match[len(match)-1])
	if err != nil || number == 0 {
		return Ref{}, errInvalidRef
	}

	return Ref{
		Repo:   Repo{Owner: match[1], Name: match[2]},
		Kind:   kind,
		Parent: "",
		Commit: "",
		Path:   "",
		Number: number,
		ID:     0,
	}, nil
}

// Mentions returns the repositories mentioned in text in order of first use.
// Repeated names are compared case-insensitively and retain their first spelling.
func Mentions(text []byte) []Repo {
	var repos []Repo

	seen := make(map[string]struct{})

	for offset := 0; offset < len(text); {
		tail := text[offset:]
		match := mention.FindSubmatchIndex(tail)
		if match == nil {
			break
		}

		start, end := offset+match[0], offset+match[1]
		separator := tail[match[5]]
		numberStart := offset + match[5] + 1
		offset = end

		before, _ := utf8.DecodeLastRune(text[:start])
		after, _ := utf8.DecodeRune(text[end:])

		if word(before) || strings.ContainsRune("./-", before) || word(after) {
			// A rejected number can be the beginning of another repository name.
			if separator == '#' {
				offset = numberStart
			}

			continue
		}

		// Only the slash forms must end at a path segment boundary.
		if separator == '/' && (after == '.' || after == '-') {
			continue
		}

		repo := Repo{Owner: string(tail[match[2]:match[3]]), Name: string(tail[match[4]:match[5]])}
		key := strings.ToLower(repo.String())

		if _, ok := seen[key]; ok {
			continue
		}

		seen[key] = struct{}{}
		repos = append(repos, repo)
	}

	return repos
}

func word(r rune) bool {
	return unicode.IsLetter(r) || unicode.IsNumber(r) || r == '_'
}
