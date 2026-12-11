// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package review_test

import (
	"context"
	"errors"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/attribute"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/review"
)

const head = "0123456789abcdef0123456789abcdef01234567"

// world is every port of the writer. It records the text the checks read.
type world struct {
	linted  []string
	scanned []string
}

func (w *world) Target(context.Context, ref.Ref) (write.Target, error) {
	var target write.Target

	target.Visibility = ref.Public

	return target, nil
}

func (w *world) Write(context.Context, write.Sealed, write.ApplyOptions) error { return nil }

func (w *world) Lint(_ context.Context, _ kind.LintProfile, text []byte) ([]write.Finding, error) {
	w.linted = append(w.linted, string(text))

	return nil, nil
}

func (w *world) Scan(_ context.Context, text []byte, _ ref.Visibility) ([]write.Finding, error) {
	w.scanned = append(w.scanned, string(text))

	return nil, nil
}

func (w *world) Posting(context.Context) (attribute.Trailer, bool, error) {
	return attribute.Trailer{Key: "", Value: ""}, false, nil
}

func (w *world) Live(context.Context) ([]attribute.Trailer, error) { return nil, nil }

func newWriter(t *testing.T, fake *world) write.Writer {
	t.Helper()

	registry, err := kind.NewRegistry()
	if err != nil {
		t.Fatalf("NewRegistry() error = %v", err)
	}

	return write.Writer{
		Kinds: &registry, Transport: fake, Schema: nil, Linter: fake, Scanner: fake,
		Attribute: attribute.Ports{Identity: fake, Trailers: fake}, Audit: nil,
	}
}

func target() review.Target {
	return review.Target{Repo: ref.Repo{Owner: "o", Name: "r"}, PR: 7, Review: 12}
}

func TestReply(t *testing.T) {
	t.Parallel()

	fake := new(world)

	sealed, err := review.Reply(t.Context(), newWriter(t, fake), target(), head, "Fixed the cache.")
	if err != nil {
		t.Fatalf("Reply() error = %v", err)
	}

	want := "Re review 12 (head 01234567): Fixed the cache.\n<!-- tbhb-reply v1 review=12 -->"
	if got := string(sealed.Body()); got != want {
		t.Errorf("Reply() body = %q, want %q", got, want)
	}

	if len(fake.linted) != 1 || len(fake.scanned) != 1 {
		t.Errorf("checks ran lint %d and scan %d times, want 1 and 1", len(fake.linted), len(fake.scanned))
	}
}

func TestReplyRefuses(t *testing.T) {
	t.Parallel()

	for name, test := range map[string]struct{ head, text string }{
		"a marker in the text": {head, "See <!-- tbhb-reply v1 review=3 -->"},
		"a second line":        {head, "One.\nTwo."},
		"a short head":         {"0123456", "Fixed."},
		"an empty text":        {head, ""},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			fake := new(world)

			_, err := review.Reply(t.Context(), newWriter(t, fake), target(), test.head, test.text)
			if err == nil {
				t.Fatal("Reply() error = nil, want a refusal")
			}

			if len(fake.scanned) != 0 {
				t.Errorf("a refused reply reached the scan: %v", fake.scanned)
			}
		})
	}
}

func TestDismiss(t *testing.T) {
	t.Parallel()

	fake := new(world)

	sealed, err := review.Dismiss(t.Context(), newWriter(t, fake), target(), "Superseded by a newer review.")
	if err != nil {
		t.Fatalf("Dismiss() error = %v", err)
	}

	if got := string(sealed.Body()); got != "Superseded by a newer review." {
		t.Errorf("Dismiss() body = %q", got)
	}
}

func TestDismissRefuses(t *testing.T) {
	t.Parallel()

	for name, reason := range map[string]string{
		"two lines": "One.\nTwo.",
		"too long":  strings.Repeat("a", 201),
		"a marker":  "Done <!-- tbhb-review v1 -->",
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			_, err := review.Dismiss(t.Context(), newWriter(t, new(world)), target(), reason)

			var refused *write.Error
			if !errors.As(err, &refused) || refused.Stage != write.StageRules {
				t.Errorf("Dismiss() error = %v, want a refusal at the rules stage", err)
			}
		})
	}
}
