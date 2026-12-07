// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command gometrics prints the design metrics of a Go module as the JSON
// report that the shared design report reads next to the Python metrics.
package main

import (
	"bytes"
	"cmp"
	"encoding/json"
	"errors"
	"fmt"
	"go/ast"
	"go/token"
	"go/types"
	"os"
	"path/filepath"
	"slices"
	"strings"

	"golang.org/x/tools/go/packages"
)

const mode = packages.NeedName | packages.NeedFiles | packages.NeedImports |
	packages.NeedSyntax | packages.NeedModule | packages.NeedTypes | packages.NeedTypesInfo

const (
	fanIn  = "fan_in"
	fanOut = "fan_out"
)

var errUsage = errors.New("usage: gometrics MODULE_DIR")

// Metrics holds the per-package numbers that the Python report also has,
// under the Python report's names: fan_in, fan_out, instability, lines,
// functions and public_names.
type Metrics map[string]float64

// InterfaceInfo describes a consumer-owned Go interface and its implementations.
type InterfaceInfo struct {
	Package        string `json:"package"`
	Name           string `json:"name"`
	Methods        int    `json:"methods"`
	Providers      int    `json:"providers"`
	HandFakes      int    `json:"handFakes"`
	GeneratedFakes int    `json:"generatedFakes"`
}

// Report is the JSON the Python design report reads in place of a source tree.
type Report struct {
	Totals     map[string]int     `json:"totals"`
	Modules    map[string]Metrics `json:"modules"`
	Interfaces []InterfaceInfo    `json:"interfaces,omitempty"`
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

	prod, test, names, err := splitPackages(loaded)
	if err != nil {
		return Report{}, err
	}

	edges := map[string][]string{}
	fanInCount := map[string]int{}

	for _, pkg := range prod {
		module := names[pkg.PkgPath]

		for path := range pkg.Imports {
			if target, ok := names[path]; ok {
				edges[module] = append(edges[module], target)
				fanInCount[target]++
			}
		}
	}

	report := Report{Totals: map[string]int{}, Modules: map[string]Metrics{}, Interfaces: nil}

	for _, pkg := range prod {
		module := names[pkg.PkgPath]
		metrics := count(pkg)
		in, out := fanInCount[module], len(edges[module])
		metrics[fanIn], metrics[fanOut] = float64(in), float64(out)
		metrics["instability"] = float64(out) / float64(max(1, in+out))
		report.Modules[module] = metrics
		report.Totals["cumulative_component_dependency"] += len(reachable(edges, module))
	}

	report.Interfaces = collectInterfaces(prod, test)

	return report, nil
}

func splitPackages(loaded []*packages.Package) ([]*packages.Package, []*packages.Package, map[string]string, error) {
	var prod, test []*packages.Package

	names := map[string]string{}

	for _, pkg := range loaded {
		if len(pkg.Errors) > 0 {
			return nil, nil, nil, pkg.Errors[0]
		}

		if strings.HasSuffix(pkg.PkgPath, ".test") {
			continue
		}

		if strings.Contains(pkg.ID, " [") || pkg.ForTest != "" {
			test = append(test, pkg)

			continue
		}

		prod = append(prod, pkg)
		names[pkg.PkgPath] = name(pkg)
	}

	return prod, test, names, nil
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
	metrics := Metrics{"lines": 0, "functions": 0, "public_names": 0}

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

type consumerInterface struct {
	iface   *types.Interface
	pkgName string
	name    string
}

type concreteCandidates struct {
	providers      []types.Type
	handFakes      []types.Type
	generatedFakes []types.Type
}

func collectInterfaces(prod, test []*packages.Package) []InterfaceInfo {
	interfaces := findConsumerInterfaces(prod)
	if len(interfaces) == 0 {
		return nil
	}

	candidates := findConcreteCandidates(prod, test)
	result := make([]InterfaceInfo, 0, len(interfaces))

	for _, item := range interfaces {
		result = append(result, InterfaceInfo{
			Package:        item.pkgName,
			Name:           item.name,
			Methods:        item.iface.NumMethods(),
			Providers:      countImplements(item.iface, candidates.providers),
			HandFakes:      countImplements(item.iface, candidates.handFakes),
			GeneratedFakes: countImplements(item.iface, candidates.generatedFakes),
		})
	}

	slices.SortFunc(result, func(a, b InterfaceInfo) int {
		if c := cmp.Compare(a.Package, b.Package); c != 0 {
			return c
		}

		return cmp.Compare(a.Name, b.Name)
	})

	return result
}

func findConsumerInterfaces(prod []*packages.Package) []consumerInterface {
	var found []consumerInterface

	for _, pkg := range prod {
		pkgName := name(pkg)
		scope := pkg.Types.Scope()

		for _, objName := range scope.Names() {
			typeName, isType := scope.Lookup(objName).(*types.TypeName)
			if !isType || typeName.IsAlias() || isGenerated(pkg, typeName.Pos()) {
				continue
			}

			named, isNamed := typeName.Type().(*types.Named)
			if !isNamed || named.TypeParams().Len() > 0 {
				continue
			}

			iface, isIface := named.Underlying().(*types.Interface)
			if !isIface || iface.NumMethods() == 0 {
				continue
			}

			found = append(found, consumerInterface{
				iface:   iface,
				pkgName: pkgName,
				name:    objName,
			})
		}
	}

	return found
}

func findConcreteCandidates(prod, test []*packages.Package) concreteCandidates {
	var candidates concreteCandidates

	appendCandidates(prod, false, &candidates)
	appendCandidates(test, true, &candidates)

	return candidates
}

func appendCandidates(pkgs []*packages.Package, testOnly bool, candidates *concreteCandidates) {
	for _, pkg := range pkgs {
		for _, typeName := range concreteTypeNames(pkg, testOnly) {
			switch {
			case isGenerated(pkg, typeName.Pos()):
				candidates.generatedFakes = append(candidates.generatedFakes, typeName.Type())
			case testOnly:
				candidates.handFakes = append(candidates.handFakes, typeName.Type())
			default:
				candidates.providers = append(candidates.providers, typeName.Type())
			}
		}
	}
}

func concreteTypeNames(pkg *packages.Package, testOnly bool) []*types.TypeName {
	var found []*types.TypeName

	scope := pkg.Types.Scope()

	for _, objName := range scope.Names() {
		typeName, isType := scope.Lookup(objName).(*types.TypeName)
		if !isType || typeName.IsAlias() {
			continue
		}

		if testOnly && !isTestFile(pkg, typeName.Pos()) {
			continue
		}

		named, isNamed := typeName.Type().(*types.Named)
		if !isNamed || named.TypeParams().Len() > 0 {
			continue
		}

		if _, isIface := named.Underlying().(*types.Interface); isIface {
			continue
		}

		found = append(found, typeName)
	}

	return found
}

func countImplements(iface *types.Interface, candidates []types.Type) int {
	total := 0

	for _, candidate := range candidates {
		if types.Implements(candidate, iface) || types.Implements(types.NewPointer(candidate), iface) {
			total++
		}
	}

	return total
}

func isGenerated(pkg *packages.Package, pos token.Pos) bool {
	for _, file := range pkg.Syntax {
		if file.Pos() <= pos && pos <= file.End() {
			return ast.IsGenerated(file)
		}
	}

	return false
}

func isTestFile(pkg *packages.Package, pos token.Pos) bool {
	return strings.HasSuffix(pkg.Fset.Position(pos).Filename, "_test.go")
}
