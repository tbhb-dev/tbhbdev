// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"encoding/json"
	"go/parser"
	"go/token"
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
			"GOFLAGS":     "-mod=readonly",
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
		"fixture/a": {
			fanIn: 0, fanOut: 2, instability: 1, abstractness: 0, distance: 0,
			lines: 4, functions: 1, publicNames: 1,
		},
		"fixture/b": {
			fanIn: 1, fanOut: 1, instability: 0.5, abstractness: 0.5, distance: 0,
			lines: 4, functions: 1, publicNames: 1,
		},
		"fixture/c": {
			fanIn: 2, fanOut: 0, instability: 0, abstractness: 1, distance: 0,
			lines: 3, functions: 1, publicNames: 1,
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

	if got := head.Modules["fixture/d"]; got[fanOut] != 1 || got[instability] != 1 || got[distance] != 0 {
		t.Errorf("d = %+v, want one import, instability 1, and distance 0", got)
	}

	if got := head.Modules["fixture/c"]; got[abstractness] != 0 || got[distance] != 1 {
		t.Errorf("c = %+v, want abstractness 0 and distance 1", got)
	}

	if base.Modules["fixture/c"][fanIn] != 2 || head.Modules["fixture/c"][fanIn] != 3 {
		t.Errorf("c fan-in = %v then %v, want 2 then 3",
			base.Modules["fixture/c"][fanIn], head.Modules["fixture/c"][fanIn])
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

	want := `"chain":["fixture/cmd/app","fixture/internal/bridge","fixture/internal/domain/deep"]`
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
		"fixture/core": {0, 0.5, 0.5},
		"fixture/app":  {1, 0, 0},
	} {
		metrics := got.Modules[name]
		if have := [3]float64{
			metrics[instability], metrics[abstractness], metrics[distance],
		}; have != want {
			t.Errorf("%s instability, abstractness, distance = %v, want %v", name, have, want)
		}
	}

	wantLayers := map[string]string{"fixture/core": "domain", "fixture/app": "entry"}
	if !reflect.DeepEqual(got.Layers, wantLayers) {
		t.Errorf("layers = %v, want %v", got.Layers, wantLayers)
	}
}

func TestMeasureSplitPackage(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()

	files := map[string]string{
		"go.mod": "module fixture\n\ngo 1.27\n",
		"a.go": "package fixture\nimport \"fmt\"\n\n// A comment\n" +
			"func First() { fmt.Print(\"/* not a comment */\") }\n\n" +
			"func Second() { fmt.Print(`first\nsecond`) }\n" +
			"var Public, private = 1, 2",
	}

	for name, source := range files {
		err := os.WriteFile(filepath.Join(dir, name), []byte(source), 0o600)
		if err != nil {
			t.Fatal(err)
		}
	}

	base, err := measure(dir)
	if err != nil {
		t.Fatal(err)
	}

	want := base.Modules["fixture"]
	if want[lines] != 4 || want[publicNames] != 3 {
		t.Fatalf("base = %v, want four code lines and three exports", want)
	}

	for name, source := range map[string]string{
		"a.go": "package fixture\nimport \"fmt\"\nfunc First() { fmt.Print(\"/* not a comment */\") }\n",
		"b.go": "package fixture\nimport \"fmt\"\nfunc Second() { fmt.Print(`first\nsecond`) }\n" +
			"/* one\n   two */ var Public, private = 1, 2",
	} {
		err = os.WriteFile(filepath.Join(dir, name), []byte(source), 0o600)
		if err != nil {
			t.Fatal(err)
		}
	}

	head, err := measure(dir)
	if err != nil {
		t.Fatal(err)
	}

	if got := head.Modules["fixture"]; !reflect.DeepEqual(got, want) {
		t.Errorf("split package = %v, want %v", got, want)
	}
}

func TestLoadWorkspace(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()

	files := map[string]string{
		"go.work":      "go 1.27\n\nuse (\n ./one\n two\n)\n",
		"one/go.mod":   "module fixture/one\n\ngo 1.27\n",
		"one/pkg/a.go": "package pkg\nfunc First() {}\n",
		"two/go.mod":   "module fixture/two\n\ngo 1.27\n",
		"two/pkg/a.go": "package pkg\nfunc Second() {}\nfunc Third() {}\n",
	}

	for path, source := range files {
		name := filepath.Join(dir, path)

		err := os.MkdirAll(filepath.Dir(name), 0o750)
		if err != nil {
			t.Fatal(err)
		}

		err = os.WriteFile(name, []byte(source), 0o600)
		if err != nil {
			t.Fatal(err)
		}
	}

	loaded, err := load(dir)
	if err != nil {
		t.Fatal(err)
	}

	paths := map[string]bool{}
	for _, pkg := range loaded {
		paths[pkg.PkgPath] = true
	}

	if !paths["fixture/one/pkg"] || !paths["fixture/two/pkg"] || len(loaded) != 2 {
		t.Errorf("unexpected workspace packages: %v", paths)
	}
}

func TestCountDeclarationsOnPhysicalLines(t *testing.T) {
	t.Parallel()

	source := []byte("package fixture\nimport \"fmt\"\n" +
		"//line adjusted.go:100\ntype Exported struct{}\n" +
		"func (Exported) Method() { fmt.Println() }\nconst Public, private = 1, 2")
	files := token.NewFileSet()

	file, err := parser.ParseFile(files, "test.go", source, parser.SkipObjectResolution)
	if err != nil || file == nil {
		t.Fatal(err)

		return
	}

	metrics := Metrics{}
	start := countDeclarations(file.Decls, metrics)
	physicalLines := codeLines(files.File(start), start, source)

	if physicalLines != 3 || metrics[publicNames] != 2 || metrics[functions] != 1 {
		t.Errorf("counted %d lines with %v, want three lines, two exports and one method", physicalLines, metrics)
	}
}

// The workspace holds two modules. The first requires the other, one external
// module that it uses, and one that only the external module needs.
func TestMeasureDependencies(t *testing.T) {
	t.Parallel()

	report, err := measure("testdata/dependencies")
	if err != nil {
		t.Fatal(err)
	}

	if want := []string{"example.test/direct"}; !slices.Equal(report.Dependencies, want) {
		t.Errorf("dependencies = %v, want %v", report.Dependencies, want)
	}

	if report.Totals["direct_dependencies"] != 1 || report.Totals["transitive_dependencies"] != 2 {
		t.Errorf("totals = %v, want 1 direct and 2 transitive", report.Totals)
	}

	if want := []string{"example.test/direct", "example.test/indirect"}; !slices.Equal(report.Graph.Modules, want) {
		t.Errorf("transitive modules = %v, want %v", report.Graph.Modules, want)
	}

	direct := report.Graph.Dependencies["example.test/direct"]
	if want := []string{"example.test/indirect"}; !slices.Equal(direct, want) {
		t.Errorf("dependencies of the direct module = %v, want %v", direct, want)
	}
}

// A module without requirements reports explicit zeros, not missing data.
func TestMeasureWithoutDependencies(t *testing.T) {
	t.Parallel()

	report, err := measure("testdata/base")
	if err != nil {
		t.Fatal(err)
	}

	data, err := json.Marshal(report)
	if err != nil {
		t.Fatal(err)
	}

	for _, want := range []string{`"dependencies":[]`, `"direct_dependencies":0`, `"transitive_dependencies":0`} {
		if !strings.Contains(string(data), want) {
			t.Errorf("report = %s, want %s", data, want)
		}
	}
}
