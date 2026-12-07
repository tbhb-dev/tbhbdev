// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"os"
	"path/filepath"
	"reflect"
	"slices"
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

func writeGoModule(t *testing.T, dir, modulePath, source string) {
	t.Helper()

	err := os.MkdirAll(dir, 0o750)
	if err != nil {
		t.Fatal(err)
	}

	err = os.WriteFile(filepath.Join(dir, "go.mod"), []byte("module "+modulePath+"\n\ngo 1.27\n"), 0o600)
	if err != nil {
		t.Fatal(err)
	}

	err = os.WriteFile(filepath.Join(dir, "pkg.go"), []byte(source), 0o600)
	if err != nil {
		t.Fatal(err)
	}
}

func TestAPIDiff(t *testing.T) {
	t.Parallel()

	tmp := t.TempDir()
	base := filepath.Join(tmp, "base", "factory", "config")
	head := filepath.Join(tmp, "head", "factory", "config")

	writeGoModule(t, base, "go.tbhb.dev/tbhbdev/factory/config", `package config

type Reader interface {
	Read() string
}

func Load(name string) error { return nil }
func Keep(a string) {}
`)
	writeGoModule(t, head, "go.tbhb.dev/tbhbdev/factory/config", `package config

type Reader interface {
	Read() string
}

func Load(name string, strict bool) error { return nil }
func Keep(renamed string) {}
func Added() string { return "" }
`)

	got, err := apiDiff(base, head)
	if err != nil {
		t.Fatal(err)
	}

	if !hasChange(got.Compatible, "Added") {
		t.Errorf("Compatible = %v, want Added", got.Compatible)
	}

	if !hasChange(got.Incompatible, "Load") {
		t.Errorf("Incompatible = %v, want Load", got.Incompatible)
	}

	if hasChange(got.Compatible, "Keep") || hasChange(got.Incompatible, "Keep") {
		t.Errorf("parameter rename Keep should not be reported: %+v", got)
	}
}

func hasChange(items []string, substr string) bool {
	return slices.ContainsFunc(items, func(item string) bool {
		return strings.Contains(item, substr)
	})
}
