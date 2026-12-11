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

// limit is what a harness loads of one native file; a zero value means no limit.
type limit struct {
	lines int
	bytes int
}

// limits holds the load limit of each native file the harnesses read at session start.
var limits = map[string]limit{
	"MEMORY.md":   {lines: 200, bytes: 25_000},
	"memories.md": {lines: 0, bytes: 32_768},
}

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
	Target Target
	File   string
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
	failing := map[Rule]bool{}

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
		finding, bad, err := checkSource(ctx, src, entry.Path)
		if err != nil {
			return Result{}, err
		}

		if bad {
			result.Findings = append(result.Findings, finding)
		}
	}

	for _, target := range targets(entries) {
		files, err := Index(ctx, src, target)
		if err != nil {
			return Result{}, fmt.Errorf("render %+v: %w", target, err)
		}

		for _, name := range slices.Sorted(maps.Keys(files)) {
			size := Size{Target: target, File: name, Lines: strings.Count(files[name], "\n"), Bytes: len(files[name])}
			result.Sizes = append(result.Sizes, size)

			if over, ok := size.over(); ok {
				result.Findings = append(result.Findings, Finding{
					Rule: RuleBudget, Subject: size.subject(), Message: over, Fail: false,
				})
			}
		}
	}

	for i := range result.Findings {
		result.Findings[i].Fail = failing[result.Findings[i].Rule]
	}

	return result, nil
}

// checkSource returns the finding for a memory whose Source line is missing or cites a missing path.
func checkSource(ctx context.Context, src Source, path string) (Finding, bool, error) {
	body, err := src.Body(ctx, path)
	if err != nil {
		return Finding{}, false, fmt.Errorf("read %s: %w", path, err)
	}

	match := sourceLine.FindStringSubmatch(body)
	if match == nil || strings.TrimSpace(match[1]) == "" {
		return Finding{Rule: RuleSource, Subject: path, Message: "no Source line", Fail: false}, true, nil
	}

	for _, token := range strings.FieldsFunc(match[1], func(r rune) bool { return r == ',' || r == ' ' || r == ';' }) {
		if !strings.Contains(token, "/") || strings.Contains(token, "://") {
			continue
		}

		found, err := src.Exists(ctx, token)
		if err != nil {
			return Finding{}, false, fmt.Errorf("check %s: %w", token, err)
		}

		if !found {
			message := "Source path does not exist: " + token

			return Finding{Rule: RuleSource, Subject: path, Message: message, Fail: false}, true, nil
		}
	}

	return Finding{}, false, nil
}

// targets lists a Claude target for each role and project, and a Codex target for each role and
// project and for each role's account. The empty role is the target of a run with no role.
func targets(entries []Entry) []Target {
	roles := append([]string{""}, layerNames(entries, "role")...)
	projects := layerNames(entries, "project")

	var out []Target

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

// over reports how a file exceeds its harness's load limit.
func (s Size) over() (string, bool) {
	max, ok := limits[s.File]

	switch {
	case !ok:
		return "", false
	case max.lines > 0 && s.Lines > max.lines:
		return fmt.Sprintf("%d lines, limit %d", s.Lines, max.lines), true
	case max.bytes > 0 && s.Bytes > max.bytes:
		return fmt.Sprintf("%d bytes, limit %d", s.Bytes, max.bytes), true
	}

	return "", false
}
