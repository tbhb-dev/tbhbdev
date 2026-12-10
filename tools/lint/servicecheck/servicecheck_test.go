// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"os"
	"strings"
	"testing"
	"testing/fstest"
)

func TestServiceFindings(t *testing.T) {
	t.Parallel()

	const mainFile, routesFile = "cmd/server/main.go", "internal/cli/cli.go"

	main, err := os.ReadFile("testdata/" + mainFile)
	if err != nil {
		t.Fatal(err)
	}

	routes, err := os.ReadFile("testdata/" + routesFile)
	if err != nil {
		t.Fatal(err)
	}

	for _, test := range []struct {
		name, module, old, replacement, want string
		invalidTree                          bool
	}{
		{name: "thin", module: "events"},
		{"logic in main", "events", "stop()", "if code != 0 { return }; stop()", "go-layout-005", false},
		{"wrong import", "events", "fixture/internal/cli", "other/internal/cli", "go-layout-005", false},
		{"invalid tree", "events", "", "", "go-layout-001 go-layout-003 go-layout-006", true},
		{"missing signals", "events", "syscall.SIGTERM", "syscall.SIGHUP", "go-layout-005 go-service-001", false},
		{"missing readiness", "events", "GET /readyz", "GET /", "go-service-003", false},
		{"readiness file exception", "agent-capacity", "GET /readyz", "GET /", "", false},
	} {
		t.Run(test.name, func(t *testing.T) {
			module := "factory/" + test.module
			tree := fstest.MapFS{
				"go.work":               {Data: []byte("go 1.27\n\nuse ./" + module + "\n")},
				module + "/go.mod":      {Data: []byte("module fixture\n")},
				module + "/README.md":   {},
				module + "/OWNERS":      {},
				module + "/" + mainFile: {Data: []byte(strings.Replace(string(main), test.old, test.replacement, 1))},
				module + "/cmd/server/main_internal_test.go": {Data: []byte("package main\n")},
				module + "/" + routesFile:                    {Data: []byte(strings.Replace(string(routes), test.old, test.replacement, 1))},
			}

			if test.invalidTree {
				delete(tree, "go.work")
				delete(tree, module+"/OWNERS")
				tree[module+"/outside/extra.go"] = &fstest.MapFile{Data: []byte("package extra")}
			}

			findings, err := serviceFindings(tree, module)
			if err != nil {
				t.Fatal(err)
			}

			var got []string

			for _, finding := range findings {
				id, _, _ := strings.Cut(finding, " ")
				got = append(got, id)
			}

			if strings.Join(got, " ") != test.want {
				t.Errorf("findings = %q, want rule IDs %q", findings, test.want)
			}
		})
	}
}
