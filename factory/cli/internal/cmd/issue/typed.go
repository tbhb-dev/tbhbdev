// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package issue

import (
	"errors"
	"fmt"
	"slices"
	"strings"
)

// Issue types that create writes from flags instead of a draft on standard input.
const (
	typeDecision = "Decision"
	typeRequest  = "Request"
)

// A Decision that leaves out --verification gets this check, so older invocations keep working.
const defaultVerification = "The chosen option is recorded on the issue and applied."

// A Decision that leaves out --outcome gets this lead-in ahead of its title.
const defaultOutcomeLead = "Make this decision: "

// A Decision lists between minOptions and maxOptions options.
const (
	minOptions = 2
	maxOptions = 5
)

// ErrType reports a --type value that is neither Decision nor Request.
var ErrType = errors.New("--type must be Decision or Request")

// ErrTyped reports a typed issue whose flags fail the rules of its type. Its message lists each failure.
var ErrTyped = errors.New("the issue fails its type's rules")

// typed holds the flags that describe a Decision or a Request.
type typed struct {
	kind, title, question, outcome, verification, recommend, reason, undo string
	options, checked                                                      []string
}

// draft renders the issue as a draft: a title heading and one section per field. It refuses a typed issue
// that breaks the rules of its type and lists every failure.
func (t typed) draft() ([]byte, error) {
	var (
		out      strings.Builder
		failures []string
	)

	switch t.kind {
	case typeDecision:
		t = t.withDecisionDefaults()
		failures = t.decisionFailures()

		fmt.Fprintf(&out, "# %s\n\n## Outcome\n\n%s\n\n", t.title, t.outcome)
		fmt.Fprintf(&out, "## Options\n\n%s\n\n", bullets(t.options))
		fmt.Fprintf(&out, "## Recommendation\n\n%s\n\n## Reason\n\n%s\n\n", t.recommend, t.reason)
		fmt.Fprintf(&out, "## Undo\n\n%s\n\n## Decisions checked\n\n%s\n\n", t.undo, bullets(t.checked))
		fmt.Fprintf(&out, "## Verification\n\n- V1: %s\n", t.verification)
	case typeRequest:
		failures = t.requestFailures()

		fmt.Fprintf(&out, "# %s\n\n## Question\n\n%s\n", t.title, t.question)
	default:
		return nil, fmt.Errorf("%w: %q", ErrType, t.kind)
	}

	if len(failures) > 0 {
		return nil, fmt.Errorf("%w: %s", ErrTyped, strings.Join(failures, "; "))
	}

	return []byte(out.String()), nil
}

// withDecisionDefaults fills a blank --outcome with the title behind a lead-in, which keeps it past the schema's
// four-word minimum for any title, and a blank --verification with a standard
// check, so a Decision filed with only the original flags still passes the schema.
func (t typed) withDecisionDefaults() typed {
	if strings.TrimSpace(t.outcome) == "" {
		t.outcome = defaultOutcomeLead + t.title
	}

	if strings.TrimSpace(t.verification) == "" {
		t.verification = defaultVerification
	}

	return t
}

func (t typed) decisionFailures() []string {
	failures := missing(map[string]string{
		"--title":  t.title,
		"--reason": t.reason,
		"--undo":   t.undo,
	})

	if len(t.options) < minOptions || len(t.options) > maxOptions {
		failures = append(failures, fmt.Sprintf("a Decision takes two to five options, got %d", len(t.options)))
	}

	if !slices.Contains(t.options, t.recommend) {
		failures = append(failures, "--recommend must repeat one of the --option values")
	}

	return failures
}

func (t typed) requestFailures() []string {
	failures := missing(map[string]string{"--title": t.title, "--question": t.question})

	if len(t.options)+len(t.checked) > 0 || t.outcome != "" || t.verification != "" ||
		t.recommend != "" || t.reason != "" || t.undo != "" {
		failures = append(failures, "a Request takes only --title and --question")
	}

	return failures
}

// missing names each flag whose value is blank, in flag order.
func missing(flags map[string]string) []string {
	var names []string

	for name, value := range flags {
		if strings.TrimSpace(value) == "" {
			names = append(names, name+" is required")
		}
	}

	slices.Sort(names)

	return names
}

// bullets renders a list section, or "None." when the list is empty.
func bullets(items []string) string {
	if len(items) == 0 {
		return "None."
	}

	return "- " + strings.Join(items, "\n- ")
}
