// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"go/ast"
	"go/token"
	"path"
	"slices"
	"strconv"
	"strings"
)

type serviceCommand struct {
	main    *ast.FuncDecl
	imports map[string]string
}

func (c serviceCommand) selector(expr ast.Expr) string {
	if sel, ok := expr.(*ast.SelectorExpr); ok {
		if pkg, ok := sel.X.(*ast.Ident); ok {
			return c.imports[pkg.Name] + "." + sel.Sel.Name
		}
	}

	return ""
}

func (c serviceCommand) signals() *ast.AssignStmt {
	if c.main == nil || c.main.Body == nil {
		return nil
	}

	for _, stmt := range c.main.Body.List {
		assign, ok := stmt.(*ast.AssignStmt)
		if !ok || assign.Tok != token.DEFINE || len(assign.Lhs) != 2 || len(assign.Rhs) != 1 {
			continue
		}

		call, ok := assign.Rhs[0].(*ast.CallExpr)
		if !ok || c.selector(call.Fun) != "os/signal.NotifyContext" {
			continue
		}

		has := func(name string) bool {
			return slices.ContainsFunc(call.Args, func(arg ast.Expr) bool { return c.selector(arg) == name })
		}
		if has("os.Interrupt") && has("syscall.SIGTERM") {
			return assign
		}
	}

	return nil
}

func (c serviceCommand) thin(signal *ast.AssignStmt, cli string) bool {
	body := c.main.Body.List
	stop, _ := signal.Lhs[1].(*ast.Ident)
	results := make(map[ast.Expr]ast.Expr)

	var run, exit *ast.CallExpr

	for node := range ast.Preorder(c.main.Body) {
		switch node := node.(type) {
		case *ast.AssignStmt:
			if node.Tok != token.DEFINE {
				return false
			}
			if len(node.Lhs) == 1 && len(node.Rhs) == 1 {
				results[node.Rhs[0]] = node.Lhs[0]
			}
		case *ast.CallExpr:
			name := c.selector(node.Fun)
			switch {
			case name == "os.Exit" && exit == nil:
				exit = node
			case strings.HasPrefix(name, cli+".") && run == nil:
				run = node
			case node == signal.Rhs[0]:
			case name == "context.Background", name == "os.Getenv", name == "os.LookupEnv", name == "os.Environ":
			default:
				if id, ok := node.Fun.(*ast.Ident); !ok || stop == nil || id.Name != stop.Name || len(node.Args) != 0 {
					return false
				}
			}
		case *ast.BlockStmt, *ast.ExprStmt, *ast.Ident, *ast.SelectorExpr, *ast.SliceExpr, *ast.BasicLit,
			*ast.CompositeLit, *ast.KeyValueExpr:
		default:
			return false
		}
	}

	last, ok := body[len(body)-1].(*ast.ExprStmt)
	if !ok || run == nil || exit == nil || last.X != exit || len(exit.Args) != 1 {
		return false
	}

	result, defined := results[run].(*ast.Ident)
	code, passed := exit.Args[0].(*ast.Ident)

	return exit.Args[0] == run || defined && passed && result.Name == code.Name
}

func commandRules(file *ast.File, binary, cli string) (bool, bool) {
	command := serviceCommand{imports: make(map[string]string)}
	onlyMain := true

	for _, decl := range file.Decls {
		if declaration, ok := decl.(*ast.GenDecl); ok && declaration.Tok == token.IMPORT {
			continue
		}
		if fn, ok := decl.(*ast.FuncDecl); ok && fn.Name.Name == "main" && fn.Recv == nil && command.main == nil {
			command.main = fn
		} else {
			onlyMain = false
		}
	}

	for _, imp := range file.Imports {
		pkg, _ := strconv.Unquote(imp.Path.Value)
		name := path.Base(pkg)

		if imp.Name != nil {
			name = imp.Name.Name
		}

		command.imports[name] = pkg
		onlyMain = onlyMain && (pkg == "context" || pkg == "os" || pkg == "os/signal" || pkg == "syscall" || pkg == cli)
	}

	signal := command.signals()
	doc := strings.HasPrefix(file.Doc.Text(), "Command "+binary+" ")

	return signal != nil, signal != nil && onlyMain && doc && command.thin(signal, cli)
}
