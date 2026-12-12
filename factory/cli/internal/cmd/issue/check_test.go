// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package issue_test

import (
	"bytes"
	"errors"
	"io"
	"io/fs"
	"testing"
	"testing/fstest"
	"time"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/issue"
)

const (
	cmdCheck    = "check"
	cmdRelation = "relation"
	readyOK     = "Ready/ok.md"
)

func deps(store fs.FS, out io.Writer) issue.Deps {
	var got issue.Deps

	got.Store, got.Stdout = store, out

	return got
}

func file(front string) *fstest.MapFile {
	return &fstest.MapFile{Data: []byte("---\n" + front + "---\n\n# Title\n"), Mode: 0, ModTime: time.Time{}, Sys: nil}
}

// store has one fault per leaf: an issue with no ID, a Ready issue blocked by a Draft, a Ready issue
// blocked by an unknown ID, and an issue filed in the wrong folder.
func store() fstest.MapFS {
	return fstest.MapFS{
		readyOK:             file("issue_id: a1\nstatus: Ready\n"),
		"Ready/blocked.md":  file("issue_id: a2\nstatus: Ready\nblocked_by: [a3]\n"),
		"Ready/missing.md":  file("issue_id: a4\nstatus: Ready\nblocked_by: [zz]\n"),
		"Draft/draft.md":    file("issue_id: a3\nstatus: Draft\n"),
		"Draft/noid.md":     file("status: Draft\n"),
		"Draft/misfiled.md": file("issue_id: a5\nstatus: Ready\n"),
	}
}

func TestChecks(t *testing.T) {
	t.Parallel()

	for _, row := range []struct {
		name string
		want string
		args []string
	}{
		{"id", "Draft/noid.md: no issue_id\n", []string{"id", cmdCheck}},
		{
			"relation",
			"Ready/blocked.md: blocked by a3, which is Draft\nReady/missing.md: blocked by zz, which is missing\n",
			[]string{cmdRelation, cmdCheck},
		},
		{"status", "Draft/misfiled.md: status Ready disagrees with folder Draft\n", []string{cmdCheck}},
	} {
		t.Run(row.name, func(t *testing.T) {
			t.Parallel()

			var out bytes.Buffer

			err := issue.Run(t.Context(), deps(store(), &out), row.args)
			if !errors.Is(err, issue.ErrFaults) || out.String() != row.want {
				t.Errorf("Run(%v) = %q, %v, want %q and ErrFaults", row.args, out.String(), err, row.want)
			}
		})
	}
}

func TestChecksPassOnCleanStore(t *testing.T) {
	t.Parallel()

	clean := fstest.MapFS{readyOK: file("issue_id: a1\nstatus: Ready\n")}

	for _, args := range [][]string{{"id", cmdCheck}, {cmdRelation, cmdCheck}, {cmdCheck}} {
		var out bytes.Buffer

		err := issue.Run(t.Context(), deps(clean, &out), args)
		if err != nil || out.Len() != 0 {
			t.Errorf("Run(%v) = %q, %v, want no output and no error", args, out.String(), err)
		}
	}
}

func TestRelationReadsBlockList(t *testing.T) {
	t.Parallel()

	blocked := fstest.MapFS{
		"Ready/a.md": file(
			"issue_id: a1\nstatus: Ready\nblocked_by:\n  - a2\n  - owner/repo#12\nrelates_to:\n  - a9\n",
		),
		"Draft/b.md": file("issue_id: a2\nstatus: Draft\n"),
	}
	want := "Ready/a.md: blocked by a2, which is Draft\nReady/a.md: blocked by owner/repo#12, which is missing\n"

	var out bytes.Buffer

	err := issue.Run(t.Context(), deps(blocked, &out), []string{cmdRelation, cmdCheck})
	if !errors.Is(err, issue.ErrFaults) || out.String() != want {
		t.Errorf("Run = %q, %v, want %q and ErrFaults", out.String(), err, want)
	}
}

func TestStatusCheckTakesReference(t *testing.T) {
	t.Parallel()

	clean := fstest.MapFS{readyOK: file("issue_id: a1\nstatus: Ready\n")}

	var out bytes.Buffer

	err := issue.Run(t.Context(), deps(clean, &out), []string{cmdCheck, "owner/repo#7"})
	if err != nil {
		t.Errorf("Run with a reference = %v, want nil", err)
	}

	for _, bad := range []string{"owner/repo", "repo#7", "owner/repo#0", "a/b/c#1", "o/r#x"} {
		err = issue.Run(t.Context(), deps(clean, &out), []string{cmdCheck, bad})
		if !errors.Is(err, issue.ErrReference) {
			t.Errorf("Run(%q) = %v, want ErrReference", bad, err)
		}
	}
}
