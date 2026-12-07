// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"fmt"
	"os"
	"path/filepath"
	"slices"

	"golang.org/x/exp/apidiff"
	"golang.org/x/tools/go/packages"
)

const apidiffMode = packages.NeedName | packages.NeedTypes | packages.NeedImports |
	packages.NeedDeps | packages.NeedModule

// APIDiffModule holds breaking and compatible exported API changes for one module.
type APIDiffModule struct {
	Breaking  []string `json:"breaking"`
	Additions []string `json:"additions"`
}

// APIDiffReport holds exported API changes keyed by Go module path.
type APIDiffReport struct {
	Modules map[string]APIDiffModule `json:"modules"`
}

func diffAPIs(baseRoot, headRoot string) (APIDiffReport, error) {
	modules := []string{"factory/config", "factory/support"}
	report := APIDiffReport{Modules: map[string]APIDiffModule{}}

	for _, rel := range modules {
		baseDir, headDir := filepath.Join(baseRoot, rel), filepath.Join(headRoot, rel)

		present, err := bothExist(filepath.Join(baseDir, "go.mod"), filepath.Join(headDir, "go.mod"))
		if err != nil {
			return APIDiffReport{}, err
		}

		if !present {
			continue
		}

		modulePath, diff, err := diffModule(baseDir, headDir)
		if err != nil {
			return APIDiffReport{}, err
		}

		report.Modules[modulePath] = diff
	}

	return report, nil
}

func bothExist(first, second string) (bool, error) {
	for _, path := range []string{first, second} {
		_, err := os.Stat(filepath.Clean(path)) //nolint:gosec // paths are joined from CLI roots and fixed module names
		if err == nil {
			continue
		}

		if os.IsNotExist(err) {
			return false, nil
		}

		return false, fmt.Errorf("stat %s: %w", path, err)
	}

	return true, nil
}

func diffModule(baseDir, headDir string) (string, APIDiffModule, error) {
	basePkgs, modulePath, err := loadTypes(baseDir)
	if err != nil {
		return "", APIDiffModule{}, err
	}

	headPkgs, headModule, err := loadTypes(headDir)
	if err != nil {
		return "", APIDiffModule{}, err
	}

	if modulePath == "" {
		modulePath = headModule
	}

	diff := APIDiffModule{Breaking: []string{}, Additions: []string{}}
	paths := make([]string, 0, len(basePkgs))

	for path := range basePkgs {
		if _, found := headPkgs[path]; found {
			paths = append(paths, path)
		}
	}

	slices.Sort(paths)

	for _, path := range paths {
		changes := apidiff.Changes(basePkgs[path].Types, headPkgs[path].Types)
		for _, change := range changes.Changes {
			entry := fmt.Sprintf("%s: %s", path, change.Message)
			if !change.Compatible {
				diff.Breaking = append(diff.Breaking, entry)
			} else {
				diff.Additions = append(diff.Additions, entry)
			}
		}
	}

	return modulePath, diff, nil
}

func loadTypes(dir string) (map[string]*packages.Package, string, error) {
	loaded, err := loadPackages(dir, apidiffMode)
	if err != nil {
		return nil, "", err
	}

	byPath := make(map[string]*packages.Package, len(loaded))

	var modulePath string

	for _, pkg := range loaded {
		if len(pkg.Errors) > 0 {
			return nil, "", pkg.Errors[0]
		}

		if modulePath == "" && pkg.Module != nil {
			modulePath = pkg.Module.Path
		}

		byPath[pkg.PkgPath] = pkg
	}

	return byPath, modulePath, nil
}
