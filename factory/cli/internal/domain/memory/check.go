// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package memory

import (
	"context"
	"errors"
	"fmt"
	"maps"
	"regexp"
	"slices"
	"strings"
)

// Rule names one rule of the store check.
type Rule string

// The rules of the store check.
const (
	// RuleSource requires each memory to carry a Source line whose repository paths exist.
	RuleSource Rule = "source"
	// RuleBudget requires each generated index to fit its harness's load limit.
	RuleBudget Rule = "budget"

	ruleAll = "all"
)

// ErrRule reports a --fail value that names no rule.
var ErrRule = errors.New("fail must be all, source or budget")

// Load limits of the native files the harnesses read at session start; zero means no limit.
const (
	claudeLines = 200
	claudeBytes = 25_000
	codexBytes  = 32_768
)

var sourceLine = regexp.MustCompile(`(?m)^Source:[ \t]*(.*)$`)

// Source is a store the check can read: the memory files, their bodies and the repository paths
// they cite.
type Source interface {
	Store
	Body(ctx context.Context, path string) (string, error)
	Exists(ctx context.Context, repoPath string) (bool, error)
}

// Size is the size of one generated native file for one target.
type Size struct {
	File   string
	Target Target
	Lines  int
	Bytes  int
}

// Finding is one memory or generated file that breaks a rule. Fail is true when the rule was
// named to the check as a failure; otherwise the finding is a warning.
type Finding struct {
	Rule    Rule
	Subject string
	Message string
	Fail    bool
}

// Result is the sizes of every generated file and the findings of every rule.
type Result struct {
	Sizes    []Size
	Findings []Finding
}

// Failed reports whether any finding is a failure.
func (r Result) Failed() bool {
	return slices.ContainsFunc(r.Findings, func(f Finding) bool { return f.Fail })
}

// ParseFail returns the rules named by --fail values; all names every rule.
func ParseFail(values []string) (map[Rule]bool, error) {
	failing := make(map[Rule]bool)

	for _, value := range values {
		switch Rule(value) {
		case RuleSource, RuleBudget:
			failing[Rule(value)] = true
		default:
			if value != ruleAll {
				return nil, fmt.Errorf("%q: %w", value, ErrRule)
			}

			failing[RuleSource] = true
			failing[RuleBudget] = true
		}
	}

	return failing, nil
}

// Check renders the index of every harness, role and project the store holds, and reports each
// size, each memory that breaks the file contract and each file over its load limit. A finding
// fails only when its rule is in failing.
func Check(ctx context.Context, src Source, failing map[Rule]bool) (Result, error) {
	entries, err := src.Entries(ctx)
	if err != nil {
		return Result{}, fmt.Errorf("read store: %w", err)
	}

	var result Result

	for _, entry := range entries {
		message, sourceErr := checkSource(ctx, src, entry.Path)
		if sourceErr != nil {
			return Result{}, sourceErr
		}

		if message != "" {
			result.Findings = append(result.Findings,
				Finding{Rule: RuleSource, Subject: entry.Path, Message: message, Fail: false})
		}
	}

	err = renderSizes(ctx, src, entries, &result)
	if err != nil {
		return Result{}, err
	}

	for i := range result.Findings {
		result.Findings[i].Fail = failing[result.Findings[i].Rule]
	}

	return result, nil
}

// renderSizes renders every target and adds its file sizes, and a finding for each file over its limit.
func renderSizes(ctx context.Context, src Source, entries []Entry, result *Result) error {
	for _, target := range targets(entries) {
		files, err := Index(ctx, src, target)
		if err != nil {
			return fmt.Errorf("render %+v: %w", target, err)
		}

		for _, name := range slices.Sorted(maps.Keys(files)) {
			size := Size{
				File: name, Target: target, Lines: strings.Count(files[name], "\n"), Bytes: len(files[name]),
			}
			result.Sizes = append(result.Sizes, size)

			if over := size.over(); over != "" {
				result.Findings = append(result.Findings,
					Finding{Rule: RuleBudget, Subject: size.subject(), Message: over, Fail: false})
			}
		}
	}

	return nil
}

// checkSource returns what is wrong with a memory's Source line: it is missing, or it cites a
// repository path that does not exist. It returns "" when the memory passes.
func checkSource(ctx context.Context, src Source, path string) (string, error) {
	body, err := src.Body(ctx, path)
	if err != nil {
		return "", fmt.Errorf("read %s: %w", path, err)
	}

	match := sourceLine.FindStringSubmatch(body)
	if match == nil || strings.TrimSpace(match[1]) == "" {
		return "no Source line", nil
	}

	separator := func(r rune) bool { return r == ',' || r == ' ' || r == ';' }

	for _, token := range strings.FieldsFunc(match[1], separator) {
		if !strings.Contains(token, "/") || strings.Contains(token, "://") {
			continue
		}

		found, existsErr := src.Exists(ctx, token)
		if existsErr != nil {
			return "", fmt.Errorf("check %s: %w", token, existsErr)
		}

		if !found {
			return "Source path does not exist: " + token, nil
		}
	}

	return "", nil
}

// targets lists a Claude target for each role and project, and a Codex target for each role and
// project and for each role's account. The empty role is the target of a run with no role.
func targets(entries []Entry) []Target {
	roles := append([]string{""}, layerNames(entries, "role")...)
	projects := layerNames(entries, "project")

	out := make([]Target, 0, (2*len(projects)+1)*len(roles))

	for _, role := range roles {
		for _, project := range projects {
			out = append(out,
				Target{Harness: Claude, Role: role, Project: project, Account: false, Public: false},
				Target{Harness: Codex, Role: role, Project: project, Account: false, Public: false})
		}

		out = append(out, Target{Harness: Codex, Role: role, Project: "", Account: true, Public: false})
	}

	return out
}

// layerNames returns the sorted names under a store layer, such as the projects of project/.
func layerNames(entries []Entry, layer string) []string {
	var names []string

	for _, entry := range entries {
		head, rest, _ := strings.Cut(entry.Path, "/")
		name, _, _ := strings.Cut(rest, "/")

		if head == layer && !slices.Contains(names, name) {
			names = append(names, name)
		}
	}

	slices.Sort(names)

	return names
}

func (s Size) subject() string {
	return fmt.Sprintf("%s role=%q project=%q account=%t %s",
		s.Target.Harness, s.Target.Role, s.Target.Project, s.Target.Account, s.File)
}

// over describes how a file exceeds its harness's load limit, or returns "" when it fits.
func (s Size) over() string {
	var lines, bytes int

	switch s.File {
	case "MEMORY.md":
		lines, bytes = claudeLines, claudeBytes
	case "memories.md":
		bytes = codexBytes
	}

	switch {
	case lines > 0 && s.Lines > lines:
		return fmt.Sprintf("%d lines, limit %d", s.Lines, lines)
	case bytes > 0 && s.Bytes > bytes:
		return fmt.Sprintf("%d bytes, limit %d", s.Bytes, bytes)
	}

	return ""
}
