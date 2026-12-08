// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"fmt"
	"go/ast"
	"go/types"
	"slices"
	"strings"

	"golang.org/x/tools/go/packages"
)

const interfaceMethodLimit = 5

type typeDeclaration struct {
	pkg       *packages.Package
	named     *types.Named
	test      bool
	generated bool
}

func isTestBinary(pkg *packages.Package) bool {
	// The Go tool puts the synthetic test main in its cache without a .go suffix.
	return strings.HasSuffix(pkg.PkgPath, ".test") && !strings.HasSuffix(pkg.GoFiles[0], ".go")
}

func packageTypes(pkg *packages.Package) []typeDeclaration {
	generated := make(map[string]bool, len(pkg.Syntax))
	for _, file := range pkg.Syntax {
		generated[pkg.Fset.PositionFor(file.Pos(), false).Filename] = ast.IsGenerated(file)
	}

	scope := pkg.Types.Scope()

	var declarations []typeDeclaration

	for _, name := range scope.Names() {
		object, isType := scope.Lookup(name).(*types.TypeName)
		if !isType {
			continue
		}

		named, ok := object.Type().(*types.Named)
		if !ok || named.Obj() != object {
			continue
		}

		file := pkg.Fset.PositionFor(object.Pos(), false).Filename
		test := strings.HasSuffix(file, "_test.go")
		// A test variant includes the ordinary files, whose types were already collected.
		if test == (pkg.ForTest != "") {
			declarations = append(declarations, typeDeclaration{pkg, named, test, generated[file]})
		}
	}

	return declarations
}

func (decl typeDeclaration) label() string {
	path := strings.TrimPrefix(decl.pkg.PkgPath, decl.pkg.Module.Path+"/")
	if path == decl.pkg.Module.Path {
		path = decl.pkg.Name
	}

	return path + "." + decl.named.Obj().Name()
}

func (decl typeDeclaration) implements(owner typeDeclaration) bool {
	contract := owner.named.Underlying()
	pkg := decl.pkg

	if pkg.PkgPath != owner.pkg.PkgPath {
		pkg = pkg.Imports[owner.pkg.PkgPath]
	}

	// Test variants have their own type identities, including named method parameters.
	if pkg != nil && pkg.Types != owner.pkg.Types {
		contract = pkg.Types.Scope().Lookup(owner.named.Obj().Name()).Type().Underlying()
	}

	// The pointer method set also includes every value receiver method.
	return types.AssignableTo(types.NewPointer(decl.named), contract)
}

func checkInterfaces(loaded []*packages.Package) []string {
	var declarations []typeDeclaration

	for _, pkg := range loaded {
		if !isTestBinary(pkg) {
			declarations = append(declarations, packageTypes(pkg)...)
		}
	}

	var violations []string

	for _, owner := range declarations {
		contract, ok := owner.named.Underlying().(*types.Interface)
		if owner.test || !ok || !contract.IsMethodSet() || contract.NumMethods() == 0 {
			continue
		}

		if methods := contract.NumMethods(); methods > interfaceMethodLimit {
			violations = append(violations, fmt.Sprintf("%s has %d methods (limit %d)",
				owner.label(), methods, interfaceMethodLimit))
		}

		violations = append(violations, checkImplementations(owner, declarations)...)
	}

	slices.Sort(violations)

	return violations
}

func checkImplementations(owner typeDeclaration, declarations []typeDeclaration) []string {
	var violations []string

	providers := 0
	hasFake := false

	for _, decl := range declarations {
		if !decl.implements(owner) {
			continue
		}

		switch {
		case decl.generated:
			violations = append(violations, fmt.Sprintf("%s has a generated fake (%s)", owner.label(), decl.label()))
		case decl.test:
			hasFake = hasFake || decl.named.NumMethods() > 0
		default:
			providers++
		}
	}

	if providers == 1 && !hasFake {
		violations = append(violations, owner.label()+" requires a hand-written test double")
	}

	return violations
}
