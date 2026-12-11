// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command servicecheck reports layout and lifecycle findings for factory services.
package main

import (
	"errors"
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"html"
	"io/fs"
	"os"
	"path"
	"regexp"
	"slices"
	"strconv"
	"strings"
)

var serviceModules = []string{
	"factory/agent-capacity",
	"factory/api",
	"factory/dispatcher",
	"factory/events",
	"factory/github-metrics",
	"factory/workflow-worker",
}

var (
	workspaceUses = regexp.MustCompile(`(?m)^use[ \t]+(\([^)]*\)|[^ \t\n]+)`)
	lineComment   = regexp.MustCompile(`(?m)//[^\n]*`)
	modulePath    = regexp.MustCompile(`(?m)^module[ \t]+([^ \t\n]+)`)
)

func main() {
	if len(os.Args) != 2 {
		fmt.Fprintln(os.Stderr, "usage: servicecheck CHECKOUT")
		os.Exit(2)
	}

	tree := os.DirFS(os.Args[1])
	fmt.Printf("\n## Go service conformance\n\nChecked %d modules.\n\n", len(serviceModules))
	for _, module := range serviceModules {
		findings, err := serviceFindings(tree, module)
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(2)
		}

		for _, finding := range findings {
			fmt.Printf("- <code>%s</code>\n", html.EscapeString(finding))
		}
	}
}

type serviceTree struct {
	tree     fs.FS
	module   string
	commands map[string]map[string]*ast.File
	probes   map[string]bool
	findings []string
}

func (s *serviceTree) finding(rule, file, message string) {
	s.findings = append(s.findings, fmt.Sprintf("%s %s: %s", rule, file, message))
}

func (s *serviceTree) visit(file string, entry fs.DirEntry, err error) error {
	if err != nil {
		return fmt.Errorf("walk %s: %w", file, err)
	}

	if entry.IsDir() {
		name := entry.Name()
		if name == "testdata" || name == "vendor" || strings.HasPrefix(name, ".") || strings.HasPrefix(name, "_") {
			return fs.SkipDir
		}

		return nil
	}

	if !strings.HasSuffix(file, ".go") || strings.HasSuffix(file, "_test.go") {
		return nil
	}

	source, err := fs.ReadFile(s.tree, file)
	if err != nil {
		return fmt.Errorf("read %s: %w", file, err)
	}

	syntax, err := parser.ParseFile(token.NewFileSet(), file, source, parser.ParseComments|parser.SkipObjectResolution)
	if err != nil {
		return fmt.Errorf("parse %s: %w", file, err)
	}

	s.recordProbes(syntax)

	dir := path.Dir(file)
	parts := strings.Split(strings.TrimPrefix(file, s.module+"/"), "/")

	switch {
	case len(parts) == 3 && parts[0] == "cmd":
		if s.commands[dir] == nil {
			s.commands[dir] = make(map[string]*ast.File)
		}

		s.commands[dir][parts[2]] = syntax
	case syntax.Name.Name == "main":
		s.finding("go-layout-004", file, "put the program in cmd/<name>/main.go")
	case parts[0] != "internal" || len(parts) < 3:
		s.finding("go-layout-006", dir, "put the package under internal/")
	}

	return nil
}

func (s *serviceTree) recordProbes(file *ast.File) {
	for node := range ast.Preorder(file) {
		var value *ast.BasicLit

		switch node := node.(type) {
		case *ast.CallExpr:
			if sel, ok := node.Fun.(*ast.SelectorExpr); ok && len(node.Args) > 0 &&
				(sel.Sel.Name == "Handle" || sel.Sel.Name == "HandleFunc") {
				value, _ = node.Args[0].(*ast.BasicLit)
			}
		case *ast.BinaryExpr:
			if sel, ok := node.X.(*ast.SelectorExpr); ok && sel.Sel.Name == "Path" && node.Op == token.EQL {
				value, _ = node.Y.(*ast.BasicLit)
			}
		}

		if value != nil && value.Kind == token.STRING {
			pattern, _ := strconv.Unquote(value.Value)
			s.probes[strings.TrimPrefix(pattern, "GET ")] = true
		}
	}
}

func (s *serviceTree) checkCommands(cli string) {
	if len(s.commands) == 0 {
		s.finding("go-layout-004", s.module, "no program found at cmd/<name>/main.go")
	}

	for dir, files := range s.commands {
		file := path.Join(dir, "main.go")
		main := files["main.go"]

		if main == nil || main.Name.Name != "main" {
			s.finding("go-layout-004", file, "main.go must declare package main")
			continue
		}

		signals, thin := commandRules(main, path.Base(dir), cli)
		if !thin || len(files) != 1 {
			s.finding("go-layout-005", file, "keep only signal setup, CLI invocation and exit in the command package")
		}

		if !signals {
			s.finding("go-service-001", file, "create the root context in main for Interrupt and SIGTERM")
		}
	}
}

func serviceFindings(tree fs.FS, module string) ([]string, error) {
	scan := serviceTree{
		tree: tree, module: module, commands: make(map[string]map[string]*ast.File), probes: make(map[string]bool),
	}

	work, err := fs.ReadFile(tree, "go.work")
	if err != nil && !errors.Is(err, fs.ErrNotExist) {
		return nil, err
	}

	listed := false
	for _, directive := range workspaceUses.FindAllStringSubmatch(lineComment.ReplaceAllString(string(work), ""), -1) {
		for _, dir := range strings.Fields(strings.Trim(directive[1], "()")) {
			listed = listed || path.Clean(strings.Trim(dir, `"`)) == module
		}
	}
	if !listed {
		scan.finding("go-layout-001", module, "module is missing from go.work")
	}

	manifest, err := fs.ReadFile(tree, module+"/go.mod")
	if errors.Is(err, fs.ErrNotExist) {
		scan.finding("go-layout-001", module, "required go.mod is missing")
	} else if err != nil {
		return nil, err
	}

	for _, name := range []string{"README.md", "OWNERS"} {
		file := path.Join(module, name)
		info, err := fs.Stat(tree, file)
		if errors.Is(err, fs.ErrNotExist) || err == nil && !info.Mode().IsRegular() {
			scan.finding("go-layout-003", file, "required file is missing")
		} else if err != nil {
			return nil, err
		}
	}

	if err := fs.WalkDir(tree, module, scan.visit); err != nil && !errors.Is(err, fs.ErrNotExist) {
		return nil, err
	}

	directive := modulePath.FindString(string(manifest))
	scan.checkCommands(strings.Trim(strings.TrimSpace(strings.TrimPrefix(directive, "module")), `"`) + "/internal/cli")

	if !scan.probes["/healthz"] {
		scan.finding("go-service-002", module, "no /healthz route found")
	}

	// The capacity collector may use a readiness file.
	if module != "factory/agent-capacity" && !scan.probes["/readyz"] {
		scan.finding("go-service-003", module, "no /readyz route found")
	}

	slices.Sort(scan.findings)

	return slices.Compact(scan.findings), nil
}
