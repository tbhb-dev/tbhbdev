// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package plan checks the references between plans and local issue notes.
package plan

import (
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"maps"
	"path"
	"slices"
	"strings"
)

const plansDir, issuesDir = "Plans", "Issues"

var (
	errUnplaced = errors.New("open issue is missing from every plan")
	errMissing  = errors.New("missing issue file")
)

// Check reports broken plan references and open issues without a plan.
// Each plan can reference issues by their slash-separated paths from the store root.
func Check(store fs.FS) error {
	plans, err := fs.ReadDir(store, plansDir)
	if err != nil && !errors.Is(err, fs.ErrNotExist) {
		return fmt.Errorf("list plans: %w", err)
	}

	placed := make(map[string]bool)

	var findings []error

	for _, file := range plans {
		name := file.Name()
		if !file.Type().IsRegular() || path.Ext(name) != ".json" || name == "plan.schema.json" {
			continue
		}

		findings = append(findings, checkPlan(store, path.Join(plansDir, name), placed)...)
	}

	err = fs.WalkDir(store, issuesDir, func(name string, entry fs.DirEntry, err error) error {
		switch {
		case errors.Is(err, fs.ErrNotExist) && name == issuesDir:
			return nil
		case err != nil:
			return err
		case !entry.Type().IsRegular(), path.Ext(name) != ".md", placed[name]:
			return nil
		}

		data, readErr := fs.ReadFile(store, name)
		if readErr != nil {
			return fmt.Errorf("read issue: %w", readErr)
		}

		if openIssue(string(data)) {
			findings = append(findings, fmt.Errorf("%s: %w", name, errUnplaced))
		}

		return nil
	})

	return errors.Join(append(findings, err)...)
}

func checkPlan(store fs.FS, file string, placed map[string]bool) []error {
	data, err := fs.ReadFile(store, file)
	if err != nil {
		return []error{fmt.Errorf("read plan: %w", err)}
	}

	var plan map[string]any

	decodeErr := json.Unmarshal(data, &plan)
	if decodeErr != nil {
		return []error{fmt.Errorf("%s: invalid plan JSON: %w", file, decodeErr)}
	}

	var findings []error

	for index, issue := range issuePaths(nil, plan) {
		number := index + 1

		info, statErr := fs.Stat(store, issue)
		switch {
		case errors.Is(statErr, fs.ErrNotExist), statErr == nil && !info.Mode().IsRegular():
			findings = append(findings, fmt.Errorf("%s: entry %d: %w %s", file, number, errMissing, issue))
		case statErr != nil:
			findings = append(findings, fmt.Errorf("%s: entry %d: %w", file, number, statErr))
		default:
			placed[issue] = true
		}
	}

	return findings
}

func issuePaths(paths []string, value any) []string {
	switch value := value.(type) {
	case string:
		if strings.HasPrefix(value, issuesDir+"/") && path.Ext(value) == ".md" && fs.ValidPath(value) {
			return append(paths, value)
		}
	case []any:
		for _, item := range value {
			paths = issuePaths(paths, item)
		}
	case map[string]any:
		for _, key := range slices.Sorted(maps.Keys(value)) {
			paths = issuePaths(paths, value[key])
		}
	}

	return paths
}

func openIssue(note string) bool {
	first, body, _ := strings.Cut(note, "\n")
	if strings.TrimSuffix(first, "\r") != "---" {
		return false
	}

	var state string

	for line := range strings.Lines(body) {
		if strings.TrimSpace(line) == "---" {
			return state == "open"
		}

		if value, ok := strings.CutPrefix(line, "state:"); ok {
			state = strings.Trim(strings.TrimSpace(value), `"'`)
		}
	}

	return false
}
