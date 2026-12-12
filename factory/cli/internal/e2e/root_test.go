// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package e2e_test

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"testing"

	"github.com/rogpeppe/go-internal/testscript"
	"go.tbhb.dev/tbhbdev/factory/support/testkit"
)

func setBinaryEnv(env *testscript.Env, module, relPath, envKey, exeName string) {
	if relPath == "" {
		env.Setenv("CLI_MODULE", module)
		env.Setenv(envKey, filepath.Join(env.WorkDir, exeName))

		return
	}

	env.Setenv(envKey, filepath.Join(os.Getenv("TEST_SRCDIR"), relPath))
}

func TestRootBinary(t *testing.T) {
	t.Parallel()

	binary := os.Getenv("TBHBDEV_NEXT_BINARY")
	e2eBinary := os.Getenv("TBHBDEV_NEXT_E2E_BINARY")
	stampedBinary := os.Getenv("TBHBDEV_NEXT_STAMPED_BINARY")
	buildBinary := binary == "" || e2eBinary == "" || stampedBinary == ""

	module, err := filepath.Abs("../..")
	if err != nil {
		t.Fatal(err)
	}

	var params testscript.Params

	params.Dir = "testdata"
	params.Condition = func(name string) (bool, error) {
		return name == "build-binary" && buildBinary, nil
	}
	params.Setup = func(env *testscript.Env) error {
		setupErr := testkit.Setup(env)
		if setupErr != nil {
			return fmt.Errorf("set up CLI script: %w", setupErr)
		}

		setBinaryEnv(env, module, binary, "CLI_BINARY", "tbhbdev-next.exe")
		setBinaryEnv(env, module, e2eBinary, "E2E_BINARY", "tbhbdev-next-e2e.exe")
		setBinaryEnv(env, module, stampedBinary, "STAMPED_BINARY", "tbhbdev-next-stamped.exe")

		if buildBinary {
			goTool, lookupErr := exec.LookPath("go")
			if lookupErr != nil {
				return fmt.Errorf("find Go for the CLI script: %w", lookupErr)
			}

			env.Setenv("GO_TOOL", goTool)
		}

		return nil
	}

	testscript.Run(t, params)
}
