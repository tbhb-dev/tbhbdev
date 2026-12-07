// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package e2e_test

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/rogpeppe/go-internal/testscript"
)

func TestRootBinary(t *testing.T) {
	t.Parallel()

	binary := os.Getenv("TBHBDEV_NEXT_BINARY")

	module, err := filepath.Abs("../..")
	if err != nil {
		t.Fatal(err)
	}

	var params testscript.Params

	params.Dir = "testdata"
	params.Condition = func(name string) (bool, error) {
		return name == "build-binary" && binary == "", nil
	}
	params.Setup = func(env *testscript.Env) error {
		if binary == "" {
			env.Setenv("CLI_MODULE", module)
			env.Setenv("CLI_BINARY", filepath.Join(env.WorkDir, "tbhbdev-next.exe"))
		} else {
			env.Setenv("CLI_BINARY", filepath.Join(os.Getenv("TEST_SRCDIR"), binary))
		}

		return nil
	}

	testscript.Run(t, params)
}
