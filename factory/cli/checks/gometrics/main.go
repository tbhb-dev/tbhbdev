// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command gometrics prints the design metrics of a Go module as the JSON
// report that the shared design report reads next to the Python metrics.
package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"go/ast"
	"os"
	"strings"

	"golang.org/x/tools/go/packages"
)

const mode = packages.NeedName | packages.NeedFiles | packages.NeedImports |
	packages.NeedSyntax | packages.NeedModule

var errUsage = errors.New("usage: gometrics MODULE_DIR")

// Metrics holds the per-package numbers that the Python report also has. The
// JSON names are the Python report's.
type Metrics struct {
	FanIn       int     `json:"fan_in"`  //nolint:tagliatelle // The Python report reads these names.
	FanOut      int     `json:"fan_out"` //nolint:tagliatelle // The Python report reads these names.
	Instability float64 `json:"instability"`
	Lines       int     `json:"lines"`
	Functions   int     `json:"functions"`
	PublicNames int     `json:"public_names"` //nolint:tagliatelle // The Python report reads these names.
}

// Report is the JSON the Python design report reads in place of a source tree.
type Report struct {
	Totals  map[string]int     `json:"totals"`
	Modules map[string]Metrics `json:"modules"`
}

func main() {
	err := run(os.Args[1:], os.Stdout) //nolint:forbidigo // The command's entry point.
	if err != nil {
		fmt.Fprintln(os.Stderr, err) //nolint:forbidigo // The command's entry point.
		os.Exit(1)                   //nolint:forbidigo // The command's entry point.
	}
}

func run(args []string, out *os.File) error {
	if len(args) != 1 {
		return errUsage
	}

	report, err := measure(args[0])
	if err != nil {
		return err
	}

	data, err := json.MarshalIndent(report, "", "  ")
	if err != nil {
		return fmt.Errorf("encode the report: %w", err)
	}

	_, err = fmt.Fprintf(out, "%s\n", data)

	return err //nolint:wrapcheck // The write error says enough.
}

// measure loads the packages of the module in dir and counts them.
func measure(dir string) (Report, error) {
	loaded, err := packages.Load(&packages.Config{
		Mode:       mode,
		Dir:        dir,
		Context:    nil,
		Logf:       nil,
		BuildFlags: nil,
		Fset:       nil,
		ParseFile:  nil,
		Tests:      false,
		Overlay:    nil,
		// The module is read alone, even inside the repository workspace.
		Env: append(os.Environ(), "GOWORK=off"),
	}, "./...")
	if err != nil {
		return Report{}, fmt.Errorf("load %s: %w", dir, err)
	}

	names := map[string]string{}

	for _, pkg := range loaded {
		if len(pkg.Errors) > 0 {
			return Report{}, pkg.Errors[0]
		}

		names[pkg.PkgPath] = name(pkg)
	}

	edges := map[string][]string{}
	fanIn := map[string]int{}

	for _, pkg := range loaded {
		module := names[pkg.PkgPath]

		for path := range pkg.Imports {
			if target, ok := names[path]; ok {
				edges[module] = append(edges[module], target)
				fanIn[target]++
			}
		}
	}

	report := Report{Totals: map[string]int{}, Modules: map[string]Metrics{}}

	for _, pkg := range loaded {
		module := names[pkg.PkgPath]
		metrics := count(pkg)
		metrics.FanIn, metrics.FanOut = fanIn[module], len(edges[module])
		metrics.Instability = float64(metrics.FanOut) /
			float64(max(1, metrics.FanIn+metrics.FanOut))
		report.Modules[module] = metrics
		report.Totals["cumulative_component_dependency"] += len(reachable(edges, module))
	}

	return report, nil
}

// name is the package path below its module, with dots as in the Python report.
func name(pkg *packages.Package) string {
	rest := strings.TrimPrefix(strings.TrimPrefix(pkg.PkgPath, pkg.Module.Path), "/")

	return strings.ReplaceAll(rest, "/", ".")
}

// reachable lists the packages that start imports, directly or not.
func reachable(edges map[string][]string, start string) []string {
	seen := map[string]bool{start: true}
	pending := []string{start}

	var found []string

	for len(pending) > 0 {
		last := len(pending) - 1
		current := pending[last]
		pending = pending[:last]

		for _, next := range edges[current] {
			if !seen[next] {
				seen[next] = true
				found = append(found, next)
				pending = append(pending, next)
			}
		}
	}

	return found
}

// count measures the files of one package.
func count(pkg *packages.Package) Metrics {
	var metrics Metrics

	for _, file := range pkg.GoFiles {
		text, err := os.ReadFile(file) //nolint:gosec // The files are the loaded package's.
		if err == nil {
			metrics.Lines += bytes.Count(text, []byte("\n"))
		}
	}

	for _, file := range pkg.Syntax {
		for _, decl := range file.Decls {
			switch decl := decl.(type) {
			case *ast.FuncDecl:
				metrics.Functions++
				metrics.PublicNames += exported(decl.Recv == nil, decl.Name)
			case *ast.GenDecl:
				for _, spec := range decl.Specs {
					metrics.PublicNames += specNames(spec)
				}
			}
		}
	}

	return metrics
}

func specNames(spec ast.Spec) int {
	switch spec := spec.(type) {
	case *ast.TypeSpec:
		return exported(true, spec.Name)
	case *ast.ValueSpec:
		total := 0

		for _, ident := range spec.Names {
			total += exported(true, ident)
		}

		return total
	}

	return 0
}

func exported(top bool, ident *ast.Ident) int {
	if top && ident.IsExported() {
		return 1
	}

	return 0
}
