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
	"io/fs"
	"os"
	"path/filepath"
	"strings"

	"golang.org/x/tools/go/packages"
)

const mode = packages.NeedName | packages.NeedFiles | packages.NeedImports |
	packages.NeedSyntax | packages.NeedModule

const (
	fanIn  = "fan_in"
	fanOut = "fan_out"
)

var errUsage = errors.New("usage: gometrics MODULE_DIR")

// Metrics holds the per-package numbers that the Python report also has,
// under the Python report's names: fan_in, fan_out, instability, lines,
// functions and public_names.
type Metrics map[string]float64

// Report is the JSON the Python design report reads in place of a source tree.
type Report struct {
	Totals  map[string]int     `json:"totals"`
	Modules map[string]Metrics `json:"modules"`
}

func main() {
	err := run(os.Args[1:], os.Stdout)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

func run(args []string, out *os.File) error {
	if len(args) == 3 && args[0] == "--apidiff" {
		return runAPIDiff(args[1], args[2], out)
	}

	if len(args) != 1 {
		return errUsage
	}

	report, err := measure(args[0])
	if err != nil {
		return err
	}

	return writeJSON(report, out)
}

func writeJSON(value any, out *os.File) error {
	data, err := json.MarshalIndent(value, "", "  ")
	if err != nil {
		return fmt.Errorf("encode the report: %w", err)
	}

	_, err = fmt.Fprintf(out, "%s\n", data)
	if err != nil {
		return fmt.Errorf("write the report: %w", err)
	}

	return nil
}

func loadPackages(dir string, loadMode packages.LoadMode) ([]*packages.Package, error) {
	loaded, err := packages.Load(&packages.Config{
		Mode:       loadMode,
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
		return nil, fmt.Errorf("load %s: %w", dir, err)
	}

	for _, pkg := range loaded {
		if len(pkg.Errors) > 0 {
			return nil, pkg.Errors[0]
		}
	}

	return loaded, nil
}

// measure loads the packages of the module in dir and counts them.
func measure(dir string) (Report, error) {
	loaded, err := loadPackages(dir, mode)
	if err != nil {
		return Report{}, err
	}

	names := map[string]string{}

	for _, pkg := range loaded {
		names[pkg.PkgPath] = name(pkg)
	}

	edges := map[string][]string{}
	fanInCount := map[string]int{}

	for _, pkg := range loaded {
		module := names[pkg.PkgPath]

		for path := range pkg.Imports {
			if target, ok := names[path]; ok {
				edges[module] = append(edges[module], target)
				fanInCount[target]++
			}
		}
	}

	report := Report{Totals: map[string]int{}, Modules: map[string]Metrics{}}

	for _, pkg := range loaded {
		module := names[pkg.PkgPath]
		metrics := count(pkg)
		in, out := fanInCount[module], len(edges[module])
		metrics[fanIn], metrics[fanOut] = float64(in), float64(out)
		metrics["instability"] = float64(out) / float64(max(1, in+out))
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
	metrics := Metrics{"lines": float64(countLines(pkg.GoFiles)), "functions": 0, "public_names": 0}

	for _, file := range pkg.Syntax {
		for _, decl := range file.Decls {
			switch decl := decl.(type) {
			case *ast.FuncDecl:
				metrics["functions"]++
				metrics["public_names"] += float64(exported(decl.Recv == nil, decl.Name))
			case *ast.GenDecl:
				for _, spec := range decl.Specs {
					metrics["public_names"] += float64(specNames(spec))
				}
			}
		}
	}

	return metrics
}

func countLines(files []string) int {
	lines := 0

	for _, file := range files {
		text, err := fs.ReadFile(os.DirFS(filepath.Dir(file)), filepath.Base(file))
		if err == nil {
			lines += bytes.Count(text, []byte("\n"))
		}
	}

	return lines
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
