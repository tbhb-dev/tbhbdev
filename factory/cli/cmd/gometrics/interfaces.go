// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"fmt"
	"go/ast"
	"go/types"
	"sort"
	"strings"

	"golang.org/x/tools/go/packages"
)

const (
	interfaceMode = packages.NeedName | packages.NeedImports | packages.NeedDeps |
		packages.NeedSyntax | packages.NeedTypes | packages.NeedModule
	// maxInterfaceMethods is the most methods a consumer-owned interface has.
	maxInterfaceMethods = 5
)

// source is a loaded module. The production packages hold the non-test files.
// Every package, with the test variants of the packages, is where fakes live.
type source struct {
	generated       map[string]bool
	production, all []*packages.Package
}

// double records what implements an interface outside production code.
type double struct{ hand, generated bool }

// interfaceViolations lists the consumer-owned interfaces of the module in dir
// that break the rules: at most five methods, and a hand-written fake when one
// concrete type provides the interface. A generated fake is for a third-party
// interface only, so it fails here.
func interfaceViolations(dir string) ([]string, error) {
	src, err := loadSource(dir)
	if err != nil {
		return nil, err
	}

	var violations []string

	for _, pkg := range src.production {
		for _, obj := range typeNames(pkg) {
			iface := consumerInterface(obj)
			if iface == nil || src.generated[pkg.Fset.Position(obj.Pos()).Filename] {
				continue
			}

			found := src.violation(pkg, obj, iface)
			if found != "" {
				violations = append(violations, found)
			}
		}
	}

	sort.Strings(violations)

	return violations, nil
}

// loadSource reads the module in dir with its test variants and finds the
// generated files.
func loadSource(dir string) (source, error) {
	loaded, err := load(dir, interfaceMode, true)
	if err != nil {
		return source{}, err
	}

	src := source{generated: map[string]bool{}, production: nil, all: nil}

	for _, pkg := range loaded {
		if len(pkg.Errors) > 0 {
			return source{}, pkg.Errors[0]
		}

		for _, file := range pkg.Syntax {
			src.generated[pkg.Fset.Position(file.Pos()).Filename] = ast.IsGenerated(file)
		}

		switch {
		case strings.HasSuffix(pkg.ID, ".test"):
		case strings.Contains(pkg.ID, " ["):
			src.all = append(src.all, pkg)
		default:
			src.production = append(src.production, pkg)
		}
	}

	src.all = append(src.all, src.production...)

	return src, nil
}

// violation is the rule that the interface breaks, or empty.
func (src source) violation(pkg *packages.Package, obj *types.TypeName, iface *types.Interface) string {
	label := fmt.Sprintf("%s.%s", name(pkg), obj.Name())
	fake := src.doubles(pkg, obj.Name(), iface)

	switch {
	case iface.NumMethods() > maxInterfaceMethods:
		return fmt.Sprintf("%s has %d methods, at most %d", label, iface.NumMethods(), maxInterfaceMethods)
	case fake.generated:
		return label + " has a generated fake: generated fakes cover only third-party interfaces"
	case !fake.hand && src.implementers(obj, iface) == 1:
		return label + " has one implementation and no hand-written fake"
	}

	return ""
}

// typeNames lists the types that pkg declares in hand-written files and in
// generated files alike.
func typeNames(pkg *packages.Package) []*types.TypeName {
	var found []*types.TypeName

	for _, ident := range pkg.Types.Scope().Names() {
		obj, isType := pkg.Types.Scope().Lookup(ident).(*types.TypeName)
		if isType && !obj.IsAlias() {
			found = append(found, obj)
		}
	}

	return found
}

// consumerInterface is the method set of obj when it is an interface with
// methods, or nil.
func consumerInterface(obj *types.TypeName) *types.Interface {
	iface := interfaceOf(obj)
	if iface == nil || !iface.IsMethodSet() || iface.NumMethods() == 0 {
		return nil
	}

	return iface
}

// interfaceOf is the interface that obj declares, or nil.
func interfaceOf(obj types.Object) *types.Interface {
	iface, isInterface := obj.Type().Underlying().(*types.Interface)
	if !isInterface {
		return nil
	}

	return iface
}

// provides reports whether the named non-generic type, or a pointer to it,
// has all the methods of iface.
func provides(typ types.Type, iface *types.Interface) bool {
	named, isNamed := typ.(*types.Named)
	if !isNamed || named.TypeParams().Len() > 0 || types.IsInterface(typ) {
		return false
	}

	return types.Implements(typ, iface) || types.Implements(types.NewPointer(typ), iface)
}

// implementers counts the concrete types of hand-written production code that
// provide iface, other than the interface itself.
func (src source) implementers(owner *types.TypeName, iface *types.Interface) int {
	total := 0

	for _, pkg := range src.production {
		for _, obj := range typeNames(pkg) {
			if obj != owner && !src.generated[pkg.Fset.Position(obj.Pos()).Filename] &&
				provides(obj.Type(), iface) {
				total++
			}
		}
	}

	return total
}

// doubles looks for fakes of the interface in the test files and generated
// files of every package. Each package sees the interface through its own
// copy of the owner, which differs between a package and its test variant.
func (src source) doubles(owner *packages.Package, name string, fallback *types.Interface) double {
	var found double

	for _, pkg := range src.all {
		iface := fallback

		scope := ownerScope(pkg, owner)
		if scope != nil {
			iface = interfaceOf(scope.Lookup(name))
		}

		for _, obj := range typeNames(pkg) {
			file := pkg.Fset.Position(obj.Pos()).Filename

			switch {
			case !provides(obj.Type(), iface):
			case src.generated[file]:
				found.generated = true
			case strings.HasSuffix(file, "_test.go"):
				found.hand = true
			}
		}
	}

	return found
}

// ownerScope is the scope through which pkg sees the owner package, or nil
// when pkg neither is nor imports it.
func ownerScope(pkg, owner *packages.Package) *types.Scope {
	if pkg.PkgPath == owner.PkgPath {
		return pkg.Types.Scope()
	}

	if imported := pkg.Imports[owner.PkgPath]; imported != nil {
		return imported.Types.Scope()
	}

	return nil
}
