// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"fmt"
	"go/types"
	"iter"
	"os"
	"slices"
	"strings"

	"golang.org/x/tools/go/packages"
)

// APIDiffReport lists compatible additions and incompatible breaking changes.
type APIDiffReport struct {
	Compatible   []string `json:"compatible"`
	Incompatible []string `json:"incompatible"`
}

func runAPIDiff(baseDir, headDir string, out *os.File) error {
	report, err := apiDiff(baseDir, headDir)
	if err != nil {
		return err
	}

	return writeJSON(report, out)
}

func apiDiff(baseDir, headDir string) (APIDiffReport, error) {
	basePkgs, err := loadPackages(baseDir, packages.NeedName|packages.NeedTypes|packages.NeedModule)
	if err != nil {
		return APIDiffReport{}, err
	}

	headPkgs, err := loadPackages(headDir, packages.NeedName|packages.NeedTypes|packages.NeedModule)
	if err != nil {
		return APIDiffReport{}, err
	}

	baseByName := indexPackages(basePkgs)
	headByName := indexPackages(headPkgs)

	report := APIDiffReport{
		Compatible:   []string{},
		Incompatible: []string{},
	}

	for pkgName, oldPkg := range baseByName {
		newPkg, ok := headByName[pkgName]
		if !ok {
			report.Incompatible = append(report.Incompatible, fmt.Sprintf("package %s: removed", pkgLabel(pkgName)))

			continue
		}

		diffPackage(&report, pkgName, oldPkg.Types, newPkg.Types)
	}

	for pkgName, newPkg := range headByName {
		if _, ok := baseByName[pkgName]; !ok && hasExported(newPkg.Types.Scope()) {
			report.Compatible = append(report.Compatible, fmt.Sprintf("package %s: added", pkgLabel(pkgName)))
		}
	}

	slices.Sort(report.Compatible)
	slices.Sort(report.Incompatible)

	return report, nil
}

func indexPackages(loaded []*packages.Package) map[string]*packages.Package {
	indexed := make(map[string]*packages.Package, len(loaded))
	for _, pkg := range loaded {
		indexed[name(pkg)] = pkg
	}

	return indexed
}

func pkgLabel(pkgName string) string {
	if pkgName == "" {
		return "."
	}

	return pkgName
}

func hasExported(scope *types.Scope) bool {
	for _, sym := range scope.Names() {
		if scope.Lookup(sym).Exported() {
			return true
		}
	}

	return false
}

func diffPackage(report *APIDiffReport, pkgName string, oldPkg, newPkg *types.Package) {
	prefix := ""
	if pkgName != "" {
		prefix = pkgName + "."
	}

	oldScope, newScope := oldPkg.Scope(), newPkg.Scope()

	for _, sym := range oldScope.Names() {
		oldObj := oldScope.Lookup(sym)
		if !oldObj.Exported() {
			continue
		}

		newObj := newScope.Lookup(sym)
		if newObj == nil {
			report.Incompatible = append(report.Incompatible, fmt.Sprintf("%s%s: removed", prefix, sym))

			continue
		}

		diffObject(report, prefix+sym, oldObj, newObj)
	}

	for _, sym := range newScope.Names() {
		newObj := newScope.Lookup(sym)
		if newObj.Exported() && oldScope.Lookup(sym) == nil {
			report.Compatible = append(report.Compatible, fmt.Sprintf("%s: added", describeObject(prefix+sym, newObj)))
		}
	}
}

func describeObject(name string, obj types.Object) string {
	switch obj := obj.(type) {
	case *types.Func:
		return fmt.Sprintf("func %s%s", name, strings.TrimPrefix(typeKey(obj.Type()), "func"))
	case *types.TypeName:
		return "type " + name
	case *types.Const:
		return "const " + name
	case *types.Var:
		return "var " + name
	default:
		return name
	}
}

func diffObject(report *APIDiffReport, name string, oldObj, newObj types.Object) {
	switch oldObj := oldObj.(type) {
	case *types.Func, *types.Var:
		kind := "var"
		if _, isFn := oldObj.(*types.Func); isFn {
			kind = "func"
		}

		if typeKey(oldObj.Type()) != typeKey(newObj.Type()) {
			report.Incompatible = append(report.Incompatible,
				fmt.Sprintf("%s %s: changed from %s to %s", kind, name, typeKey(oldObj.Type()), typeKey(newObj.Type())))
		}
	case *types.Const:
		newConst, ok := newObj.(*types.Const)
		if !ok || typeKey(oldObj.Type()) != typeKey(newConst.Type()) ||
			oldObj.Val().ExactString() != newConst.Val().ExactString() {
			report.Incompatible = append(report.Incompatible, fmt.Sprintf("const %s: changed", name))
		}
	case *types.TypeName:
		newType, ok := newObj.(*types.TypeName)
		if !ok || oldObj.IsAlias() != newType.IsAlias() {
			report.Incompatible = append(report.Incompatible, fmt.Sprintf("type %s: kind changed", name))

			return
		}

		diffTypeName(report, name, oldObj, newType)
	}
}

