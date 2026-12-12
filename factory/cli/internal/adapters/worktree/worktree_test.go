// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package worktree_test

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"testing"

	"github.com/rogpeppe/go-internal/testscript"
	"go.tbhb.dev/tbhbdev/factory/support/testkit"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/worktree"
)

func TestResolveMatchesGit(t *testing.T) {
	t.Parallel()

	var git string

	if pinned := os.Getenv("GIT_FIXTURE_BINARY"); pinned != "" {
		git = filepath.Join(os.Getenv("TEST_SRCDIR"), pinned)
	} else {
		var err error

		git, err = exec.LookPath("git")
		if err != nil {
			t.Fatal(err)
		}
	}

	var params testscript.Params

	params.Dir = "testdata"
	params.Setup = func(env *testscript.Env) error {
		err := testkit.Setup(env)
		if err != nil {
			return fmt.Errorf("set up Git fixture: %w", err)
		}

		env.Setenv("GIT", git)

		bin := t.TempDir()

		// The pinned Git wrapper and submodule script call these utilities.
		for _, name := range []string{"basename", "dirname", "readlink", "sed", "uname"} {
			err = os.Symlink(filepath.Join("/usr/bin", name), filepath.Join(bin, name))
			if err != nil {
				return fmt.Errorf("link Git fixture tool %q: %w", name, err)
			}
		}

		env.Setenv("PATH", bin+string(filepath.ListSeparator)+env.Getenv("PATH"))

		return nil
	}
	params.Cmds = map[string]func(*testscript.TestScript, bool, []string){
		"resolve": func(script *testscript.TestScript, _ bool, args []string) {
			paths, err := worktree.Resolve(script.MkAbs(args[0]))
			script.Check(err)

			_, err = fmt.Fprintf(script.Stdout(), "%s\n%s\n%s\n", paths.Root, paths.GitDir, paths.CommonDir)
			script.Check(err)
		},
	}

	testscript.Run(t, params)
}
