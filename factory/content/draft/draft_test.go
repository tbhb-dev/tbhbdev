// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package draft_test

import (
	"errors"
	"fmt"
	"strings"
	"testing"
	"testing/fstest"
	"time"

	"go.tbhb.dev/tbhbdev/factory/content/draft"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

func TestRead(t *testing.T) {
	t.Parallel()

	fsys := fstest.MapFS{"pr.md": {Data: []byte("# Title\n\nbody\n"), Mode: 0, ModTime: time.Time{}, Sys: nil}}

	tests := []struct {
		name    string
		path    string
		want    string
		wantErr bool
	}{
		{name: "existing draft", path: "pr.md", want: "# Title\n\nbody\n", wantErr: false},
		{name: "missing draft", path: "none.md", want: "", wantErr: true},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			got, err := draft.Read(fsys, test.path)
			if (err != nil) != test.wantErr {
				t.Fatalf("Read(%q) error = %v, want error %t", test.path, err, test.wantErr)
			}

			if err == nil && string(got.Render()) != test.want {
				t.Errorf("Read(%q) = %q, want %q", test.path, got.Render(), test.want)
			}
		})
	}
}

var errCause = errors.New("cause")

func many(n int) []write.Finding {
	findings := make([]write.Finding, n)
	for i := range findings {
		findings[i] = write.Finding{Rule: fmt.Sprintf("Vale.Rule%d", i), Line: i + 1}
	}

	return findings
}

func TestFormat(t *testing.T) {
	t.Parallel()

	tests := []struct {
		name    string
		refused *write.Error
		want    string
	}{
		{name: "no findings", refused: nil, want: "pr.md: ok\n"},
		{
			name: "findings",
			refused: &write.Error{
				Stage: write.StageLint, Code: write.CodeProse, Cause: nil,
				Findings: []write.Finding{{Rule: "Vale.Passive", Line: 3}, {Rule: "cspell.Unknown", Line: 7}},
			},
			want: "pr.md:3:1: lint Vale.Passive: content.prose\n" +
				"pr.md:7:1: lint cspell.Unknown: content.prose\n" +
				"2 findings\n",
		},
		{
			name: "one finding",
			refused: &write.Error{
				Stage: write.StageScan, Code: write.CodeSecret, Cause: nil,
				Findings: []write.Finding{{Rule: "gitleaks.Token", Line: 1}},
			},
			want: "pr.md:1:1: scan gitleaks.Token: content.secret\n1 finding\n",
		},
		{
			name: "refusal without findings",
			refused: &write.Error{
				Stage: write.StagePrepare, Code: write.CodeStale, Findings: nil, Cause: write.ErrMoved,
			},
			want: "pr.md:1:1: prepare " + write.CodeStale + ": " + write.ErrMoved.Error() + "\n",
		},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			if got := draft.Format("pr.md", test.refused); got != test.want {
				t.Errorf("Format() = %q, want %q", got, test.want)
			}
		})
	}
}

func TestFormatCapsFindings(t *testing.T) {
	t.Parallel()

	refused := &write.Error{Stage: write.StageLint, Code: write.CodeProse, Cause: errCause, Findings: many(25)}
	got := draft.Format("pr.md", refused)

	if lines := strings.Count(got, "pr.md:"); lines != draft.MaxPerStage {
		t.Errorf("Format() printed %d finding lines, want %d", lines, draft.MaxPerStage)
	}

	if !strings.HasSuffix(got, "25 findings, 5 not shown\n") {
		t.Errorf("Format() = %q, want the count of 25 and 5 not shown at the end", got)
	}
}