func diffTypeName(report *APIDiffReport, name string, oldObj, newObj *types.TypeName) {
	oldUnder, newUnder := oldObj.Type().Underlying(), newObj.Type().Underlying()

	if oldIface, ok := oldUnder.(*types.Interface); ok {
		if newIface, isIface := newUnder.(*types.Interface); isIface {
			diffMap(report, "method", name, methodMap(oldIface.Methods()), methodMap(newIface.Methods()), true)

			return
		}

		report.Incompatible = append(report.Incompatible, fmt.Sprintf("type %s: kind changed", name))

		return
	}

	if oldStruct, ok := oldUnder.(*types.Struct); ok {
		if newStruct, isStruct := newUnder.(*types.Struct); isStruct {
			diffMap(report, "field", name, structFields(oldStruct), structFields(newStruct), false)
			diffNamedMethods(report, name, oldObj.Type(), newObj.Type())

			return
		}

		report.Incompatible = append(report.Incompatible, fmt.Sprintf("type %s: kind changed", name))

		return
	}

	if typeKey(oldUnder) != typeKey(newUnder) {
		report.Incompatible = append(report.Incompatible,
			fmt.Sprintf("type %s: changed from %s to %s", name, typeKey(oldUnder), typeKey(newUnder)))
	}

	diffNamedMethods(report, name, oldObj.Type(), newObj.Type())
}

func structFields(st *types.Struct) map[string]string {
	fields := make(map[string]string, st.NumFields())

	for field := range st.Fields() {
		if field.Exported() {
			fields[field.Name()] = typeKey(field.Type())
		}
	}

	return fields
}

func diffNamedMethods(report *APIDiffReport, name string, oldType, newType types.Type) {
	oldNamed, oldOK := oldType.(*types.Named)
	newNamed, newOK := newType.(*types.Named)

	if !oldOK || !newOK {
		return
	}

	diffMap(report, "method", name, methodMap(oldNamed.Methods()), methodMap(newNamed.Methods()), false)
}

func methodMap(methods iter.Seq[*types.Func]) map[string]string {
	result := map[string]string{}

	for method := range methods {
		if method.Exported() {
			result[method.Name()] = typeKey(method.Type())
		}
	}

	return result
}

func diffMap(
	report *APIDiffReport,
	kind, name string,
	oldItems, newItems map[string]string,
	incompatibleAddition bool,
) {
	for itemName, oldSig := range oldItems {
		newSig, ok := newItems[itemName]
		if !ok {
			report.Incompatible = append(report.Incompatible, fmt.Sprintf("%s %s.%s: removed", kind, name, itemName))
		} else if oldSig != newSig {
			report.Incompatible = append(report.Incompatible,
				fmt.Sprintf("%s %s.%s: changed from %s to %s", kind, name, itemName, oldSig, newSig))
		}
	}

	for itemName := range newItems {
		if _, ok := oldItems[itemName]; ok {
			continue
		}

		msg := fmt.Sprintf("%s %s.%s: added", kind, name, itemName)
		if incompatibleAddition {
			report.Incompatible = append(report.Incompatible, msg)
		} else {
			report.Compatible = append(report.Compatible, msg)
		}
	}
}

// typeKey formats a type without parameter names so renames do not look like signature changes.
func typeKey(typ types.Type) string {
	switch typ := typ.(type) {
	case *types.Basic:
		return typ.Name()
	case *types.Pointer:
		return "*" + typeKey(typ.Elem())
	case *types.Slice:
		return "[]" + typeKey(typ.Elem())
	case *types.Array:
		return fmt.Sprintf("[%d]%s", typ.Len(), typeKey(typ.Elem()))
	case *types.Map:
		return fmt.Sprintf("map[%s]%s", typeKey(typ.Key()), typeKey(typ.Elem()))
	case *types.Chan:
		return chanKey(typ)
	case *types.Signature:
		return signatureKey(typ)
	case *types.Named:
		obj := typ.Obj()
		if obj.Pkg() == nil {
			return obj.Name()
		}

		return obj.Pkg().Path() + "." + obj.Name()
	case *types.Alias:
		return typeKey(types.Unalias(typ))
	default:
		return typ.String()
	}
}

func chanKey(typ *types.Chan) string {
	switch typ.Dir() {
	case types.SendOnly:
		return "chan<- " + typeKey(typ.Elem())
	case types.RecvOnly:
		return "<-chan " + typeKey(typ.Elem())
	case types.SendRecv:
		return "chan " + typeKey(typ.Elem())
	default:
		return "chan " + typeKey(typ.Elem())
	}
}

func signatureKey(sig *types.Signature) string {
	params := tupleKey(sig.Params(), sig.Variadic())
	results := tupleKey(sig.Results(), false)

	switch sig.Results().Len() {
	case 0:
		return "func(" + params + ")"
	case 1:
		return "func(" + params + ") " + results
	default:
		return "func(" + params + ") (" + results + ")"
	}
}

func tupleKey(tuple *types.Tuple, variadic bool) string {
	parts := make([]string, tuple.Len())
	for index := range tuple.Len() {
		part := typeKey(tuple.At(index).Type())
		if variadic && index == tuple.Len()-1 {
			part = "..." + strings.TrimPrefix(part, "[]")
		}

		parts[index] = part
	}

	return strings.Join(parts, ", ")
}
