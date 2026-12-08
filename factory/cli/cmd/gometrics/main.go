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
	"maps"
	"math"
	"os"
	"path/filepath"
	"slices"
	"strings"

	"golang.org/x/tools/go/packages"
)

const mode = packages.NeedName | packages.NeedFiles | packages.NeedImports |
	packages.NeedSyntax | packages.NeedModule | packages.NeedTypes | packages.NeedForTest

const (
	fanIn  = "fan_in"
	fanOut = "fan_out"
)

var errUsage = errors.New("usage: gometrics MODULE_DIR")

// Metrics holds the per-package numbers that the Python report also has,
// under the Python report's names: fan_in, fan_out, instability, lines,
// functions and public_names. It adds abstractness, the share of types that
// are interfaces, and distance, how far the package is from the main sequence
// where abstractness plus instability is one.
type Metrics map[string]float64

// Report is the JSON the Python design report reads in place of a source tree.
type Report struct {
	Totals  map[string]int     `json:"totals"`
	Modules map[string]Metrics `json:"modules"`
	// Layers names the go-arch-lint component that holds each package.
	Layers              map[string]string `json:"layers"`
	Chain               []string          `json:"chain,omitempty"`
	InterfaceViolations []string          `json:"violations,omitempty"`
}

func main() {
	err := run(os.Args[1:], os.Stdout)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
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
	if err != nil {
		return fmt.Errorf("write the report: %w", err)
	}

	return nil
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
		Tests:      true,
		Overlay:    nil,
		// The module is read alone, even inside the repository workspace.
		Env: append(os.Environ(), "GOWORK=off"),
	}, "./...")
	if err != nil {
		return Report{}, fmt.Errorf("load %s: %w", dir, err)
	}

	for _, pkg := range loaded {
		if len(pkg.Errors) > 0 {
			return Report{}, pkg.Errors[0]
		}
	}

	report := Report{
		Totals: map[string]int{}, Modules: map[string]Metrics{}, Layers: nil, Chain: nil,
		InterfaceViolations: checkInterfaces(loaded),
	}
	production := slices.DeleteFunc(loaded, func(pkg *packages.Package) bool {
		return pkg.ForTest != "" || isTestBinary(pkg)
	})
	names := map[string]string{}
	root := ""

	for _, pkg := range production {
		names[pkg.PkgPath] = strings.TrimPrefix(strings.TrimPrefix(pkg.PkgPath, pkg.Module.Path), "/")
		root = pkg.Module.Dir
	}

	edges := map[string][]string{}
	fanInCount := map[string]int{}

	for _, pkg := range production {
		module := names[pkg.PkgPath]

		for path := range pkg.Imports {
			if target, ok := names[path]; ok {
				edges[module] = append(edges[module], target)
				fanInCount[target]++
			}
		}
	}

	paths := map[string][]string{}

	for _, pkg := range production {
		module := names[pkg.PkgPath]
		metrics := count(pkg)
		in, out := fanInCount[module], len(edges[module])
		metrics[fanIn], metrics[fanOut] = float64(in), float64(out)
		metrics["instability"] = float64(out) / float64(max(1, in+out))
		metrics["distance"] = math.Abs(metrics["abstractness"] + metrics["instability"] - 1)
		report.Modules[strings.ReplaceAll(module, "/", ".")] = metrics
		report.Totals["cumulative_component_dependency"] += len(reachable(edges, module))

		if pkg.Name == "main" {
			path := longestDomainPath(edges, module, paths)
			report.Chain = longerPath(report.Chain, path)
		}
	}

	report.Layers, err = layers(root, slices.Sorted(maps.Keys(report.Modules)))

	return report, err
}

// longestDomainPath reuses paths through shared imports in the acyclic Go graph.
func longestDomainPath(edges map[string][]string, start string, paths map[string][]string) []string {
	if path, ok := paths[start]; ok {
		return path
	}

	var path []string

	for _, next := range edges[start] {
		path = longerPath(path, longestDomainPath(edges, next, paths))
	}

	if len(path) > 0 || strings.HasPrefix(start, "internal/domain/") {
		path = append([]string{start}, path...)
	}

	paths[start] = path

	return path
}

func longerPath(first, second []string) []string {
	if len(second) > len(first) || (len(second) == len(first) && slices.Compare(second, first) < 0) {
		return second
	}

	return first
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
	metrics := Metrics{"lines": 0, "functions": 0, "public_names": 0, "abstractness": 0}
	types, interfaces := 0, 0

	for _, file := range pkg.GoFiles {
		text, err := os.ReadFile(filepath.Clean(file))
		if err == nil {
			metrics["lines"] += float64(bytes.Count(text, []byte("\n")))
		}
	}

	for _, file := range pkg.Syntax {
		for _, decl := range file.Decls {
			switch decl := decl.(type) {
			case *ast.FuncDecl:
				metrics["functions"]++
				metrics["public_names"] += float64(exported(decl.Recv == nil, decl.Name))
			case *ast.GenDecl:
				for _, spec := range decl.Specs {
					metrics["public_names"] += float64(specNames(spec))
					types, interfaces = countType(spec, types, interfaces)
				}
			}
		}
	}

	metrics["abstractness"] = float64(interfaces) / float64(max(1, types))

	return metrics
}

// countType adds a type declaration to the totals of types and interfaces.
func countType(spec ast.Spec, types, interfaces int) (int, int) {
	typeSpec, ok := spec.(*ast.TypeSpec)
	if !ok {
		return types, interfaces
	}

	if _, abstract := typeSpec.Type.(*ast.InterfaceType); abstract {
		interfaces++
	}

	return types + 1, interfaces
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
