// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package issue_test

import (
	"bytes"
	"errors"
	"testing"
	"testing/fstest"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/issue"
)

func file(front string) *fstest.MapFile {
	return &fstest.MapFile{Data: []byte("---\n" + front + "---\n\n# Title\n")}
}

// store has one fault per leaf: an issue with no ID, a Ready issue blocked by a Draft, a Ready issue
// blocked by an unknown ID, and an issue filed in the wrong folder.
func store() fstest.MapFS {
	return fstest.MapFS{
		"Ready/ok.md":       file("issue_id: a1\nstatus: Ready\n"),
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
		args []string
		want string
	}{
		{"id", []string{"id", "check"}, "Draft/noid.md: no issue_id\n"},
		{
			"relation", []string{"relation", "check"},
			"Ready/blocked.md: blocked by a3, which is Draft\nReady/missing.md: blocked by zz, which is missing\n",
		},
		{"status", []string{"check"}, "Draft/misfiled.md: status Ready disagrees with folder Draft\n"},
	} {
		t.Run(row.name, func(t *testing.T) {
			t.Parallel()

			var out bytes.Buffer

			err := issue.Run(t.Context(), issue.Deps{Store: store(), Stdout: &out}, row.args)
			if !errors.Is(err, issue.ErrFaults) || out.String() != row.want {
				t.Errorf("Run(%v) = %q, %v, want %q and ErrFaults", row.args, out.String(), err, row.want)
			}
		})
	}
}

func TestChecksPassOnCleanStore(t *testing.T) {
	t.Parallel()

	clean := fstest.MapFS{"Ready/ok.md": file("issue_id: a1\nstatus: Ready\n")}

	for _, args := range [][]string{{"id", "check"}, {"relation", "check"}, {"check"}} {
		var out bytes.Buffer

		err := issue.Run(t.Context(), issue.Deps{Store: clean, Stdout: &out}, args)
		if err != nil || out.Len() != 0 {
			t.Errorf("Run(%v) = %q, %v, want no output and no error", args, out.String(), err)
		}
	}
}
