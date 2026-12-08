// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"slices"
	"strings"
)

// goOutput runs the go command in dir with the workspace the report measures.
func goOutput(dir, workspace string, args ...string) (string, error) {
	//nolint:gosec // Only this package's fixed go subcommands are run.
	command := exec.CommandContext(context.Background(), "go", args...)
	command.Dir = dir

	var stderr bytes.Buffer

	command.Stderr = &stderr

	command.Env = append(os.Environ(), "GOWORK="+workspace)

	output, err := command.Output()
	if err != nil {
		return "", fmt.Errorf("go %s: %w: %s", strings.Join(args, " "), err, strings.TrimSpace(stderr.String()))
	}

	return string(output), nil
}

// addDependencies records the dependency counts and direct dependencies.
func addDependencies(report *Report, dir string) error {
	direct, transitive, err := dependencies(dir)
	if err != nil {
		return err
	}

	report.Dependencies = direct
	report.Totals["direct_dependencies"] = len(direct)
	report.Totals["transitive_dependencies"] = transitive

	return nil
}

// dependencies lists the external modules that the workspace's manifests
// require directly and counts the external modules that `go mod graph` reaches.
// Workspace modules and the synthetic go and toolchain entries are not counted.
func dependencies(dir string) ([]string, int, error) {
	dir, workspace, err := checkout(dir)
	if err != nil {
		return nil, 0, err
	}

	listing, err := goOutput(dir, workspace, "list", "-m", "-f", "{{.Path}} {{.GoMod}}")
	if err != nil {
		return nil, 0, err
	}

	own := map[string]bool{}
	manifests := []string{}

	for line := range strings.Lines(listing) {
		path, manifest, _ := strings.Cut(strings.TrimSpace(line), " ")
		own[path] = true

		manifests = append(manifests, manifest)
	}

	external := func(name string) bool {
		path, _, _ := strings.Cut(name, "@")

		return !own[path] && path != "go" && path != "toolchain"
	}

	direct := []string{}

	for _, manifest := range manifests {
		required, editErr := requirements(dir, workspace, manifest)
		if editErr != nil {
			return nil, 0, editErr
		}

		direct = append(direct, slices.DeleteFunc(required, func(path string) bool { return !external(path) })...)
	}

	slices.Sort(direct)

	transitive, err := reachableModules(dir, workspace, own, external)
	if err != nil {
		return nil, 0, err
	}

	return slices.Compact(direct), transitive, nil
}

// requirements reads the modules that a go.mod requires without "// indirect".
func requirements(dir, workspace, manifest string) ([]string, error) {
	text, err := goOutput(dir, workspace, "mod", "edit", "-json", manifest)
	if err != nil {
		return nil, err
	}

	//nolint:tagliatelle // go mod edit -json spells its keys in Pascal case.
	var parsed struct {
		Require []struct {
			Path     string `json:"Path"`
			Indirect bool   `json:"Indirect"`
		} `json:"Require"`
	}

	err = json.Unmarshal([]byte(text), &parsed)
	if err != nil {
		return nil, fmt.Errorf("read %s: %w", manifest, err)
	}

	var found []string

	for _, require := range parsed.Require {
		if !require.Indirect {
			found = append(found, require.Path)
		}
	}

	return found, nil
}

// reachableModules counts the external module paths that the workspace
// modules reach in `go mod graph`.
func reachableModules(dir, workspace string, own map[string]bool, external func(string) bool) (int, error) {
	graph, err := goOutput(dir, workspace, "mod", "graph")
	if err != nil {
		return 0, err
	}

	edges := graphEdges(graph)

	seen, found, pending := map[string]bool{}, map[string]bool{}, []string{}

	for parent := range edges {
		if path, _, _ := strings.Cut(parent, "@"); own[path] {
			pending = append(pending, parent)
		}
	}

	for len(pending) > 0 {
		last := len(pending) - 1
		current := pending[last]
		pending = pending[:last]

		for _, next := range edges[current] {
			if seen[next] {
				continue
			}

			seen[next] = true
			pending = append(pending, next)

			if external(next) {
				path, _, _ := strings.Cut(next, "@")
				found[path] = true
			}
		}
	}

	return len(found), nil
}

// graphEdges maps each module of `go mod graph` output to its requirements.
func graphEdges(graph string) map[string][]string {
	edges := map[string][]string{}

	for line := range strings.Lines(graph) {
		if parent, child, ok := strings.Cut(strings.TrimSpace(line), " "); ok {
			edges[parent] = append(edges[parent], child)
		}
	}

	return edges
}
