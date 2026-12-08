// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"strings"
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
		"a": {
			fanIn: 0, fanOut: 2, instability: 1, abstractness: 0, distance: 0,
			lines: 11, functions: 1, publicNames: 1,
		},
		"b": {
			fanIn: 1, fanOut: 1, instability: 0.5, abstractness: 0.5, distance: 0,
			lines: 11, functions: 1, publicNames: 1,
		},
		"c": {
			fanIn: 2, fanOut: 0, instability: 0, abstractness: 1, distance: 0,
			lines: 7, functions: 1, publicNames: 1,
		},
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

	if got := head.Modules["d"]; got[fanOut] != 1 || got[instability] != 1 || got[distance] != 0 {
		t.Errorf("d = %+v, want one import, instability 1, and distance 0", got)
	}

	if got := head.Modules["c"]; got[abstractness] != 0 || got[distance] != 1 {
		t.Errorf("c = %+v, want abstractness 0 and distance 1", got)
	}

	if base.Modules["c"][fanIn] != 2 || head.Modules["c"][fanIn] != 3 {
		t.Errorf("c fan-in = %v then %v, want 2 then 3",
			base.Modules["c"][fanIn], head.Modules["c"][fanIn])
	}

	if head.Totals["cumulative_component_dependency"] != 4 {
		t.Errorf("head totals = %v, want cumulative dependency 4", head.Totals)
	}
}

func TestMeasureCommandImportDepth(t *testing.T) {
	t.Parallel()

	report, err := measure("testdata/command")
	if err != nil {
		t.Fatal(err)
	}

	data, err := json.Marshal(report)
	if err != nil {
		t.Fatal(err)
	}

	want := `"chain":["cmd/app","internal/bridge","internal/domain/deep"]`
	if !strings.Contains(string(data), want) {
		t.Errorf("report = %s, want %s", data, want)
	}
}

// The core package has one interface and one struct, and the app package
// imports it, so core is stable and half abstract and app is unstable and
// concrete. Each package carries the go-arch-lint component of its directory.
func TestMeasureDistanceAndLayers(t *testing.T) {
	t.Parallel()

	got, err := measure("testdata/layers")
	if err != nil {
		t.Fatal(err)
	}

	for name, want := range map[string][3]float64{
		"core": {0, 0.5, 0.5},
		"app":  {1, 0, 0},
	} {
		metrics := got.Modules[name]
		if have := [3]float64{
			metrics[instability], metrics[abstractness], metrics[distance],
		}; have != want {
			t.Errorf("%s instability, abstractness, distance = %v, want %v", name, have, want)
		}
	}

	wantLayers := map[string]string{"core": "domain", "app": "entry"}
	if !reflect.DeepEqual(got.Layers, wantLayers) {
		t.Errorf("layers = %v, want %v", got.Layers, wantLayers)
	}
}
