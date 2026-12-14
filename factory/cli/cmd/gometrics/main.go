// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command gometrics prints the design metrics of a Go workspace or module as the JSON
// report that the shared design report reads next to the Python metrics.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"go/ast"
	"go/parser"
	"go/scanner"
	"go/token"
	"go/types"
	"maps"
	"math"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"

	"golang.org/x/tools/go/packages"
)

const mode = packages.NeedName | packages.NeedFiles | packages.NeedImports |
	packages.NeedSyntax | packages.NeedTypes | packages.NeedModule | packages.NeedForTest

const (
	abstractness = "abstractness"
	distance     = "distance"
	fanIn        = "fan_in"
	fanOut       = "fan_out"
	functions    = "functions"
	instability  = "instability"
	lines        = "lines"
	publicNames  = "public_names"
)

var errUsage = errors.New("usage: gometrics WORKSPACE_OR_MODULE_DIR")

// Metrics holds the per-package numbers that the Python report also has,
// under the Python report's names: fan_in, fan_out, instability, lines,
// functions and public_names. It adds abstractness, the share of types that
// are interfaces, and distance, how far the package is from the main sequence
// where abstractness plus instability is one.
type Metrics map[string]float64

// DependencyGraph records the external module paths reachable in the workspace.
type DependencyGraph struct {
	// Dependencies lists the paths reachable from each direct dependency.
	Dependencies map[string][]string `json:"dependencies"`
	// Modules includes direct and transitive dependencies.
	Modules []string `json:"modules"`
}

// Report is the JSON the Python design report reads in place of a source tree.
type Report struct {
	Totals  map[string]int     `json:"totals"`
	Modules map[string]Metrics `json:"modules"`
	// Layers names the go-arch-lint component that holds each package.
	Layers map[string]string `json:"layers"`
	// Dependencies lists the external modules that the workspace requires directly.
	Dependencies        []string        `json:"dependencies"`
	Graph               DependencyGraph `json:"graph"`
	Chain               []string        `json:"chain,omitempty"`
	InterfaceViolations []string        `json:"violations,omitempty"`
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

// checkout resolves dir and finds its Go workspace file.
func checkout(dir string) (string, string, error) {
	dir, err := filepath.Abs(dir)
	if err != nil {
		return "", "", fmt.Errorf("resolve the checkout: %w", err)
	}

	workspace, err := workspaceFile(dir)

	return dir, workspace, err
}

// workspaceFile names the go.work file of dir, or "off" for a single module.
func workspaceFile(dir string) (string, error) {
	root, err := os.OpenRoot(dir)
	if err != nil {
		return "", fmt.Errorf("open the checkout: %w", err)
	}

	// Bazel links its runfiles, and Stat refuses a link out of the root.
	_, statErr := root.Lstat("go.work")

	err = root.Close()
	if err != nil {
		return "", fmt.Errorf("close the checkout: %w", err)
	}

	switch {
	case statErr == nil:
		return filepath.Join(dir, "go.work"), nil
	case errors.Is(statErr, os.ErrNotExist):
		return "off", nil
	default:
		return "", fmt.Errorf("find the Go workspace: %w", statErr)
	}
}

// load reads the workspace's modules, or the single module in dir.
func load(dir string) ([]*packages.Package, error) {
	dir, workspace, err := checkout(dir)
	if err != nil {
		return nil, err
	}

	patterns := []string{"./..."}

	if workspace != "off" {
		output, listErr := goOutput(
			exec.CommandContext(context.Background(), "go", "list", "-m", "-f", "{{.Path}}/..."), dir, workspace,
		)
		if listErr != nil {
			return nil, fmt.Errorf("list Go workspace modules: %w", listErr)
		}

		patterns = strings.Fields(output)
	}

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
		Env:        append(os.Environ(), "GOWORK="+workspace),
	}, patterns...)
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

// begin loads the checkout and starts its report with the dependency counts.
func begin(dir string) (Report, []*packages.Package, error) {
	loaded, err := load(dir)
	if err != nil {
		return Report{}, nil, err
	}

	report := Report{
		Totals: map[string]int{}, Modules: map[string]Metrics{}, Layers: nil, Chain: nil,
		Dependencies:        nil,
		Graph:               DependencyGraph{Dependencies: nil, Modules: nil},
		InterfaceViolations: checkInterfaces(loaded),
	}

	return report, loaded, addDependencies(&report, dir)
}

// measure counts the checkout's packages by import path.
func measure(dir string) (Report, error) {
	report, loaded, err := begin(dir)
	if err != nil {
		return Report{}, err
	}

	production := slices.DeleteFunc(loaded, func(pkg *packages.Package) bool {
		return pkg.ForTest != "" || isTestBinary(pkg)
	})

	edges := map[string][]string{}
	fanInCount := map[string]int{}

	domain := map[string]bool{}

	for _, pkg := range production {
		edges[pkg.PkgPath] = nil
		domain[pkg.PkgPath] = strings.HasPrefix(relative(pkg), "internal/domain/")
	}

	for _, pkg := range production {
		module := pkg.PkgPath

		for path := range pkg.Imports {
			if _, ok := edges[path]; ok {
				edges[module] = append(edges[module], path)
				fanInCount[path]++
			}
		}
	}

	paths := map[string][]string{}

	for _, pkg := range production {
		module := pkg.PkgPath

		metrics, countErr := count(pkg)
		if countErr != nil {
			return Report{}, countErr
		}

		in, out := fanInCount[module], len(edges[module])
		metrics[fanIn], metrics[fanOut] = float64(in), float64(out)
		metrics[instability] = float64(out) / float64(max(1, in+out))
		metrics[distance] = math.Abs(metrics[abstractness] + metrics[instability] - 1)
		report.Modules[module] = metrics
		report.Totals["cumulative_component_dependency"] += len(reachable(edges, module))

		if pkg.Name == "main" {
			path := longestDomainPath(edges, domain, module, paths)
			report.Chain = longerPath(report.Chain, path)
		}
	}

	report.Layers, err = packageLayers(production)
	if err != nil {
		return Report{}, err
	}

	return report, nil
}

