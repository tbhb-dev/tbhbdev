// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package envcheck reports environment variable reads outside the registry.
package envcheck

import (
	"go/ast"
	"go/constant"
	"go/types"
	"slices"
	"strings"

	"golang.org/x/tools/go/analysis"
	"golang.org/x/tools/go/analysis/passes/inspect"
	"golang.org/x/tools/go/ast/inspector"
)

// Analyzer checks that environment variable reads use registered keys outside domain packages.
var Analyzer = &analysis.Analyzer{
	Name:     "envcheck",
	Doc:      "reject environment reads outside the registry and in domain packages",
	Requires: []*analysis.Analyzer{inspect.Analyzer},
	Run:      run,
}

var registeredEnv = map[string]struct{}{
	"GH_CONFIG_DIR":          {},
	"GIT_COMMON_DIR":         {},
	"GIT_DIR":                {},
	"GIT_WORK_TREE":          {},
	"HOME":                   {},
	"PATH":                   {},
	"PGDATABASE":             {},
	"PGHOST":                 {},
	"PGPORT":                 {},
	"PGUSER":                 {},
	"TBHBDEV_CONFIG":         {},
	"TBHBDEV_GITHUB_TIMEOUT": {},
	"TBHBDEV_NO_USER_CONFIG": {},
	"TBHBDEV_RUN_LOG":        {},
	"TBHBDEV_RUN_STAMP_DIR":  {},
	"XDG_CACHE_HOME":         {},
	"XDG_CONFIG_DIRS":        {},
	"XDG_CONFIG_HOME":        {},
	"XDG_DATA_HOME":          {},
	"XDG_STATE_HOME":         {},
}

func run(pass *analysis.Pass) (any, error) {
	insp, ok := pass.ResultOf[inspect.Analyzer].(*inspector.Inspector)
	if !ok {
		return nil, nil
	}

	isDomain := slices.Contains(strings.Split(pass.Pkg.Path(), "/"), "domain")
	handled := make(map[ast.Expr]struct{})

	nodeFilter := []ast.Node{
		(*ast.CallExpr)(nil),
		(*ast.SelectorExpr)(nil),
		(*ast.Ident)(nil),
	}

	insp.Preorder(nodeFilter, func(n ast.Node) {
		switch node := n.(type) {
		case *ast.CallExpr:
			checkCall(pass, node, isDomain, handled)
		case *ast.SelectorExpr:
			if _, ok := handled[node]; ok {
				return
			}
			if name, ok := osEnvFunc(pass, node); ok {
				handled[node.Sel] = struct{}{}
				reportEscape(pass, node, name, isDomain)
			}
		case *ast.Ident:
			if _, ok := handled[node]; ok {
				return
			}
			if name, ok := osEnvFunc(pass, node); ok {
				reportEscape(pass, node, name, isDomain)
			}
		}
	})

	return nil, nil
}

func checkCall(pass *analysis.Pass, call *ast.CallExpr, isDomain bool, handled map[ast.Expr]struct{}) {
	fun := ast.Unparen(call.Fun)
	name, ok := osEnvFunc(pass, fun)
	if !ok {
		return
	}

	handled[fun] = struct{}{}
	if sel, isSel := fun.(*ast.SelectorExpr); isSel {
		handled[sel.Sel] = struct{}{}
	}

	if isDomain {
		pass.Reportf(call.Pos(), "environment read in domain package is forbidden")
		return
	}

	if name == "Environ" || name == "ExpandEnv" {
		pass.Reportf(call.Pos(), "bulk environment read os.%s is forbidden", name)
		return
	}

	if len(call.Args) != 1 {
		return
	}

	arg := call.Args[0]
	tv := pass.TypesInfo.Types[arg]
	if tv.Value == nil || tv.Value.Kind() != constant.String {
		pass.Reportf(arg.Pos(), "environment read requires a registered constant key")
		return
	}

	key := constant.StringVal(tv.Value)
	if _, registered := registeredEnv[key]; !registered {
		pass.Reportf(arg.Pos(), "unregistered environment variable %q", key)
	}
}

func reportEscape(pass *analysis.Pass, expr ast.Expr, name string, isDomain bool) {
	if isDomain {
		pass.Reportf(expr.Pos(), "environment read in domain package is forbidden")
		return
	}

	pass.Reportf(expr.Pos(), "function-value escape of os.%s is forbidden", name)
}

func osEnvFunc(pass *analysis.Pass, expr ast.Expr) (string, bool) {
	var id *ast.Ident
	switch node := expr.(type) {
	case *ast.Ident:
		id = node
	case *ast.SelectorExpr:
		id = node.Sel
	default:
		return "", false
	}

	fn, ok := pass.TypesInfo.Uses[id].(*types.Func)
	if !ok || fn.Pkg() == nil || fn.Pkg().Path() != "os" {
		return "", false
	}

	sig, ok := fn.Type().(*types.Signature)
	if !ok || sig.Recv() != nil {
		return "", false
	}

	switch fn.Name() {
	case "Getenv", "LookupEnv", "Environ", "ExpandEnv":
		return fn.Name(), true
	default:
		return "", false
	}
}
