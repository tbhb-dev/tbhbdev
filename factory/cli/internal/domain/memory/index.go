// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package memory

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"strings"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/pendingnote"
)

// Harness names a harness whose native memory files the commands print.
type Harness string

// The harnesses with a native memory adapter.
const (
	Claude Harness = "claude"
	Codex  Harness = "codex"
)

// pendingCap is the most pending lines MEMORY.md carries; a longer list moves to PENDING.md.
const pendingCap = 39

var (
	// ErrHarness reports a harness without a native memory adapter.
	ErrHarness = errors.New("harness must be claude or codex")
	// ErrTarget reports a target that does not name what its harness needs.
	ErrTarget = errors.New("claude needs a project, and codex needs exactly one of a project and an account")
)

// Target is what one set of native memory files is for. Public marks a target in a public repository.
type Target struct {
	Harness Harness
	Role    string
	Project string
	Account bool
	Public  bool
}

// Index returns the native memory files for the target, by file name.
func Index(ctx context.Context, store Store, target Target) (map[string]string, error) {
	err := target.validate()
	if err != nil {
		return nil, err
	}

	entries, err := store.Entries(ctx)
	if err != nil {
		return nil, fmt.Errorf("read store: %w", err)
	}

	if target.Harness == Codex {
		return codex(entries, target), nil
	}

	pending, err := store.Pending(ctx)
	if err != nil {
		return nil, fmt.Errorf("read pending: %w", err)
	}

	return claude(entries, pending, target), nil
}

func (t Target) validate() error {
	switch {
	case t.Harness == Claude && (t.Project == "" || t.Account):
		return ErrTarget
	case t.Harness == Codex && (t.Project != "") == t.Account:
		return ErrTarget
	case t.Harness != Claude && t.Harness != Codex:
		return ErrHarness
	}

	return nil
}

// layers lists the store prefixes that apply to every project of the target.
func (t Target) layers() []string {
	prefixes := []string{"shared/", "harness/" + string(t.Harness) + "/"}

	if t.Role != "" {
		prefixes = append(prefixes, "role/"+t.Role+"/")
	}

	return prefixes
}

// claude returns MEMORY.md, a list of store paths and pending lines, and PENDING.md when the
// pending lines do not fit under the cap.
func claude(entries []Entry, pending []pendingnote.Pending, target Target) map[string]string {
	prefixes := append(target.layers(), "project/"+target.Project+"/")

	var memory strings.Builder

	memory.WriteString("# Memory\n\n")

	for _, name := range paths(entries, prefixes, target.Public) {
		memory.WriteString("- " + name + "\n")
	}

	var lines []string

	for _, record := range pending {
		// A pending record carries no scan result, so a public target lists none.
		if !target.Public && hasPrefix(record.Path, prefixes) {
			lines = append(lines, fmt.Sprintf("- pending %s %s (%s)", record.Action, record.Path, record.ID()))
		}
	}

	files := map[string]string{"MEMORY.md": ""}

	shown := lines
	if len(lines) > pendingCap {
		shown = append(slices.Clone(lines[:pendingCap-1]), "- more pending: PENDING.md")
		files["PENDING.md"] = "# Pending\n\n" + strings.Join(lines, "\n") + "\n"
	}

	for _, line := range shown {
		memory.WriteString(line + "\n")
	}

	files["MEMORY.md"] = memory.String()

	return files
}

// codex returns memories.md with one section per shared layer and per project. An account's
// sections are always public only, since the account spans every project.
func codex(entries []Entry, target Target) map[string]string {
	public := target.Public || target.Account
	projects := []string{target.Project}

	if target.Account {
		projects = nil

		for _, entry := range entries {
			layer, rest, _ := strings.Cut(entry.Path, "/")
			name, _, _ := strings.Cut(rest, "/")

			if layer == "project" && !slices.Contains(projects, name) {
				projects = append(projects, name)
			}
		}

		slices.Sort(projects)
	}

	prefixes := target.layers()
	for _, project := range projects {
		prefixes = append(prefixes, "project/"+project+"/")
	}

	var out strings.Builder

	out.WriteString("# Memories\n")

	for _, prefix := range prefixes {
		names := paths(entries, []string{prefix}, public)
		if len(names) == 0 {
			continue
		}

		out.WriteString("\n## " + strings.TrimSuffix(prefix, "/") + "\n\n")

		for _, name := range names {
			out.WriteString("- " + name + "\n")
		}
	}

	return map[string]string{"memories.md": out.String()}
}

func paths(entries []Entry, prefixes []string, public bool) []string {
	var names []string

	for _, entry := range entries {
		if hasPrefix(entry.Path, prefixes) && (entry.Public || !public) {
			names = append(names, entry.Path)
		}
	}

	return names
}

func hasPrefix(name string, prefixes []string) bool {
	return slices.ContainsFunc(prefixes, func(prefix string) bool { return strings.HasPrefix(name, prefix) })
}