// relative is the package path below its module.
func relative(pkg *packages.Package) string {
	return strings.TrimPrefix(strings.TrimPrefix(pkg.PkgPath, pkg.Module.Path), "/")
}

// packageLayers maps each package to the go-arch-lint component of its module
// that holds it, keyed by import path.
func packageLayers(loaded []*packages.Package) (map[string]string, error) {
	found := map[string]string{}
	dirs := map[string]map[string]string{}

	for _, pkg := range loaded {
		if dirs[pkg.Module.Dir] == nil {
			dirs[pkg.Module.Dir] = map[string]string{}
		}

		dirs[pkg.Module.Dir][strings.ReplaceAll(relative(pkg), "/", ".")] = pkg.PkgPath
	}

	for _, dir := range slices.Sorted(maps.Keys(dirs)) {
		named, err := layers(dir, slices.Sorted(maps.Keys(dirs[dir])))
		if err != nil {
			return nil, err
		}

		for name, component := range named {
			found[dirs[dir][name]] = component
		}
	}

	return found, nil
}

// longestDomainPath reuses paths through shared imports in the acyclic Go graph.
func longestDomainPath(
	edges map[string][]string, domain map[string]bool, start string, paths map[string][]string,
) []string {
	if path, ok := paths[start]; ok {
		return path
	}

	var path []string

	for _, next := range edges[start] {
		path = longerPath(path, longestDomainPath(edges, domain, next, paths))
	}

	if len(path) > 0 || domain[start] {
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
func count(pkg *packages.Package) (Metrics, error) {
	metrics := Metrics{lines: 0, functions: 0, publicNames: 0}

	for _, path := range pkg.GoFiles {
		// Bazel's runfiles can link to sources outside the package directory.
		resolved, err := filepath.EvalSymlinks(path)
		if err != nil {
			return nil, fmt.Errorf("resolve Go source: %w", err)
		}

		root, err := os.OpenRoot(filepath.Dir(resolved))
		if err != nil {
			return nil, fmt.Errorf("open Go source directory: %w", err)
		}

		text, readErr := root.ReadFile(filepath.Base(resolved))

		err = errors.Join(readErr, root.Close())
		if err != nil {
			return nil, fmt.Errorf("read Go source: %w", err)
		}

		files := token.NewFileSet()

		file, err := parser.ParseFile(files, path, text, parser.SkipObjectResolution)
		if err != nil {
			return nil, fmt.Errorf("parse Go source: %w", err)
		}

		start := countDeclarations(file.Decls, metrics)
		if start.IsValid() {
			metrics[lines] += float64(codeLines(files.File(start), start, text))
		}
	}

	metrics[abstractness] = interfaceFraction(pkg.Types.Scope())

	return metrics, nil
}

// countDeclarations counts symbols and returns the first non-import position.
func countDeclarations(decls []ast.Decl, metrics Metrics) token.Pos {
	var start token.Pos

	for _, decl := range decls {
		switch decl := decl.(type) {
		case *ast.FuncDecl:
			metrics[functions]++
			metrics[publicNames] += float64(exported(decl.Recv == nil, decl.Name))
		case *ast.GenDecl:
			if decl.Tok == token.IMPORT {
				continue
			}

			for _, spec := range decl.Specs {
				metrics[publicNames] += float64(specNames(spec))
			}
		}

		if !start.IsValid() {
			start = decl.Pos()
		}
	}

	return start
}

// codeLines counts lines with tokens after the package and imports.
func codeLines(file *token.File, start token.Pos, source []byte) int {
	var scan scanner.Scanner
	scan.Init(file, source, nil, 0)

	lines, last := 0, 0

	for pos, tok, literal := scan.Scan(); tok != token.EOF; pos, tok, literal = scan.Scan() {
		if pos < start || (tok == token.SEMICOLON && literal == "\n") {
			continue
		}

		first := file.PositionFor(pos, false).Line
		end := first + strings.Count(literal, "\n")
		lines += end - max(last, first-1)
		last = end
	}

	return lines
}

// interfaceFraction counts defined types. Aliases add to neither count.
func interfaceFraction(scope *types.Scope) float64 {
	counts := map[bool]int{}

	for _, name := range scope.Names() {
		decl, ok := scope.Lookup(name).(*types.TypeName)
		if !ok || decl.IsAlias() {
			continue
		}

		counts[types.IsInterface(decl.Type())]++
	}

	interfaces, concrete := counts[true], counts[false]

	return float64(interfaces) / float64(max(1, interfaces+concrete))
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
