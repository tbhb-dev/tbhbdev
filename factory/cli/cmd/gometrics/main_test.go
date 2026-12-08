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

func shared(in, out, instability, lines float64) Metrics {
	return Metrics{
		fanIn: in, fanOut: out, "instability": instability, "lines": lines,
		"functions": 1, "public_names": 1, "abstractness": 0, "distance": 1 - instability,
	}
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
		"a": shared(0, 2, 1, 11),
		"b": shared(1, 1, 0.5, 5),
		"c": shared(2, 0, 0, 3),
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

	if got := head.Modules["d"]; got[fanOut] != 1 || got["instability"] != 1 || got["distance"] != 0 {
		t.Errorf("d = %+v, want one import and instability 1", got)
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

func TestMeasureConsumerInterfaces(t *testing.T) {
	t.Parallel()

	report, err := measure("testdata/interfaces")
	if err != nil {
		t.Fatal(err)
	}

	data, err := json.Marshal(report)
	if err != nil {
		t.Fatal(err)
	}

	var checks struct {
		InterfaceViolations []string `json:"violations"`
	}

	err = json.Unmarshal(data, &checks)
	if err != nil {
		t.Fatal(err)
	}

	want := []string{
		"consumer.Generated has a generated fake (consumer.GeneratedFake)",
		"consumer.Generated requires a hand-written test double",
		"consumer.Missing requires a hand-written test double",
		"consumer.Wide has 6 methods (limit 5)",
	}
	if !reflect.DeepEqual(checks.InterfaceViolations, want) {
		t.Errorf("interface violations = %q, want %q", checks.InterfaceViolations, want)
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
			metrics["instability"], metrics["abstractness"], metrics["distance"],
		}; have != want {
			t.Errorf("%s instability, abstractness, distance = %v, want %v", name, have, want)
		}
	}

	wantLayers := map[string]string{"core": "domain", "app": "entry"}
	if !reflect.DeepEqual(got.Layers, wantLayers) {
		t.Errorf("layers = %v, want %v", got.Layers, wantLayers)
	}
}
