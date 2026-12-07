// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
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
		"functions": 1, "public_names": 1,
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

	if got := head.Modules["d"]; got[fanOut] != 1 || got["instability"] != 1 {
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

// TestDiffAPIsConfigAndSupportModules checks that apidiff runs on both
// factory/config and factory/support and separates additions from breaking changes.
func TestDiffAPIsConfigAndSupportModules(t *testing.T) {
	t.Parallel()

	got, err := diffAPIs("testdata/apidiff/base", "testdata/apidiff/head")
	if err != nil {
		t.Fatal(err)
	}

	cases := []struct {
		module   string
		breaking string
		addition string
	}{
		{"go.tbhb.dev/tbhbdev/factory/config", "Load", "Reload"},
		{"go.tbhb.dev/tbhbdev/factory/support", "", "Extra"},
	}

	for _, want := range cases {
		mod, found := got.Modules[want.module]
		if !found {
			t.Fatalf("missing module %s in %+v", want.module, got.Modules)
		}

		assertChange(t, want.module, "breaking", mod.Breaking, want.breaking)
		assertChange(t, want.module, "additions", mod.Additions, want.addition)
	}
}

func assertChange(t *testing.T, module, kind string, got []string, want string) {
	t.Helper()

	if want == "" {
		if len(got) != 0 {
			t.Errorf("%s %s = %v, want none", module, kind, got)
		}

		return
	}

	if len(got) != 1 || !strings.Contains(got[0], want) {
		t.Errorf("%s %s = %v, want %s", module, kind, got, want)
	}
}

// TestDiffAPIsSkipsUnreleasedSupportModule verifies that a missing support
// module on base does not fail the report.
func TestDiffAPIsSkipsUnreleasedSupportModule(t *testing.T) {
	t.Parallel()

	base := t.TempDir()
	cfgBase := filepath.Join(base, "factory", "config")

	err := os.MkdirAll(cfgBase, 0o750)
	if err != nil {
		t.Fatal(err)
	}

	err = os.CopyFS(cfgBase, os.DirFS("testdata/apidiff/base/factory/config"))
	if err != nil {
		t.Fatal(err)
	}

	got, err := diffAPIs(base, "testdata/apidiff/head")
	if err != nil {
		t.Fatal(err)
	}

	if _, found := got.Modules["go.tbhb.dev/tbhbdev/factory/config"]; !found {
		t.Fatalf("missing config module in %+v", got.Modules)
	}

	if _, found := got.Modules["go.tbhb.dev/tbhbdev/factory/support"]; found {
		t.Errorf("unexpected support module in %+v", got.Modules)
	}
}
