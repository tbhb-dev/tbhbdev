// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package merge_test

import (
	"context"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/attribute"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/merge"
)

const title = "feat(cli): add the cache"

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

func (w *world) Lint(_ context.Context, _ kind.LintProfile, text []byte) ([]write.Finding, error) {
	w.linted = append(w.linted, string(text))

	return nil, nil
}

func (w *world) Scan(_ context.Context, text []byte, _ ref.Visibility) ([]write.Finding, error) {
	w.scanned = append(w.scanned, string(text))

	return nil, nil
}

func message(t *testing.T, fake *world, title, body string) (write.Sealed, error) {
	t.Helper()

	registry, err := kind.NewRegistry()
	if err != nil {
		t.Fatalf("NewRegistry() error = %v", err)
	}

	writer := write.Writer{
		Kinds: &registry, Transport: fake, Schema: nil, Linter: fake, Scanner: fake,
		Attribute: attribute.Ports{Identity: nil, Trailers: nil},
	}
	pull := merge.Pull{Repo: ref.Repo{Owner: "o", Name: "r"}, Title: title, Body: body, Number: 7}

	sealed, err := merge.Message(t.Context(), writer, pull)
	if err != nil {
		return write.Sealed{}, fmt.Errorf("message: %w", err)
	}

	return sealed, nil
}

func golden(t *testing.T, input string) {
	t.Helper()

	body, err := os.ReadFile(filepath.Clean(input))
	if err != nil {
		t.Fatal(err)
	}

	want, err := os.ReadFile(filepath.Clean(strings.TrimSuffix(input, ".body.txt") + ".golden.txt"))
	if err != nil {
		t.Fatal(err)
	}

	fake := new(world)

	sealed, err := message(t, fake, title, string(body))
	if err != nil {
		t.Fatalf("Message() error = %v", err)
	}

	if got := string(sealed.Body()); got != string(want) {
		t.Errorf("Message() = %q, want %q", got, want)
	}

	if len(fake.linted) != 1 || strings.Contains(fake.linted[0], "Generated-by") {
		t.Errorf("lint read %q, want one text without the trailer block", fake.linted)
	}

	if len(fake.scanned) != 1 || fake.scanned[0] != string(sealed.Body()) {
		t.Errorf("scan read %q, want the sealed message", fake.scanned)
	}
}

func TestMessageGolden(t *testing.T) {
	t.Parallel()

	inputs, err := filepath.Glob("testdata/*.body.txt")
	if err != nil || len(inputs) == 0 {
		t.Fatalf("no golden inputs: %v", err)
	}

	for _, input := range inputs {
		t.Run(strings.TrimSuffix(filepath.Base(input), ".body.txt"), func(t *testing.T) {
			t.Parallel()
			golden(t, input)
		})
	}
}

func TestMessageRefuses(t *testing.T) {
	t.Parallel()

	for name, test := range map[string]struct{ title, body, stage string }{
		"a title that is not conventional": {"Add the cache", "Body.\n", write.StageRules},
		"an empty body":                    {title, "\n", write.StageRules},
		"a trailer inside the text":        {title, "Body.\nGenerated-by: claude; run=ab\nMore.\n", write.StageAttribute},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			fake := new(world)

			_, err := message(t, fake, test.title, test.body)

			var refused *write.Error
			if !errors.As(err, &refused) || refused.Stage != test.stage {
				t.Fatalf("Message() error = %v, want a refusal at %s", err, test.stage)
			}

			if len(fake.scanned) != 0 {
				t.Errorf("a refused message reached the scan: %v", fake.scanned)
			}
		})
	}
}
