// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package session

import (
	"context"
	"errors"
	"os"
	"os/exec"
	"testing"
	"time"
)

func TestAliasLockRefusesSecondProcess(t *testing.T) {
	t.Parallel()

	const aliasDirEnv = "AGENT_CAPACITY_TEST_ALIAS_DIR"

	dir, isChild := os.LookupEnv(aliasDirEnv)
	if !isChild {
		dir = t.TempDir()
	}

	alias, err := os.OpenRoot(dir)
	must(t, err)

	defer alias.Close()

	lock, err := lockAlias(alias)

	if isChild {
		if lock != nil || !errors.Is(err, ErrArguments) {
			t.Fatalf("contended lock returned %v and %v, want nil and %v", lock, err, ErrArguments)
		}

		return
	}

	must(t, err)

	defer lock.Close()

	executable, err := os.Executable()
	must(t, err)

	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()

	child := exec.CommandContext(ctx, executable, "-test.run=^TestAliasLockRefusesSecondProcess$")

	child.Env = append(os.Environ(), aliasDirEnv+"="+dir)

	output, err := child.CombinedOutput()
	if err != nil {
		t.Fatalf("contender did not exit successfully while the lock was held: %v\n%s", err, output)
	}
}
