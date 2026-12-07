// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"os"
	"path/filepath"
	"reflect"
	"testing"
)

// TestMain runs go/packages with the go command that Bazel provides as data.
func TestMain(m *testing.M) {
	command := os.Getenv("GO_COMMAND")
	if command != "" {
		bin := filepath.Join(os.Getenv("TEST_SRCDIR"), command)
		tmp := os.Getenv("TEST_TMPDIR")
		path := filepath.Dir(bin) + string(os.PathListSeparator) + os.Getenv("PATH")

		for key, value := range map[string]string{
			"PATH":        path,
			"GOROOT":      filepath.Dir(filepath.Dir(bin)),
			"GOTOOLCHAIN": "local",
			"GOCACHE":     filepath.Join(tmp, "gocache"),
			"GOPATH":      filepath.Join(tmp, "gopath"),
			"GOFLAGS":     "-mod=mod",
			"GOPROXY":     "off",
		} {
			err := os.Setenv(key, value)
			if err != nil {
				panic(err)
			}
		}
	}

	os.Exit(m.Run())
}

// The Python design report test measures the same graph of three modules
// and expects these shared numbers.
func TestMeasureSharedMetrics(t *testing.T) {
	t.Parallel()

	got, err := measure("testdata/base")
	if err != nil {
		t.Fatal(err)
	}

	want := map[string]Metrics{
		"a": {FanIn: 0, FanOut: 2, Instability: 1, Lines: 11, Functions: 1, PublicNames: 1},
		"b": {FanIn: 1, FanOut: 1, Instability: 0.5, Lines: 5, Functions: 1, PublicNames: 1},
		"c": {FanIn: 2, FanOut: 0, Instability: 0, Lines: 3, Functions: 1, PublicNames: 1},
	}
	if !reflect.DeepEqual(got.Modules, want) {
		t.Errorf("modules = %+v, want %+v", got.Modules, want)
	}

	if got.Totals["cumulative_component_dependency"] != 3 {
		t.Errorf("totals = %v, want cumulative dependency 3", got.Totals)
	}
}

// The head adds one package that imports c, the change that the Python
// design report test renders for a base and a head.
func TestMeasureKnownChange(t *testing.T) {
	t.Parallel()

	base, err := measure("testdata/base")
	if err != nil {
		t.Fatal(err)
	}

	head, err := measure("testdata/head")
	if err != nil {
		t.Fatal(err)
	}

	if got := head.Modules["d"]; got.FanOut != 1 || got.Instability != 1 {
		t.Errorf("d = %+v, want one import and instability 1", got)
	}

	if base.Modules["c"].FanIn != 2 || head.Modules["c"].FanIn != 3 {
		t.Errorf("c fan-in = %d then %d, want 2 then 3",
			base.Modules["c"].FanIn, head.Modules["c"].FanIn)
	}

	if head.Totals["cumulative_component_dependency"] != 4 {
		t.Errorf("head totals = %v, want cumulative dependency 4", head.Totals)
	}
}
