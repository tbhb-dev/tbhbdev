// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package envcheck_test

import (
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"testing"

	"golang.org/x/tools/go/analysis/analysistest"

	"go.tbhb.dev/tbhbdev/tools/lint/envcheck"
)

func TestMain(m *testing.M) {
	if command := os.Getenv("GO_COMMAND"); command != "" && os.Getenv("ENVCHECK_REEXEC") != "1" {
		bin := filepath.Join(os.Getenv("TEST_SRCDIR"), command)
		tmp := os.Getenv("TEST_TMPDIR")
		cmd := exec.Command(os.Args[0], os.Args[1:]...)
		cmd.Stdout = os.Stdout
		cmd.Stderr = os.Stderr
		cmd.Env = append(os.Environ(),
			"ENVCHECK_REEXEC=1",
			"PATH="+filepath.Dir(bin)+string(os.PathListSeparator)+os.Getenv("PATH"),
			"GOROOT="+filepath.Dir(filepath.Dir(bin)),
			"GOTOOLCHAIN=local",
			"GOCACHE="+filepath.Join(tmp, "gocache"),
			"GOPATH="+filepath.Join(tmp, "gopath"),
			"GOPROXY=off",
		)
		if err := cmd.Run(); err != nil {
			var exitErr *exec.ExitError
			if errors.As(err, &exitErr) {
				os.Exit(exitErr.ExitCode())
			}
			os.Exit(1)
		}
		os.Exit(0)
	}

	os.Exit(m.Run())
}

func TestAnalyzer(t *testing.T) {
	t.Parallel()

	analysistest.Run(
		t,
		analysistest.TestData(),
		envcheck.Analyzer,
		"registered",
		"unregistered",
		"aliased",
		"domain/bad",
	)
}
