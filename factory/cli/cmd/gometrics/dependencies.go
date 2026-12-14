// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"maps"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
)

// goOutput runs a go command in dir with the workspace the report measures.
func goOutput(command *exec.Cmd, dir, workspace string) (string, error) {
	command.Dir = dir

	var stderr bytes.Buffer

	command.Stderr = &stderr

	command.Env = append(os.Environ(), "GOWORK="+workspace)

	output, err := command.Output()
	if err != nil {
		return "", fmt.Errorf("%s: %w: %s", strings.Join(command.Args, " "), err, strings.TrimSpace(stderr.String()))
	}

	return string(output), nil
}

// addDependencies records the external modules and their dependency counts.
func addDependencies(report *Report, dir string) error {
	dir, workspace, err := checkout(dir)
	if err != nil {
		return err
	}

	listing, err := goOutput(
		exec.CommandContext(context.Background(), "go", "list", "-m", "-f", "{{.Path}} {{.GoMod}}"), dir, workspace,
	)
	if err != nil {
		return err
	}

	own := map[string]bool{}
	manifests := []string{}

	for line := range strings.Lines(listing) {
		path, manifest, _ := strings.Cut(strings.TrimSpace(line), " ")
		own[path] = true

		manifests = append(manifests, manifest)
	}

	external := func(path string) bool {
		return !own[path] && path != "go" && path != "toolchain"
	}

	versions, err := directRequirements(workspace, manifests, external)
	if err != nil {
		return err
	}

	graph, err := goOutput(exec.CommandContext(context.Background(), "go", "mod", "graph"), dir, workspace)
	if err != nil {
		return err
	}

	recordDependencyGraph(report, graphEdges(graph), own, versions, external)

	return nil
}

// directRequirements groups the versions required by the workspace by module path.
func directRequirements(workspace string, manifests []string, external func(string) bool) (map[string][]string, error) {
	versions := map[string][]string{}

	for _, manifest := range manifests {
		required, err := requirements(workspace, manifest)
		if err != nil {
			return nil, err
		}

		for _, version := range required {
			path, _, _ := strings.Cut(version, "@")
			if external(path) {
				versions[path] = append(versions[path], version)
			}
		}
	}

	return versions, nil
}

// recordDependencyGraph measures reach from the workspace and from each direct requirement.
func recordDependencyGraph(
	report *Report,
	edges map[string][]string,
	own map[string]bool,
	versions map[string][]string,
	external func(string) bool,
) {
	var roots []string

	for parent := range edges {
		if path, _, _ := strings.Cut(parent, "@"); own[path] {
			roots = append(roots, parent)
		}
	}

	report.Dependencies = slices.AppendSeq(make([]string, 0, len(versions)), maps.Keys(versions))
	slices.Sort(report.Dependencies)
	report.Graph.Modules = dependencyPaths(edges, roots, external)
	report.Graph.Dependencies = make(map[string][]string, len(versions))

	for name, required := range versions {
		report.Graph.Dependencies[name] = dependencyPaths(edges, required, external)
	}

	report.Totals["direct_dependencies"] = len(report.Dependencies)
	report.Totals["transitive_dependencies"] = len(report.Graph.Modules)
}

// requirements reads the modules that a go.mod requires without "// indirect".
func requirements(workspace, manifest string) ([]string, error) {
	text, err := goOutput(
		exec.CommandContext(context.Background(), "go", "mod", "edit", "-json"), filepath.Dir(manifest), workspace,
	)
	if err != nil {
		return nil, err
	}

	// go mod edit -json spells its keys in Pascal case and omits Indirect unless it is true,
	// so the keys are read by name.
	var parsed map[string]any

	err = json.Unmarshal([]byte(text), &parsed)
	if err != nil {
		return nil, fmt.Errorf("read %s: %w", manifest, err)
	}

	var found []string

	if required, ok := parsed["Require"].([]any); ok {
		for _, item := range required {
			require, isObject := item.(map[string]any)
			path, named := require["Path"].(string)
			version, versioned := require["Version"].(string)
			_, indirect := require["Indirect"]

			if isObject && named && versioned && !indirect {
				found = append(found, path+"@"+version)
			}
		}
	}

	return found, nil
}

// dependencyPaths lists external module paths reachable from the given graph vertices.
func dependencyPaths(edges map[string][]string, roots []string, external func(string) bool) []string {
	found := map[string]bool{}

	for _, root := range roots {
		for _, next := range reachable(edges, root) {
			path, _, _ := strings.Cut(next, "@")
			if external(path) {
				found[path] = true
			}
		}
	}

	paths := slices.AppendSeq(make([]string, 0, len(found)), maps.Keys(found))
	slices.Sort(paths)

	return paths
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
