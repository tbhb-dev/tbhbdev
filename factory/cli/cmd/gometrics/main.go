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
	"os"
	"os/exec"
	"path/filepath"
	"strings"

	"golang.org/x/tools/go/packages"
)

const mode = packages.NeedName | packages.NeedFiles | packages.NeedImports

const (
	fanIn  = "fan_in"
	fanOut = "fan_out"
)

var errUsage = errors.New("usage: gometrics WORKSPACE_OR_MODULE_DIR")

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

// load reads the workspace's modules, or the single module in dir.
func load(dir string) ([]*packages.Package, error) {
	dir, err := filepath.Abs(dir)
	if err != nil {
		return nil, fmt.Errorf("resolve the checkout: %w", err)
	}

	workspace := "off"
	patterns := []string{"./..."}

	root, err := os.OpenRoot(dir)
	if err != nil {
		return nil, fmt.Errorf("open the checkout: %w", err)
	}

	_, statErr := root.Stat("go.work")

	err = root.Close()
	if err != nil {
		return nil, fmt.Errorf("close the checkout: %w", err)
	}

	if statErr == nil {
		workspace = filepath.Join(dir, "go.work")
		command := exec.CommandContext(context.Background(), "go", "list", "-m", "-f", "{{.Path}}/...")
		command.Dir = dir
		command.Stderr = os.Stderr

		command.Env = append(os.Environ(), "GOWORK="+workspace)

		output, listErr := command.Output()
		if listErr != nil {
			return nil, fmt.Errorf("list Go workspace modules: %w", listErr)
		}

		patterns = strings.Fields(string(output))
	} else if !errors.Is(statErr, os.ErrNotExist) {
		return nil, fmt.Errorf("find the Go workspace: %w", statErr)
	}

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

// measure counts the checkout's packages by import path.
func measure(dir string) (Report, error) {
	loaded, err := load(dir)
	if err != nil {
		return Report{}, err
	}

	edges := map[string][]string{}
	fanInCount := map[string]int{}

	for _, pkg := range loaded {
		edges[pkg.PkgPath] = nil
	}

	for _, pkg := range loaded {
		module := pkg.PkgPath

		for path := range pkg.Imports {
			if _, ok := edges[path]; ok {
				edges[module] = append(edges[module], path)
				fanInCount[path]++
			}
		}
	}

	report := Report{Totals: map[string]int{}, Modules: map[string]Metrics{}}

	for _, pkg := range loaded {
		module := pkg.PkgPath

		metrics, countErr := count(pkg)
		if countErr != nil {
			return Report{}, countErr
		}

		in, out := fanInCount[module], len(edges[module])
		metrics[fanIn], metrics[fanOut] = float64(in), float64(out)
		metrics["instability"] = float64(out) / float64(max(1, in+out))
		report.Modules[module] = metrics
		report.Totals["cumulative_component_dependency"] += len(reachable(edges, module))
	}

	return report, nil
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
	metrics := Metrics{"lines": 0, "functions": 0, "public_names": 0}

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
			metrics["lines"] += float64(codeLines(files.File(start), start, text))
		}
	}

	return metrics, nil
}

// countDeclarations counts symbols and returns the first non-import position.
func countDeclarations(decls []ast.Decl, metrics Metrics) token.Pos {
	var start token.Pos

	for _, decl := range decls {
		switch decl := decl.(type) {
		case *ast.FuncDecl:
			metrics["functions"]++
			metrics["public_names"] += float64(exported(decl.Recv == nil, decl.Name))
		case *ast.GenDecl:
			if decl.Tok == token.IMPORT {
				continue
			}

			for _, spec := range decl.Specs {
				metrics["public_names"] += float64(specNames(spec))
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
