// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package memory_test

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/memory"
)

const goodBody = "Source: factory/cli/README.md, https://example.com/x\n\nA fact.\n"

// checkFixture adds file bodies and the repository's paths to the fixture store.
type checkFixture struct {
	*fixture

	bodies map[string]string
	repo   []string
}

func (f *checkFixture) Body(_ context.Context, path string) (string, error) {
	return f.bodies[path], nil
}

func (f *checkFixture) Exists(_ context.Context, path string) (bool, error) {
	return slices.Contains(f.repo, path), nil
}

func newCheckFixture() *checkFixture {
	store := &checkFixture{
		fixture: &fixture{entries: nil, pending: nil},
		bodies:  map[string]string{},
		repo:    []string{"factory/cli/README.md"},
	}

	store.add("shared/rules.md", goodBody)

	return store
}

func (f *checkFixture) add(path, body string) {
	f.entries = append(f.entries, memory.Entry{Path: path, Public: true})
	f.bodies[path] = body
}

func check(t *testing.T, store *checkFixture, fail ...string) memory.Result {
	t.Helper()

	failing, err := memory.ParseFail(fail)
	if err != nil {
		t.Fatalf("ParseFail(%q) error = %v", fail, err)
	}

	result, err := memory.Check(t.Context(), store, failing)
	if err != nil {
		t.Fatalf("Check error = %v", err)
	}

	return result
}

func findings(result memory.Result, rule memory.Rule) []memory.Finding {
	return slices.DeleteFunc(slices.Clone(result.Findings), func(f memory.Finding) bool { return f.Rule != rule })
}

func TestSourceRulePassesForAnExistingRepositoryPath(t *testing.T) {
	t.Parallel()

	result := check(t, newCheckFixture(), "all")
	if got := findings(result, memory.RuleSource); len(got) != 0 || result.Failed() {
		t.Errorf("findings = %v, failed = %v, want none", got, result.Failed())
	}
}

func TestSourceRuleFailsWithoutASourceLine(t *testing.T) {
	t.Parallel()

	store := newCheckFixture()
	store.add("shared/bare.md", "A fact with no source.\n")
	store.add("shared/empty.md", "Source:   \n\nA fact.\n")

	result := check(t, store, "source")
	if got := findings(result, memory.RuleSource); len(got) != 2 || !result.Failed() {
		t.Errorf("findings = %v, failed = %v, want 2 and failed", got, result.Failed())
	}
}

func TestSourceRuleFailsForAMissingRepositoryPath(t *testing.T) {
	t.Parallel()

	store := newCheckFixture()
	store.add("shared/stale.md", "Source: factory/cli/gone.md\n")

	result := check(t, store, "source")
	got := findings(result, memory.RuleSource)

	if len(got) != 1 || got[0].Subject != "shared/stale.md" || !result.Failed() {
		t.Errorf("findings = %v, failed = %v, want one for shared/stale.md and failed", got, result.Failed())
	}
}

func TestRulesAreWarningsUnlessNamed(t *testing.T) {
	t.Parallel()

	store := newCheckFixture()
	store.add("shared/bare.md", "No source.\n")

	for _, row := range []struct {
		fail []string
		want bool
	}{
		{fail: nil, want: false},
		{fail: []string{"budget"}, want: false},
		{fail: []string{"source"}, want: true},
		{fail: []string{"all"}, want: true},
	} {
		result := check(t, store, row.fail...)
		if len(result.Findings) == 0 || result.Failed() != row.want {
			t.Errorf("fail %q: findings = %v, failed = %v, want failed %v",
				row.fail, result.Findings, result.Failed(), row.want)
		}
	}
}

func TestParseFailRejectsAnUnknownRule(t *testing.T) {
	t.Parallel()

	_, err := memory.ParseFail([]string{"nonsense"})
	if !errors.Is(err, memory.ErrRule) {
		t.Errorf("error = %v, want ErrRule", err)
	}
}

func TestBudgetRulePassesUnderTheLimit(t *testing.T) {
	t.Parallel()

	result := check(t, newCheckFixture(), "all")
	if got := findings(result, memory.RuleBudget); len(got) != 0 {
		t.Errorf("findings = %v, want none", got)
	}
}

func TestBudgetRuleFailsOverTheLimit(t *testing.T) {
	t.Parallel()

	store := newCheckFixture()
	store.add("project/alpha/one.md", goodBody)

	for i := range 250 {
		store.add(fmt.Sprintf("shared/many-%03d.md", i), goodBody)
	}

	result := check(t, store, "budget")

	got := findings(result, memory.RuleBudget)
	if len(got) != 1 || !result.Failed() {
		t.Fatalf("findings = %v, failed = %v, want one claude MEMORY.md and failed", got, result.Failed())
	}
}

func TestCheckReportsEveryHarnessRoleAndProject(t *testing.T) {
	t.Parallel()

	store := newCheckFixture()
	store.add("role/coordinator/triage.md", goodBody)
	store.add("project/alpha/notes.md", goodBody)
	store.add("project/beta/notes.md", goodBody)

	result := check(t, store)

	// Claude: 2 roles x 2 projects. Codex: 2 roles x (2 projects + the account).
	if len(result.Sizes) != 10 {
		t.Fatalf("sizes = %d, want 10: %v", len(result.Sizes), result.Sizes)
	}

	for _, size := range result.Sizes {
		if size.Bytes == 0 || size.Lines == 0 {
			t.Errorf("size %+v is empty", size)
		}
	}
}
