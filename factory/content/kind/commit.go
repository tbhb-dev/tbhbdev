// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package kind

import (
	"fmt"
	"regexp"
	"strings"
	"unicode/utf8"
)

const (
	commitLintPath = "COMMIT_EDITMSG"
	subjectLimit   = 72
)

var (
	conventionalSubject = regexp.MustCompile(
		`^(?:build|chore|ci|docs|feat|fix|perf|refactor|revert|style|test)` +
			`(?:\([^()\s][^()]*\))?!?: (\S.*)$`,
	)
	rewriteSubject    = regexp.MustCompile(`^(?:fixup!|squash!|amend!)`)
	workInProgress    = regexp.MustCompile(`(?i)(?:^|[^a-z0-9])wip(?:[^a-z0-9]|$)`)
	revertSubject     = regexp.MustCompile(`^(?:Revert|Reapply) ".+"$`)
	dependencySubject = regexp.MustCompile(`^(?:chore|fix)\(deps(?:-dev)?\): (?:update|pin) `)
	mergeNumber       = regexp.MustCompile(` \(#[1-9][0-9]*\)$`)
	notWord           = regexp.MustCompile(`[^a-z0-9 ]`)
	genericSubjects   = map[string]bool{
		"address feedback": true, "address review": true, "address review comments": true,
		"change": true, "changes": true, "fix": true, "fixes": true, "misc": true,
		"review feedback": true, "tweak": true, "tweaks": true, "update": true,
		"updates": true, "wip": true,
	}
)

// Commit describes a commit message: a conventional subject line, then an
// optional body of plain text.
func Commit() Kind {
	return messageKind("commit", func(subject, _ string) []string {
		return subjectProblems(subject)
	})
}

// MergeCommit describes the message of a squash merge: a commit subject that
// ends with the pull request number, then a body that is not empty.
func MergeCommit() Kind {
	return messageKind("merge-commit", func(subject, body string) []string {
		problems := subjectProblems(subject)
		if !mergeNumber.MatchString(subject) {
			problems = append(problems, "subject must end with the pull request number, as in (#123)")
		}

		if strings.TrimSpace(body) == "" {
			problems = append(problems, "a merge commit needs a body")
		}

		return problems
	})
}

func messageKind(name string, problems func(subject, body string) []string) Kind {
	return Kind{
		Name:   name,
		Schema: nil,
		Lint:   LintProfile{ValePath: ".vale.ini", ValeSection: commitLintPath, CSpell: false, Rumdl: false},
		Validate: func(subject Subject) []Finding {
			head, body, _ := strings.Cut(string(subject.Document.Render()), "\n")

			var findings []Finding
			for _, problem := range problems(strings.TrimRight(head, "\r"), body) {
				findings = append(findings, Finding{Section: "", Message: problem, Severity: Error})
			}

			return findings
		},
	}
}

func normalizeSubject(text string) string {
	return strings.Join(strings.Fields(notWord.ReplaceAllString(strings.ToLower(text), " ")), " ")
}

func subjectProblems(subject string) []string {
	if revertSubject.MatchString(subject) {
		return nil
	}

	var problems []string

	if rewriteSubject.MatchString(subject) {
		problems = append(problems, "fixup!, squash! and amend! subjects must be reworded")
	}

	if strings.HasPrefix(subject, "rescue:") {
		problems = append(problems, "Reword or replace rescue commits before merging.")
	}

	if workInProgress.MatchString(subject) {
		problems = append(problems, "WIP subjects are not allowed")
	}

	if length := utf8.RuneCountInString(subject); length > subjectLimit && !dependencySubject.MatchString(subject) {
		problems = append(problems, fmt.Sprintf("subject is %d characters; the limit is %d", length, subjectLimit))
	}

	match := conventionalSubject.FindStringSubmatch(subject)
	if match == nil {
		problems = append(problems, "subject must have the form type(scope): summary")
	}

	if genericSubjects[normalizeSubject(subject)] || (match != nil && genericSubjects[normalizeSubject(match[1])]) {
		problems = append(problems, "subject is too generic; say what changed")
	}

	return problems
}
