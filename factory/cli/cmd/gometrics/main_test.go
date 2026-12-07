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

func shared(in, out, instability, lines, codeLines float64) Metrics {
	return Metrics{
		fanIn: in, fanOut: out, "instability": instability, "lines": lines,
		"code_lines": codeLines, "functions": 1, "public_names": 1,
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
		"a": shared(0, 2, 1, 11, 8),
		"b": shared(1, 1, 0.5, 5, 2),
		"c": shared(2, 0, 0, 3, 1),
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

func TestPackageMetricsSurviveMovingDeclarations(t *testing.T) {
	t.Parallel()

	const (
		header  = "package sample\n\n"
		private = "var private = 1\n"
		public  = "// Public comment.\n/* a comment\n    across lines */\nconst Public = 1 // trailing comment"
	)

	dir := t.TempDir()
	first := filepath.Join(dir, "first.go")
	second := filepath.Join(dir, "second.go")
	write := func(path, source string) {
		t.Helper()

		err := os.WriteFile(path, []byte(source), 0o600)
		if err != nil {
			t.Fatal(err)
		}
	}
	write(filepath.Join(dir, "go.mod"), "module example.test/sample\n\ngo 1.27\n")
	write(first, header+private+public)

	base, err := measure(dir)
	if err != nil {
		t.Fatal(err)
	}

	write(first, header+private)
	write(second, header+public)

	head, err := measure(dir)
	if err != nil {
		t.Fatal(err)
	}

	for _, report := range []Report{base, head} {
		if got := report.Modules[""]; got["code_lines"] != 2 || got["public_names"] != 1 {
			t.Errorf("package = %+v, want 2 code lines and 1 export", got)
		}
	}
}

func TestCodeLinesCountsLiteralContent(t *testing.T) {
	t.Parallel()

	const source = "package sample\n//line marker.go:100\n" +
		"var private = `literal\n// still a literal\n\nend`\n" +
		"const Public = \"/* literal */\" // trailing comment"
	if got := codeLines([]byte(source)); got != 4 {
		t.Errorf("code lines = %d, want 4", got)
	}
}
