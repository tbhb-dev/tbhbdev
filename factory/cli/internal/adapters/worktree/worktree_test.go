// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package worktree_test

import (
	"fmt"
	"os"
	"path/filepath"
	"testing"

	"github.com/rogpeppe/go-internal/testscript"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/worktree"
)

func TestResolveMatchesGit(t *testing.T) {
	t.Parallel()

	git := "git"
	if pinned := os.Getenv("GIT_FIXTURE_BINARY"); pinned != "" {
		git = filepath.Join(os.Getenv("TEST_SRCDIR"), pinned)
	}

	var params testscript.Params

	params.Dir = "testdata"
	params.Cmds = map[string]func(*testscript.TestScript, bool, []string){
		"git": func(script *testscript.TestScript, _ bool, args []string) { script.Check(script.Exec(git, args...)) },
		"resolve": func(script *testscript.TestScript, _ bool, args []string) {
			paths, err := worktree.Resolve(script.MkAbs(args[0]))
			script.Check(err)

			_, err = fmt.Fprintf(script.Stdout(), "%s\n%s\n%s\n", paths.Root, paths.GitDir, paths.CommonDir)
			script.Check(err)
		},
	}

	testscript.Run(t, params)
}
