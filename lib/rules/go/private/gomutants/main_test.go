// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bufio"
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"strconv"
	"strings"
	"testing"

	"github.com/tbhb-dev/rules/go/private/scratch"
)

// TestMain doubles as gomutants and as the fake git. Invoked as git (the
// runner copies this binary in), it is the fake git. With
// FAKE_GOMUTANTS_RC set, it is a fake gomutants: --dry-run prints
// FAKE_GOMUTANTS_DRY; otherwise it writes FAKE_GOMUTANTS_JSON to --output
// and exits with FAKE_GOMUTANTS_RC. With --changed-since it first checks
// that the fake git answers with the slice's diff, and fails (exit 3)
// otherwise.
func TestMain(m *testing.M) {
	// scratch drops GO* variables; restore gobco's statistics for the stand-ins.
	// Each child needs its own file: gobco overwrites rather than merges counts.
	// Measurement combines these files with the parent's statistics by location.
	if stats := os.Getenv("FAKE_GOBCO_STATS"); stats != "" {
		_ = os.Setenv("GOBCO_STATS", stats+".child."+strconv.Itoa(os.Getpid()))
	}
	if strings.TrimSuffix(filepath.Base(os.Args[0]), ".exe") == "git" {
		os.Exit(fakeGit(os.Args[1:]))
	}
	if rc, ok := os.LookupEnv("FAKE_GOMUTANTS_RC"); ok {
		// scratch removes GOCOVERDIR; keep instrumented stand-ins quiet on failure.
		_ = os.Setenv("GOCOVERDIR", os.Getenv("FAKE_GOCOVERDIR"))
		os.Exit(fakeGomutants(rc))
	}
	// The action sets the timeout cap; the runner has no default.
	_ = os.Setenv(maxTimeoutEnv, "10")
	os.Exit(m.Run())
}

func fakeGomutants(rc string) int {
	args := os.Args[1:]
	has := func(flag string) bool {
		for _, a := range args {
			if a == flag {
				return true
			}
		}
		return false
	}
	proxy := os.Getenv("FAKE_GOMUTANTS_PROXY")
	if proxy == "" {
		proxy = "off"
	}
	if !has("--cache=off") || os.Getenv("GOPROXY") != proxy {
		return 3
	}
	if name := os.Getenv("FAKE_GOMUTANTS_DIRECTORY"); name != "" {
		if err := os.Mkdir(filepath.Join("..", name), 0o755); err != nil {
			return 3
		}
		if name == "report.json" {
			return 0
		}
	}
	if has("--dry-run") {
		if _, err := os.Stdout.WriteString(os.Getenv("FAKE_GOMUTANTS_DRY")); err != nil {
			return 3
		}
		if os.Getenv("FAKE_GOMUTANTS_DRY_RC") == "1" {
			return 1
		}
		return 0
	}
	if has("--changed-since") {
		out, err := exec.Command("git", "diff", "--merge-base", "base").Output()
		if err != nil || !strings.Contains(string(out), "@@ -5,4 +5,4 @@") {
			return 3
		}
		root, err := exec.Command("git", "rev-parse", "--show-toplevel").Output()
		if wd, _ := os.Getwd(); err != nil || strings.TrimSpace(string(root)) != wd {
			return 3
		}
	}
	for i, a := range args {
		if a == "--output" && i+1 < len(args) {
			if js, ok := os.LookupEnv("FAKE_GOMUTANTS_JSON"); ok {
				if err := os.WriteFile(args[i+1], []byte(js), 0o644); err != nil {
					return 3
				}
			}
		}
	}
	if rc == "0" {
		return 0
	}
	return 1
}

func write(t *testing.T, dir, name, content string) string {
	t.Helper()
	p := filepath.Join(dir, name)
	if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(p, []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}
	return p
}

const pkgSource = `package p

import "fmt"

// Pass reports whether score passes.
func Pass(score int) bool {
	return score >= 50
}

var limit = 3

func Double(n int) int {
	return n * 2
}

func Hello() { fmt.Println("hi") }
`

func unit(t *testing.T) (string, []scratch.Entry) {
	t.Helper()
	dir := t.TempDir()
	return dir, []scratch.Entry{
		{Role: scratch.RoleMut, Src: write(t, dir, "src/p/p.go", pkgSource), Rel: "p/p.go"},
		{Role: scratch.RoleTest, Src: write(t, dir, "src/p/p_test.go", "package p\n"), Rel: "p/p_test.go"},
		{Role: scratch.RoleDep, Src: write(t, dir, "src/q/q.go", "package q\n"), Rel: "q/q.go"},
		{Role: scratch.RoleData, Src: write(t, dir, "src/p/testdata/x", "x"), Rel: "p/testdata/x"},
		{Role: scratch.RoleMod, Src: write(t, dir, "src/go.mod", "module m\n"), Rel: "go.mod"},
	}
}

func TestMakeSlice(t *testing.T) {
	dir, entries := unit(t)
	for _, tc := range []struct {
		name, changes string
		want          slice
	}{
		{"no change set", "", fullSlice},
		{"nothing changed", `{"version":1,"files":{}}`, slice{Scope: "diff", Files: map[string][]span{}}},
		{
			"a line in a function widens to the function and its doc comment",
			`{"version":1,"files":{"mod/p/p.go":[[7,7]]}}`,
			slice{Scope: "diff", Files: map[string][]span{"p/p.go": {{5, 8}}}},
		},
		{
			"two functions",
			`{"version":1,"files":{"mod/p/p.go":[[13,13],[16,16]]}}`,
			slice{Scope: "diff", Files: map[string][]span{"p/p.go": {{12, 14}, {16, 16}}}},
		},
		{"a package-level var", `{"version":1,"files":{"mod/p/p.go":[[10,10]]}}`, fullSlice},
		{"the imports", `{"version":1,"files":{"mod/p/p.go":[[3,3]]}}`, fullSlice},
		{"a range past a function's end", `{"version":1,"files":{"mod/p/p.go":[[7,10]]}}`, fullSlice},
		{"an added source", `{"version":1,"files":{"mod/p/p.go":"added"}}`, fullSlice},
		{"a deleted source", `{"version":1,"files":{"mod/p/p.go":"deleted"}}`, fullSlice},
		{"a mode-only change", `{"version":1,"files":{"mod/p/p.go":[]}}`, fullSlice},
		{"a test", `{"version":1,"files":{"mod/p/p_test.go":[[1,1]]}}`, fullSlice},
		{"a dependency", `{"version":1,"files":{"mod/q/q.go":[[1,1]]}}`, fullSlice},
		{"data", `{"version":1,"files":{"mod/p/testdata/x":[[1,1]]}}`, fullSlice},
		{"go.mod", `{"version":1,"files":{"mod/go.mod":[[1,1]]}}`, fullSlice},
	} {
		t.Run(tc.name, func(t *testing.T) {
			changes := ""
			if tc.changes != "" {
				changes = write(t, dir, "changes.json", tc.changes)
			}
			got, err := makeSlice(changes, entries, "mod/")
			if err != nil {
				t.Fatal(err)
			}
			if !reflect.DeepEqual(got, tc.want) {
				t.Errorf("slice = %+v, want %+v", got, tc.want)
			}
		})
	}
}

func TestRepoRelative(t *testing.T) {
	if got := repoRelative("../repo"); got != "" {
		t.Errorf("repoRelative(%q) = %q, want empty string", "../repo", got)
	}
}

// A sibling module's file is placed at ../lib/... in the scratch module, but
// quality's change set keys it by its repository path.
func TestMakeSliceSibling(t *testing.T) {
	dir := t.TempDir()
	entries := []scratch.Entry{
		{Role: scratch.RoleMut, Src: write(t, dir, "src/label.go", pkgSource), Rel: "label/label.go"},
		{Role: scratch.RoleMod, Src: write(t, dir, "src/lib.go", "package lib\n"), Rel: "../lib/lib.go"},
		{Role: scratch.RoleMod, Src: write(t, dir, "src/lib.mod", "module lib\n"), Rel: "../lib/go.mod"},
	}
	for name, prefix := range map[string]string{
		"standalone":          "tests/siblings/app/",
		"external repository": "../+_repo_rules+tbhb_rules_go/tests/siblings/app/",
	} {
		for _, file := range []string{"lib/lib.go", "lib/go.mod"} {
			changes := write(t, dir, "c.json", `{"version":1,"files":{"tests/siblings/`+file+`":[[1,1]]}}`)
			got, err := makeSlice(changes, entries, prefix)
			if err != nil {
				t.Fatalf("%s %s: %v", name, file, err)
			}
			if !reflect.DeepEqual(got, fullSlice) {
				t.Errorf("%s %s: slice = %+v, want full", name, file, got)
			}
		}
	}
}

func TestMakeSliceRejects(t *testing.T) {
	dir, entries := unit(t)
	for name, changes := range map[string]string{
		"another version":     `{"version":2,"files":{}}`,
		"no files":            `{"version":1}`,
		"not JSON":            `{`,
		"another file":        `{"version":1,"files":{"mod/r/r.go":[[1,1]]}}`,
		"an unknown change":   `{"version":1,"files":{"mod/p/p.go":"renamed"}}`,
		"a non-string change": `{"version":1,"files":{"mod/p/p.go":42}}`,
	} {
		if _, err := makeSlice(write(t, dir, "c.json", changes), entries, "mod/"); err == nil {
			t.Errorf("%s: no error", name)
		}
	}
}

const dryRun = `gomutants v0.7.2
Discovering mutants... 4 found (1 not covered, 3 to test)
[PENDING] p/p.go:7:15  >= → >  (CONDITIONALS_BOUNDARY)
[PENDING] p/p.go:12:24  {
	return n * 2
} → {}  (BRANCH_FUNC)
[NOT COVERED] p/p.go:13:11  * → /  (ARITHMETIC_BASE)
[PENDING] p/p.go:7:15  >= → <  (CONDITIONALS_NEGATION)
`

func TestParseDryRun(t *testing.T) {
	got, err := parseDryRun(dryRun)
	if err != nil {
		t.Fatal(err)
	}
	want := []mutantKey{
		{"p/p.go", 7, 15, "CONDITIONALS_BOUNDARY"},
		{"p/p.go", 12, 24, "BRANCH_FUNC"},
		{"p/p.go", 13, 11, "ARITHMETIC_BASE"},
		{"p/p.go", 7, 15, "CONDITIONALS_NEGATION"},
	}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("got %v, want %v", got, want)
	}
}

func TestInPackage(t *testing.T) {
	keys := []mutantKey{{"p.go", 1, 1, "X"}}
	inPackage(keys, "a/p")
	if keys[0].file != "a/p/p.go" {
		t.Errorf("file = %s", keys[0].file)
	}
	inPackage(keys, ".")
	if keys[0].file != "a/p/p.go" {
		t.Errorf("in the module root: file = %s", keys[0].file)
	}
}

func TestParseDryRunRejects(t *testing.T) {
	for name, out := range map[string]string{
		"a record that never ends": "Discovering mutants... 1 found\n[PENDING] p/p.go:1:1  {\n",
		"a count that differs":     "Discovering mutants... 2 found\n[PENDING] p/p.go:1:1  a → b  (X)\n",
		"no count":                 "[PENDING] p/p.go:1:1  a → b  (X)\n",
	} {
		if _, err := parseDryRun(out); err == nil {
			t.Errorf("%s: no error", name)
		}
	}
}

const reportJSON = `{"mutants_suppressed":1,"files":[{"file_name":"p.go","mutations":[
	{"id":"p/p.go:Pass:CONDITIONALS_BOUNDARY#1","type":"CONDITIONALS_BOUNDARY","status":"LIVED","line":7,"column":15},
	{"id":"p/p.go:Pass:CONDITIONALS_NEGATION#1","type":"CONDITIONALS_NEGATION","status":"KILLED","line":7,"column":15},
	{"id":"p/p.go:Double:ARITHMETIC_BASE#1","type":"ARITHMETIC_BASE","status":"NOT VIABLE","line":13,"column":11},
	{"id":"p/p.go:Double:RETURN_ZERO#1","type":"RETURN_ZERO","status":"NOT COVERED","line":13,"column":9},
	{"id":"p/p.go:Double:X#1","type":"X","status":"TIMED OUT","line":13,"column":9},
	{"id":"p/p.go:Double:Y#1","type":"Y","status":"INFRA ERROR","line":13,"column":9},
	{"id":"p/p.go:Double:Z#1","type":"Z","status":"EQUIVALENT","line":13,"column":9}
]}]}`

func TestRead(t *testing.T) {
	r := result{scope: "full"}
	if err := r.read([]byte(reportJSON), "mod/"); err != nil {
		t.Fatal(err)
	}
	want := `total=8
killed=1
lived=1
not_covered=1
timeout=1
errored=1
skipped=3
interrupted=0
scope=full
mutant.equivalent=mod/p/p.go:13:9 Z (p/p.go:Double:Z#1)
mutant.infra_error=mod/p/p.go:13:9 Y (p/p.go:Double:Y#1)
mutant.lived=mod/p/p.go:7:15 CONDITIONALS_BOUNDARY (p/p.go:Pass:CONDITIONALS_BOUNDARY#1)
mutant.not_covered=mod/p/p.go:13:9 RETURN_ZERO (p/p.go:Double:RETURN_ZERO#1)
mutant.not_viable=mod/p/p.go:13:11 ARITHMETIC_BASE (p/p.go:Double:ARITHMETIC_BASE#1)
mutant.timed_out=mod/p/p.go:13:9 X (p/p.go:Double:X#1)
`
	if got := r.format(); got != want {
		t.Errorf("report:\n%s\nwant:\n%s", got, want)
	}
	if got := strings.Join(r.unstable(100), ","); got != "errored" {
		t.Errorf("unstable = %s", got)
	}
	if err := (&result{}).read([]byte(`{"files":[{"mutations":[{"status":"ODD"}]}]}`), ""); err == nil {
		t.Error("no error for an unknown status")
	}
}

func TestCrossCheck(t *testing.T) {
	listed := []mutantKey{
		{"p/p.go", 7, 15, "CONDITIONALS_BOUNDARY"},
		{"p/p.go", 7, 15, "CONDITIONALS_NEGATION"},
		{"p/p.go", 13, 11, "ARITHMETIC_BASE"},
	}
	s := slice{Scope: "diff", Files: map[string][]span{"p/p.go": {{5, 8}}}}
	matching := `{"files":[{"mutations":[
		{"id":"p/p.go:Pass:CONDITIONALS_BOUNDARY#1","type":"CONDITIONALS_BOUNDARY","status":"KILLED","line":7,"column":15},
		{"id":"p/p.go:Pass:CONDITIONALS_NEGATION#1","type":"CONDITIONALS_NEGATION","status":"KILLED","line":7,"column":15}]}]}`
	r := result{scope: "diff"}
	r.crossCheck(listed, s, []byte(matching), "")
	if r.selected != 2 || len(r.mutants) != 0 {
		t.Errorf("matching: selected %d, mutants %v", r.selected, r.mutants)
	}

	// One selected mutant missing, one unselected reported.
	off := `{"files":[{"mutations":[
		{"id":"p/p.go:Pass:CONDITIONALS_BOUNDARY#1","type":"CONDITIONALS_BOUNDARY","status":"KILLED","line":7,"column":15},
		{"id":"p/p.go:Double:ARITHMETIC_BASE#1","type":"ARITHMETIC_BASE","status":"KILLED","line":13,"column":11}]}]}`
	r = result{scope: "diff"}
	r.crossCheck(listed, s, []byte(off), "m/")
	want := []string{
		"mutant.unmapped=m/p/p.go:13:11 ARITHMETIC_BASE (reported, not selected)",
		"mutant.unmapped=m/p/p.go:7:15 CONDITIONALS_NEGATION (selected, not reported)",
	}
	if !reflect.DeepEqual(r.mutants, want) {
		t.Errorf("mutants = %v, want %v", r.mutants, want)
	}
}

// runFake runs the run mode against the fake gomutants.
// unsetenv unsets key for the rest of the test and restores it after.
func unsetenv(t *testing.T, key string) {
	t.Helper()
	old, ok := os.LookupEnv(key)
	if err := os.Unsetenv(key); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if ok {
			_ = os.Setenv(key, old)
		}
	})
}

func runFake(t *testing.T, changes, rc string, js *string) (int, string) {
	t.Helper()
	dir := t.TempDir()
	src := write(t, dir, "src/p.go", pkgSource)
	manifest := write(t, dir, "manifest", scratch.RoleMut+"\t"+src+"\tp/p.go\n")
	self, err := os.Executable()
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("FAKE_GOMUTANTS_RC", rc)
	t.Setenv("FAKE_GOBCO_STATS", os.Getenv("GOBCO_STATS"))
	t.Setenv("FAKE_GOMUTANTS_DRY", "Discovering mutants... 1 found\n[PENDING] p.go:7:15  >= → >  (CONDITIONALS_BOUNDARY)\n")
	if js != nil {
		t.Setenv("FAKE_GOMUTANTS_JSON", *js)
	}
	t.Setenv("GOPROXY", "https://proxy.golang.org") // the runner must not pass it on
	// The stand-in is this test binary, which rules_go wraps in a second
	// process when XML_OUTPUT_FILE is set and GO_TEST_WRAP, which the runner
	// drops with the other GO variables, is not. On Windows that wrapper
	// starts the test from the temp directory and changes into the runfiles,
	// so the stand-in would not run in the directory the runner chose.
	unsetenv(t, "XML_OUTPUT_FILE")
	report := filepath.Join(dir, "report")
	args := []string{
		"-gomutants", self,
		"-go", filepath.Join(dir, "sdk", "bin", "go"),
		"-manifest", manifest,
		"-pkg", "p",
		"-report", report,
		"-log", filepath.Join(dir, "log"),
	}
	if changes != "" {
		args = append(args, "-changes", write(t, dir, "changes.json", changes))
	}
	code := runMain(args)
	data, err := os.ReadFile(report)
	if err != nil {
		t.Fatalf("no report (exit %d): %v", code, err)
	}
	return code, string(data)
}

const oneLived = `{"files":[{"mutations":[{"id":"p/p.go:Pass:CONDITIONALS_BOUNDARY#1","type":"CONDITIONALS_BOUNDARY","status":"LIVED","line":7,"column":15}]}]}`

func TestRunFull(t *testing.T) {
	js := oneLived
	code, report := runFake(t, "", "0", &js)
	if code != 0 || !strings.Contains(report, "lived=1\n") || !strings.Contains(report, "scope=full\n") || strings.Contains(report, "selected=") {
		t.Errorf("exit %d, report:\n%s", code, report)
	}
}

func TestRunDiff(t *testing.T) {
	js := oneLived
	code, report := runFake(t, `{"version":1,"files":{"p/p.go":[[7,7]]}}`, "0", &js)
	for _, want := range []string{"total=1\n", "lived=1\n", "scope=diff\n", "selected=1\n", "changed_units=1\n"} {
		if !strings.Contains(report, want) {
			t.Errorf("report lacks %q (exit %d):\n%s", want, code, report)
		}
	}
	if strings.Contains(report, "unmapped") {
		t.Errorf("unmapped mutant:\n%s", report)
	}
}

func TestRunDiffNothingSelected(t *testing.T) {
	// FAKE_GOMUTANTS_RC=1 would interrupt the run: it must not run at all.
	code, report := runFake(t, `{"version":1,"files":{}}`, "1", nil)
	if code != 0 || !strings.HasPrefix(report, "total=0\n") || !strings.Contains(report, "selected=0\nchanged_units=0\n") {
		t.Errorf("exit %d, report:\n%s", code, report)
	}
}

func TestRunFailedIsInterruptedAndNotCached(t *testing.T) {
	code, report := runFake(t, "", "1", nil)
	if code != 1 || !strings.Contains(report, "interrupted=1\n") {
		t.Errorf("exit %d, report:\n%s", code, report)
	}
}

func TestRunNoReportIsInterrupted(t *testing.T) {
	code, report := runFake(t, "", "0", nil)
	if code != 1 || !strings.Contains(report, "interrupted=1\n") {
		t.Errorf("exit %d, report:\n%s", code, report)
	}
}

func TestRunUnstable(t *testing.T) {
	for _, tc := range []struct {
		name, rc, js, reason, mutants string
	}{
		{
			"errored", "0", `{"files":[{"file_name":"p.go","mutations":[
				{"id":"p/p.go:Pass:Z#1","type":"Z","status":"INFRA ERROR","line":7,"column":15},
				{"id":"p/p.go:Double:A#1","type":"A","status":"INFRA ERROR","line":13,"column":9},
				{"id":"p/p.go:Pass:K#1","type":"K","status":"KILLED","line":7,"column":15}
			]}]}`, "errored",
			"mutant.infra_error=p/p.go:13:9 A (p/p.go:Double:A#1)\n" +
				"mutant.infra_error=p/p.go:7:15 Z (p/p.go:Pass:Z#1)\n",
		},
		{
			"one errored", "0", `{"files":[{"file_name":"p.go","mutations":[
				{"id":"p/p.go:Pass:Z#1","type":"Z","status":"INFRA ERROR","line":7,"column":15}
			]}]}`, "errored",
			"mutant.infra_error=p/p.go:7:15 Z (p/p.go:Pass:Z#1)\n",
		},
		{"no report", "0", "", "interrupted", ""},
		{"run failed", "1", "", "interrupted", ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			stderr := write(t, t.TempDir(), "stderr", "")
			f, err := os.OpenFile(stderr, os.O_WRONLY, 0)
			if err != nil {
				t.Fatal(err)
			}
			old := os.Stderr
			os.Stderr = f
			t.Cleanup(func() {
				os.Stderr = old
				_ = f.Close()
			})
			var js *string
			if tc.js != "" {
				js = &tc.js
			}
			code, report := runFake(t, "", tc.rc, js)
			data, err := os.ReadFile(stderr)
			if err != nil {
				t.Fatal(err)
			}
			if code != 1 || !strings.HasPrefix(string(data), "gomutants: not cacheable: "+tc.reason+"\n$ gomutants ") {
				t.Errorf("exit %d, stderr:\n%s", code, data)
			}
			_, list, found := strings.Cut(string(data), "mutants not killed:\n")
			if found != (tc.mutants != "") || list != tc.mutants {
				t.Errorf("stderr:\n%s\nwant mutants:\n%s", data, tc.mutants)
			}
			_, mutants, _ := strings.Cut(report, "mutant.")
			if mutants != strings.TrimPrefix(tc.mutants, "mutant.") {
				t.Errorf("report:\n%s\nwant mutants:\n%s", report, tc.mutants)
			}
		})
	}
}

// manyMutants is a report of n mutants, the first timedOut of them TIMED OUT
// and the rest KILLED.
func manyMutants(n, timedOut int) string {
	var mutations []string
	for i := 1; i <= n; i++ {
		status := "KILLED"
		if i <= timedOut {
			status = "TIMED OUT"
		}
		mutations = append(mutations, fmt.Sprintf(`{"id":"p/p.go:Pass:CONDITIONALS_BOUNDARY#%d","type":"CONDITIONALS_BOUNDARY","status":%q,"line":7,"column":15}`, i, status))
	}
	return `{"files":[{"mutations":[` + strings.Join(mutations, ",") + `]}]}`
}

// A timeout counts as killed only up to the cap: the action exits 0 within it,
// and above it exits 1 after writing the report, so Bazel never caches a
// starved run (a rerun replays a cached report, not a fresh one).
func TestRunTimeoutCap(t *testing.T) {
	for _, tc := range []struct {
		name            string
		cap             string
		total, timedOut int
		code            int
	}{
		{"below the cap", "10", 20, 1, 0},
		{"at the cap", "10", 10, 1, 0},
		{"above the cap", "10", 10, 2, 1},
		{"every mutant at a cap of 100", "100", 1, 1, 0},
		{"one timeout at a cap of 0", "0", 1, 1, 1},
		{"none at a cap of 0", "0", 1, 0, 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Setenv(maxTimeoutEnv, tc.cap)
			js := manyMutants(tc.total, tc.timedOut)
			code, report := runFake(t, "", "0", &js)
			want := fmt.Sprintf("total=%d\nkilled=%d\nlived=0\nnot_covered=0\ntimeout=%d\n", tc.total, tc.total-tc.timedOut, tc.timedOut)
			if code != tc.code || !strings.HasPrefix(report, want) {
				t.Errorf("exit %d, want %d, report:\n%s", code, tc.code, report)
			}
		})
	}
}

func TestRunTimeoutListsTheMutants(t *testing.T) {
	t.Setenv(maxTimeoutEnv, "0")
	js := strings.Replace(oneLived, "LIVED", "TIMED OUT", 1)
	code, report := captureStderr(t, func() int { c, _ := runFake(t, "", "0", &js); return c })
	want := "gomutants: not cacheable: 1 timeouts of 1, above 0%\n"
	if code != 1 || !strings.HasPrefix(report, want) || !strings.Contains(report, "mutant.timed_out=p/p.go:7:15 CONDITIONALS_BOUNDARY (p/p.go:Pass:CONDITIONALS_BOUNDARY#1)\n") {
		t.Errorf("exit %d, stderr:\n%s", code, report)
	}
}

func TestUnstableTimeoutCap(t *testing.T) {
	for _, tc := range []struct {
		total, timeout, cap int
		want                string
	}{
		{100, 5, 10, ""},
		{100, 10, 10, ""},
		{100, 11, 10, "11 timeouts of 100, above 10%"},
		{1000, 100, 10, ""},
		{1000, 101, 10, "101 timeouts of 1000, above 10%"},
		{0, 0, 10, ""},
		{0, 1, 10, "1 timeouts of 0, above 10%"},
		{100, 0, 0, ""},
		{100, 1, 0, "1 timeouts of 100, above 0%"},
		{4, 4, 100, ""},
	} {
		got := strings.Join(result{total: tc.total, timeout: tc.timeout}.unstable(tc.cap), ",")
		if got != tc.want {
			t.Errorf("%d of %d at %d%%: %q, want %q", tc.timeout, tc.total, tc.cap, got, tc.want)
		}
	}
}

// A diff report must hold an outcome for every selected mutant: the gate
// rejects any other, so the runner must not let Bazel cache one.
func TestUnstableDiffSelection(t *testing.T) {
	unmapped := "mutant.unmapped=p/p.go:7:15 X (selected, not reported)"
	for _, tc := range []struct {
		name string
		r    result
		want string
	}{
		{"selected is total", result{scope: "diff", selected: 2, total: 2}, ""},
		{"selected above total", result{scope: "diff", selected: 2, total: 1}, "selected 2, total 1"},
		{"selected below total", result{scope: "diff", selected: 1, total: 2}, "selected 1, total 2"},
		{"nothing selected", result{scope: "diff"}, ""},
		{"full scope selects nothing", result{scope: "full", total: 3}, ""},
		{
			"unmapped pair",
			result{scope: "diff", selected: 1, total: 1, mutants: []string{
				unmapped, "mutant.unmapped=p/p.go:9:3 Y (reported, not selected)", "mutant.lived=p/p.go:1:1 Z (id)",
			}},
			"2 unmapped",
		},
		{
			"one unmapped",
			result{scope: "diff", selected: 1, total: 1, mutants: []string{unmapped}},
			"1 unmapped",
		},
		{
			"unmapped and selection",
			result{scope: "diff", selected: 1, total: 0, mutants: []string{unmapped}},
			"selected 1, total 0,1 unmapped",
		},
		{
			"other mutants only",
			result{scope: "diff", selected: 1, total: 1, lived: 1, mutants: []string{"mutant.lived=p/p.go:1:1 Z (id)"}},
			"",
		},
	} {
		if got := strings.Join(tc.r.unstable(10), ","); got != tc.want {
			t.Errorf("%s: unstable = %q, want %q", tc.name, got, tc.want)
		}
	}
}

// A selected mutant missing from a successful but empty report once left
// selected=1, total=0 and exit 0, which Bazel cached.
func TestRunDiffEmptyReportIsNotCached(t *testing.T) {
	js := `{"files":[]}`
	code, report := runFake(t, `{"version":1,"files":{"p/p.go":[[7,7]]}}`, "0", &js)
	if code != 1 {
		t.Errorf("exit %d, want 1; report:\n%s", code, report)
	}
	for _, want := range []string{"total=0\n", "selected=1\n", "mutant.unmapped=p/p.go:7:15 CONDITIONALS_BOUNDARY (selected, not reported)\n"} {
		if !strings.Contains(report, want) {
			t.Errorf("report lacks %q:\n%s", want, report)
		}
	}
}

func TestRunMainNeedsTheTimeoutCap(t *testing.T) {
	for _, value := range []string{"", "ten", "-1", "101", "1.5"} {
		t.Run(value, func(t *testing.T) {
			t.Setenv(maxTimeoutEnv, value)
			code, diagnostic := captureStderr(t, func() int { return runMain(runnerArgs(runnerConfig(t))) })
			want := "gomutants: MUTATION_MAX_TIMEOUT_PERCENT must be an integer from 0 to 100\n"
			if code != 2 || diagnostic != want {
				t.Fatalf("exit %d, stderr %q", code, diagnostic)
			}
		})
	}
}

func TestFakeGitRejectsOtherCommands(t *testing.T) {
	if fakeGit([]string{"log"}) == 0 {
		t.Error("git log answered")
	}
}

func TestSpanJSON(t *testing.T) {
	data, err := json.Marshal(span{2, 3})
	if err != nil || string(data) != "[2,3]" {
		t.Fatalf("span = %s, %v", data, err)
	}
}

func TestMakeSliceErrors(t *testing.T) {
	dir, entries := unit(t)
	missing := filepath.Join(dir, "missing")
	got, err := makeSlice(missing, entries, "mod/")
	if !errors.Is(err, os.ErrNotExist) || !reflect.DeepEqual(got, slice{}) {
		t.Fatalf("missing changes: %+v, %v", got, err)
	}
	name := write(t, dir, "changes.json", "{")
	got, err = makeSlice(name, entries, "mod/")
	var syntax *json.SyntaxError
	if !errors.As(err, &syntax) || !strings.HasPrefix(err.Error(), name+": ") || !reflect.DeepEqual(got, slice{}) {
		t.Fatalf("invalid changes: %+v, %v", got, err)
	}
	entries[0].Src = missing
	got, err = makeSlice(write(t, dir, "changes.json", `{"version":1,"files":{"mod/p/p.go":[[7,7]]}}`), entries, "mod/")
	if !errors.Is(err, os.ErrNotExist) || !reflect.DeepEqual(got, slice{}) {
		t.Fatalf("missing source: %+v, %v", got, err)
	}
}

func TestFuncSpans(t *testing.T) {
	name := write(t, t.TempDir(), "p.go", pkgSource)
	for _, tc := range []struct {
		name         string
		ranges, want []span
		ok           bool
	}{
		{"doc through end", []span{{5, 8}}, []span{{5, 8}}, true},
		{"signature", []span{{6, 6}}, []span{{5, 8}}, true},
		{"closing brace", []span{{8, 8}}, []span{{5, 8}}, true},
		{"before doc", []span{{4, 5}}, nil, false},
		{"past end", []span{{8, 9}}, nil, false},
		{"ordered and unique", []span{{16, 16}, {12, 14}, {5, 8}, {7, 7}}, []span{{5, 8}, {12, 14}, {16, 16}}, true},
		{"empty", nil, []span{}, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			got, ok, err := funcSpans(name, tc.ranges)
			if err != nil || ok != tc.ok || !reflect.DeepEqual(got, tc.want) {
				t.Fatalf("spans = %v, %v, %v; want %v, %v", got, ok, err, tc.want, tc.ok)
			}
		})
	}
}

func TestFuncSpansErrors(t *testing.T) {
	dir := t.TempDir()
	for _, name := range []string{filepath.Join(dir, "missing.go"), write(t, dir, "bad.go", "package p\nfunc (")} {
		got, ok, err := funcSpans(name, []span{{1, 1}})
		if err == nil || ok || got != nil {
			t.Errorf("%s: spans = %v, %v, %v", name, got, ok, err)
		}
	}
}

func TestParseDryRunDiagnostics(t *testing.T) {
	for _, tc := range []struct{ out, want string }{
		{"", "listed 0 mutants, announced -1"},
		{"Discovering mutants... 2 found\n[PENDING] p.go:2:3  {\n[PENDING] q.go:4:5  x → y (X)\n", "record for p.go:2:3 never ends"},
		{"Discovering mutants... 0 found\n[PENDING] p.go:2:3  {\n", "record for p.go:2:3 never ends"},
	} {
		keys, err := parseDryRun(tc.out)
		if err == nil || err.Error() != tc.want || keys != nil {
			t.Errorf("parse = %v, %v; want %s", keys, err, tc.want)
		}
	}
	keys, err := parseDryRun("banner (X)\nDiscovering mutants... 0 found\n")
	if err != nil || len(keys) != 0 {
		t.Fatalf("empty listing = %v, %v", keys, err)
	}
}

func TestParseDryRunLineLimit(t *testing.T) {
	// Scanner's limit includes the newline. Keep this independent of the
	// production constant so both sides of the exact limit are pinned.
	for _, size := range []int{(1 << 24) - 1, 1 << 24} {
		out := "Discovering mutants... 0 found\n" + strings.Repeat("x", size) + "\n"
		keys, err := parseDryRun(out)
		if size == (1<<24)-1 {
			if err != nil || len(keys) != 0 {
				t.Errorf("line of %d bytes: %v, %v", size, keys, err)
			}
		} else if !errors.Is(err, bufio.ErrTooLong) || keys != nil {
			t.Errorf("line of %d bytes: %v, %v", size, keys, err)
		}
	}
}

func TestReadMalformed(t *testing.T) {
	var r result
	var syntax *json.SyntaxError
	if err := r.read([]byte("{"), "mod/"); !errors.As(err, &syntax) || !reflect.DeepEqual(r, result{}) {
		t.Fatalf("malformed report: %+v, %v", r, err)
	}
}

func TestFormat(t *testing.T) {
	r := result{scope: "diff", total: 45, killed: 1, lived: 2, notCovered: 3, timeout: 4, errored: 5, skipped: 6, interrupted: 7, selected: 8, changedUnits: 9, mutants: []string{"z", "a", "z"}}
	want := "total=45\nkilled=1\nlived=2\nnot_covered=3\ntimeout=4\nerrored=5\nskipped=6\ninterrupted=7\nscope=diff\nselected=8\nchanged_units=9\na\nz\nz\n"
	if got := r.format(); got != want {
		t.Errorf("format = %q, want %q", got, want)
	}
	if !reflect.DeepEqual(r.mutants, []string{"z", "a", "z"}) {
		t.Errorf("format changed the input: %v", r.mutants)
	}
}

func TestCrossCheckBoundaries(t *testing.T) {
	for _, tc := range []struct{ line, selected int }{{4, 0}, {5, 1}, {8, 1}, {9, 0}, {12, 1}, {14, 1}, {15, 0}} {
		r := result{scope: "diff"}
		k := mutantKey{"p.go", tc.line, 3, "X"}
		s := slice{Files: map[string][]span{"p.go": {{5, 8}, {12, 14}}}}
		r.crossCheck([]mutantKey{k}, s, []byte(`{}`), "mod/")
		var want []string
		if tc.selected != 0 {
			want = []string{fmt.Sprintf("mutant.unmapped=mod/p.go:%d:3 X (selected, not reported)", tc.line)}
		}
		if r.selected != tc.selected || !reflect.DeepEqual(r.mutants, want) {
			t.Errorf("line %d: selected %d, mutants %v; want %d, %v", tc.line, r.selected, r.mutants, tc.selected, want)
		}
	}
}

func TestCrossCheckMultiplicity(t *testing.T) {
	k := mutantKey{"p.go", 5, 3, "X"}
	mutation := `{"id":"p.go:F:X#1","type":"X","line":5,"column":3}`
	for _, tc := range []struct{ listed, reported, suppressed int }{
		{0, 0, 0}, {0, 2, 0}, {1, 0, 0}, {2, 0, 0}, {2, 1, 0}, {1, 2, 0}, {2, 2, 3},
	} {
		listed := make([]mutantKey, tc.listed)
		for i := range listed {
			listed[i] = k
		}
		mutations := make([]string, tc.reported)
		for i := range mutations {
			mutations[i] = mutation
		}
		data := fmt.Sprintf(`{"mutants_suppressed":%d,"files":[{"mutations":[%s]}]}`, tc.suppressed, strings.Join(mutations, ","))
		s := slice{Files: map[string][]span{"p.go": {{5, 8}, {5, 8}}}}
		r := result{selected: 4}
		r.crossCheck(listed, s, []byte(data), "mod/")
		var want []string
		for range max(tc.listed-tc.reported, 0) {
			want = append(want, "mutant.unmapped=mod/p.go:5:3 X (selected, not reported)")
		}
		for range max(tc.reported-tc.listed, 0) {
			want = append(want, "mutant.unmapped=mod/p.go:5:3 X (reported, not selected)")
		}
		if r.selected != 4+tc.listed+tc.suppressed || !reflect.DeepEqual(r.mutants, want) {
			t.Errorf("%+v: selected %d, mutants %v; want %v", tc, r.selected, r.mutants, want)
		}
	}
}

// runnerConfig uses this test binary as the external tool, without Go's Bazel wrapper.
func runnerConfig(t *testing.T) runConfig {
	t.Helper()
	dir, entries := unit(t)
	var manifest strings.Builder
	for _, e := range entries {
		fmt.Fprintf(&manifest, "%s\t%s\t%s\n", e.Role, e.Src, e.Rel)
	}
	self, err := os.Executable()
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("FAKE_GOMUTANTS_RC", "0")
	t.Setenv("FAKE_GOMUTANTS_JSON", "{}")
	t.Setenv("FAKE_GOCOVERDIR", t.TempDir())
	t.Setenv("FAKE_GOBCO_STATS", os.Getenv("GOBCO_STATS"))
	t.Setenv("FAKE_GOMUTANTS_DRY", "Discovering mutants... 0 found\n")
	unsetenv(t, "XML_OUTPUT_FILE")
	return runConfig{
		gomutants: self, goBin: filepath.Join(dir, "sdk", "bin", "go"),
		manifest: write(t, dir, "manifest", manifest.String()), pkg: "p",
		report: filepath.Join(dir, "report"), log: filepath.Join(dir, "log"),
	}
}

func runnerArgs(c runConfig) []string {
	return []string{
		"-gomutants", c.gomutants, "-go", c.goBin,
		"-manifest", c.manifest, "-pkg", c.pkg, "-report", c.report, "-log", c.log,
	}
}

func captureStderr(t *testing.T, f func() int) (int, string) {
	t.Helper()
	file, err := os.CreateTemp(t.TempDir(), "stderr")
	if err != nil {
		t.Fatal(err)
	}
	old := os.Stderr
	os.Stderr = file
	defer func() { os.Stderr = old; _ = file.Close() }()
	code := f()
	data, err := os.ReadFile(file.Name())
	if err != nil {
		t.Fatal(err)
	}
	return code, string(data)
}

func TestRunMainArguments(t *testing.T) {
	c := runnerConfig(t)
	for i := 0; i < 12; i += 2 {
		args := runnerArgs(c)
		t.Run(args[i], func(t *testing.T) {
			args[i+1] = ""
			code, diagnostic := captureStderr(t, func() int { return runMain(args) })
			if code != 2 || diagnostic != "gomutants: -gomutants, -go, -manifest, -pkg, -report and -log are required\n" {
				t.Fatalf("exit %d, stderr %q", code, diagnostic)
			}
		})
	}
	code, diagnostic := captureStderr(t, func() int { return runMain([]string{"-workers=invalid"}) })
	want := "invalid value \"invalid\" for flag -workers: parse error\n" +
		"Usage of gomutants:\n" +
		"  -changes string\n" +
		"    \tthe unit's change set; a full run when empty\n" +
		"  -go string\n" +
		"    \tthe go command of the SDK to test with\n" +
		"  -gomutants string\n" +
		"    \tthe gomutants binary\n" +
		"  -log string\n" +
		"    \twhere gomutants' output goes\n" +
		"  -manifest string\n" +
		"    \tthe unit's manifest\n" +
		"  -pkg string\n" +
		"    \tthe unit's package directory, relative to the module\n" +
		"  -prefix string\n" +
		"    \tthe module directory, prefixed to the file names reported\n" +
		"  -proxy string\n" +
		"    \tGOPROXY directory with the module's dependencies; none when empty\n" +
		"  -report string\n" +
		"    \tthe report to write\n" +
		"  -workers int\n" +
		"    \tgomutants workers; its default when 0\n"
	if code != 2 || diagnostic != want {
		t.Fatalf("exit %d, stderr %q", code, diagnostic)
	}
}

func TestRunMainErrors(t *testing.T) {
	for _, stage := range []string{"run", "log", "report"} {
		t.Run(stage, func(t *testing.T) {
			c := runnerConfig(t)
			blocked := write(t, t.TempDir(), "file", "")
			var want error
			switch stage {
			case "run":
				c.manifest = filepath.Join(blocked, "manifest")
				_, want = os.ReadFile(c.manifest)
			case "log":
				c.log = filepath.Join(blocked, "log")
				want = os.WriteFile(c.log, nil, 0o644)
			case "report":
				c.report = filepath.Join(blocked, "report")
				want = os.WriteFile(c.report, nil, 0o644)
			}
			code, diagnostic := captureStderr(t, func() int { return runMain(runnerArgs(c)) })
			if code != 1 || diagnostic != fmt.Sprintf("gomutants: %v\n", want) {
				t.Fatalf("exit %d, stderr %q; want %v", code, diagnostic, want)
			}
			if stage != "report" {
				if _, err := os.Stat(c.report); !errors.Is(err, os.ErrNotExist) {
					t.Fatalf("report after %s error: %v", stage, err)
				}
			}
		})
	}
}

func TestRunSetupErrors(t *testing.T) {
	for _, stage := range []string{"manifest", "slice", "absolute", "scratch", "directory", "config", "fake git", "read report"} {
		t.Run(stage, func(t *testing.T) {
			c := runnerConfig(t)
			missing := filepath.Join(t.TempDir(), "missing")
			var want error
			var suffix string
			switch stage {
			case "manifest":
				c.manifest = missing
				_, want = os.ReadFile(missing)
			case "slice":
				c.changes = missing
				_, want = os.ReadFile(missing)
			case "absolute":
				want = errors.New("absolute path failed")
				old := runnerAbs
				runnerAbs = func(name string) (string, error) {
					if name != c.gomutants {
						t.Errorf("absolute path of %q", name)
					}
					return "", want
				}
				t.Cleanup(func() { runnerAbs = old })
			case "scratch":
				c.manifest = write(t, t.TempDir(), "manifest", "mut\t"+missing+"\tp.go\n")
				_, want = os.ReadFile(missing)
			case "directory", "config":
				// Manifest paths are relative to mod; place a blocker beside it.
				rel := "../bin"
				if stage == "config" {
					rel = "../gomutants.yml/child"
				}
				// The go.mod is there for the sibling check the blocker triggers.
				c.manifest = write(t, t.TempDir(), "manifest", "mod\t"+c.manifest+"\tgo.mod\ndata\t"+c.manifest+"\t"+rel+"\n")
				suffix = filepath.Base(filepath.Dir(rel))
				if stage == "directory" {
					suffix = "bin"
				}
			case "fake git":
				c.changes = write(t, t.TempDir(), "changes", `{"version":1,"files":{"p/p.go":[[7,7]]}}`)
				t.Setenv("FAKE_GOMUTANTS_DIRECTORY", "changes.diff")
				suffix = "changes.diff"
			case "read report":
				t.Setenv("FAKE_GOMUTANTS_DIRECTORY", "report.json")
				suffix = "report.json"
			}
			r, log, err := run(c)
			if want != nil {
				if err == nil || err.Error() != want.Error() {
					t.Fatalf("error = %v, want %v", err, want)
				}
			} else {
				var pe *os.PathError
				if !errors.As(err, &pe) || filepath.Base(pe.Path) != suffix {
					t.Fatalf("error = %v, want path ending in %s", err, suffix)
				}
				// Obtain the host's precise filesystem diagnostic for the same obstruction.
				dir := t.TempDir()
				var expected error
				if stage == "directory" {
					name := write(t, dir, suffix, "")
					expected = os.Mkdir(name, 0o755)
				} else {
					if e := os.Mkdir(filepath.Join(dir, suffix), 0o755); e != nil {
						t.Fatal(e)
					}
					if stage == "read report" {
						_, expected = os.ReadFile(filepath.Join(dir, suffix))
					} else {
						expected = os.WriteFile(filepath.Join(dir, suffix), nil, 0o644)
					}
				}
				var ep *os.PathError
				if !errors.As(expected, &ep) || pe.Op != ep.Op || pe.Err.Error() != ep.Err.Error() {
					t.Fatalf("error = %v, want operation/error from %v", err, expected)
				}
			}
			if !reflect.DeepEqual(r, result{}) || log != nil {
				t.Fatalf("error returned result %+v, log %q", r, log)
			}
		})
	}
}

func TestRunExecutionFailures(t *testing.T) {
	for _, stage := range []string{"dry execution", "dry parsing", "execution", "missing report", "report parsing"} {
		t.Run(stage, func(t *testing.T) {
			c := runnerConfig(t)
			want := ""
			scope := "full"
			switch stage {
			case "dry execution", "dry parsing":
				c.changes = write(t, t.TempDir(), "changes", `{"version":1,"files":{"p/p.go":[[7,7]]}}`)
				scope = "diff"
				if stage == "dry execution" {
					t.Setenv("FAKE_GOMUTANTS_DRY_RC", "1")
					want = "Discovering mutants... 0 found\ngomutants: dry run failed: exit status 1\n"
				} else {
					t.Setenv("FAKE_GOMUTANTS_DRY", "bad listing\n")
					want = "bad listing\ngomutants: unreadable dry run: listed 0 mutants, announced -1\n"
				}
			case "execution":
				t.Setenv("FAKE_GOMUTANTS_RC", "1")
				want = "gomutants: run failed: exit status 1\n"
			case "missing report":
				unsetenv(t, "FAKE_GOMUTANTS_JSON")
				want = "gomutants: no report\n"
			case "report parsing":
				t.Setenv("FAKE_GOMUTANTS_JSON", `{"mutants_suppressed":4,"files":[{"mutations":[{"status":"KILLED"},{"status":"UNKNOWN"}]}]}`)
				want = "gomutants: unreadable report: unknown mutant status \"UNKNOWN\"\n"
			}
			r, log, err := run(c)
			_, diagnostic, ok := strings.Cut(string(log), "\n")
			if err != nil || !reflect.DeepEqual(r, result{scope: scope, interrupted: 1}) || !ok || diagnostic != want {
				t.Fatalf("result %+v, log %q, error %v; want %q", r, log, err, want)
			}
		})
	}
}

func TestRunnerOptionsAndWrites(t *testing.T) {
	for _, workers := range []int{-1, 0, 1, 2} {
		t.Run(strconv.Itoa(workers), func(t *testing.T) {
			c := runnerConfig(t)
			c.pkg = "."
			c.prefix = "module/"
			c.changes = write(t, t.TempDir(), "changes", `{"version":1,"files":{"module/p/p.go":"added"}}`)
			args := append(runnerArgs(c), "-changes", c.changes, "-prefix", c.prefix, "-workers", strconv.Itoa(workers), "--", "--timeout-min=20s")
			if workers == 2 {
				proxy := t.TempDir()
				t.Setenv("FAKE_GOMUTANTS_PROXY", scratch.FileURL(proxy))
				args = append(args[:len(args)-2], "-proxy", proxy, "--", "--timeout-min=20s")
			}
			oldWrite, oldMkdir := runnerWriteFile, runnerMkdir
			var written []string
			runnerWriteFile = func(name string, data []byte, mode os.FileMode) error {
				if mode != 0o644 {
					t.Errorf("write %s mode = %o", name, mode)
				}
				written = append(written, filepath.Base(name))
				return oldWrite(name, data, mode)
			}
			made := false
			runnerMkdir = func(name string, mode os.FileMode) error {
				made = true
				if filepath.Base(name) != "bin" || mode != 0o755 {
					t.Errorf("mkdir %s mode = %o", name, mode)
				}
				return oldMkdir(name, mode)
			}
			t.Cleanup(func() { runnerWriteFile, runnerMkdir = oldWrite, oldMkdir })
			code, diagnostic := captureStderr(t, func() int { return runMain(args) })
			if code != 0 || diagnostic != "" || !made || !reflect.DeepEqual(written, []string{"gomutants.yml", "log", "report"}) {
				t.Fatalf("exit %d, stderr %q, mkdir %v, writes %v", code, diagnostic, made, written)
			}
			log, err := os.ReadFile(c.log)
			if err != nil {
				t.Fatal(err)
			}
			_, configAndRest, _ := strings.Cut(string(log), " --config ")
			config, _, _ := strings.Cut(configAndRest, " --")
			work := filepath.Dir(config)
			want := "$ gomutants --cache=off --config " + filepath.Join(work, "gomutants.yml")
			if workers > 0 {
				want += " --workers " + strconv.Itoa(workers)
			}
			want += " --timeout-min=20s --output " + filepath.Join(work, "report.json") + " .\n"
			if string(log) != want {
				t.Errorf("log = %q, want %q", log, want)
			}
			data, err := os.ReadFile(c.report)
			if err != nil || string(data) != (result{scope: "full"}).format() {
				t.Fatalf("report %q, %v", data, err)
			}
		})
	}
}

func TestRunNoChangeLog(t *testing.T) {
	c := runnerConfig(t)
	c.changes = write(t, t.TempDir(), "changes", `{"version":1,"files":{}}`)
	c.gomutants = filepath.Join(t.TempDir(), "missing")
	r, log, err := run(c)
	if err != nil || !reflect.DeepEqual(r, result{scope: "diff"}) || string(log) != "gomutants: no change reaches this package; nothing to mutate\n" {
		t.Fatalf("result %+v, log %q, error %v", r, log, err)
	}
}

func TestRunDiffInvocation(t *testing.T) {
	c := runnerConfig(t)
	c.changes = write(t, t.TempDir(), "changes", `{"version":1,"files":{"p/p.go":[[7,7]]}}`)
	listing := "Discovering mutants... 1 found\n[PENDING] p.go:7:15 >= -> > (CONDITIONALS_BOUNDARY)\n"
	t.Setenv("FAKE_GOMUTANTS_DRY", listing)
	t.Setenv("FAKE_GOMUTANTS_JSON", oneLived)
	r, log, err := run(c)
	want := result{
		scope: "diff", total: 1, lived: 1, selected: 1, changedUnits: 1,
		mutants: []string{"mutant.lived=p/p.go:7:15 CONDITIONALS_BOUNDARY (p/p.go:Pass:CONDITIONALS_BOUNDARY#1)"},
	}
	if err != nil || !reflect.DeepEqual(r, want) {
		t.Fatalf("result %+v, error %v; want %+v", r, err, want)
	}
	_, configAndRest, _ := strings.Cut(string(log), " --config ")
	config, _, _ := strings.Cut(configAndRest, " --")
	work := filepath.Dir(config)
	command := "$ gomutants --cache=off --config " + filepath.Join(work, "gomutants.yml")
	wantLog := command + " --dry-run ./p\n" + listing + command + " --changed-since base --output " + filepath.Join(work, "report.json") + " ./p\n"
	if string(log) != wantLog {
		t.Fatalf("log = %q, want %q", log, wantLog)
	}
}

func TestEntryPoint(t *testing.T) {
	c := runnerConfig(t)
	oldArgs, oldExit, oldOutput := os.Args, mainExit, fakeGitOutput
	t.Cleanup(func() { os.Args, mainExit, fakeGitOutput = oldArgs, oldExit, oldOutput })
	mainExit = func(code int) { panic(code) }
	for _, tc := range []struct {
		name            string
		args            []string
		code            int
		out, diagnostic string
	}{
		{"success", append([]string{"gomutants"}, runnerArgs(c)...), 0, "", ""},
		{"runner", []string{"gomutants"}, 2, "", "gomutants: -gomutants, -go, -manifest, -pkg, -report and -log are required\n"},
		{"git", []string{filepath.Join("bin", "git"), "rev-parse", "--show-toplevel"}, 0, "root\n", ""},
		{"git exe", []string{filepath.Join("bin", "git.exe"), "diff"}, 0, "patch", ""},
		{"git error", []string{"git", "log"}, 1, "", "fake git: unexpected command: git log\n"},
		{"similar name", []string{"git.exe.exe"}, 2, "", "gomutants: -gomutants, -go, -manifest, -pkg, -report and -log are required\n"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Setenv("GOMUTANTS_FAKE_GIT_ROOT", "root")
			t.Setenv("GOMUTANTS_FAKE_GIT_DIFF", write(t, t.TempDir(), "patch", "patch"))
			var output bytes.Buffer
			fakeGitOutput = &output
			os.Args = tc.args
			code, diagnostic := captureStderr(t, func() (code int) {
				defer func() { code = recover().(int) }()
				main()
				return -1
			})
			if code != tc.code || output.String() != tc.out || diagnostic != tc.diagnostic {
				t.Fatalf("exit %d, stdout %q, stderr %q", code, output.String(), diagnostic)
			}
		})
	}
}

func TestSetUpFakeGit(t *testing.T) {
	oldExecutable, oldGOOS, oldWrite := fakeGitExecutable, fakeGitGOOS, fakeGitWriteFile
	t.Cleanup(func() { fakeGitExecutable, fakeGitGOOS, fakeGitWriteFile = oldExecutable, oldGOOS, oldWrite })
	self := write(t, t.TempDir(), "self", "executable bytes")
	fakeGitExecutable = func() (string, error) { return self, nil }
	for _, goos := range []string{"linux", "windows"} {
		t.Run(goos, func(t *testing.T) {
			fakeGitGOOS = goos
			work := t.TempDir()
			if err := os.Mkdir(filepath.Join(work, "bin"), 0o755); err != nil {
				t.Fatal(err)
			}
			var writes []string
			fakeGitWriteFile = func(name string, data []byte, mode os.FileMode) error {
				writes = append(writes, fmt.Sprintf("%s %o", filepath.Base(name), mode))
				return os.WriteFile(name, data, mode)
			}
			s := slice{Scope: "diff", Files: map[string][]span{
				"z.go": {{7, 7}}, "a.go": {{2, 3}, {8, 8}},
			}}
			if err := setUpFakeGit(work, s); err != nil {
				t.Fatal(err)
			}
			want := "diff --git a/a.go b/a.go\n--- a/a.go\n+++ b/a.go\n@@ -2,2 +2,2 @@\n-\n-\n+\n+\n@@ -8,1 +8,1 @@\n-\n+\ndiff --git a/z.go b/z.go\n--- a/z.go\n+++ b/z.go\n@@ -7,1 +7,1 @@\n-\n+\n"
			data, err := os.ReadFile(filepath.Join(work, "changes.diff"))
			if err != nil || string(data) != want {
				t.Fatalf("diff %q, %v; want %q", data, err, want)
			}
			name := "git"
			if goos == "windows" {
				name += ".exe"
			}
			if want := []string{"changes.diff 644", name + " 755"}; !reflect.DeepEqual(writes, want) {
				t.Fatalf("writes %v; want %v", writes, want)
			}
			data, err = os.ReadFile(filepath.Join(work, "bin", name))
			if err != nil || string(data) != "executable bytes" {
				t.Fatalf("git %q, %v", data, err)
			}
		})
	}
}

func TestSetUpFakeGitErrors(t *testing.T) {
	old := fakeGitExecutable
	t.Cleanup(func() { fakeGitExecutable = old })
	want := errors.New("executable unavailable")
	fakeGitExecutable = func() (string, error) { return "", want }
	if err := setUpFakeGit(t.TempDir(), fullSlice); err != want {
		t.Fatalf("executable: %v", err)
	}
	missing := filepath.Join(t.TempDir(), "missing")
	fakeGitExecutable = func() (string, error) { return missing, nil }
	_, readErr := os.ReadFile(missing)
	if err := setUpFakeGit(t.TempDir(), fullSlice); err == nil || err.Error() != readErr.Error() {
		t.Fatalf("read executable: %v; want %v", err, readErr)
	}
	diffErr := os.WriteFile(filepath.Join(missing, "changes.diff"), nil, 0o644)
	if err := setUpFakeGit(missing, fullSlice); err == nil || err.Error() != diffErr.Error() {
		t.Fatalf("write diff: %v; want %v", err, diffErr)
	}
	self := write(t, t.TempDir(), "self", "binary")
	fakeGitExecutable = func() (string, error) { return self, nil }
	work := t.TempDir()
	gitName := "git"
	if fakeGitGOOS == "windows" {
		gitName += ".exe"
	}
	gitErr := os.WriteFile(filepath.Join(work, "bin", gitName), nil, 0o755)
	if err := setUpFakeGit(work, fullSlice); err == nil || err.Error() != gitErr.Error() {
		t.Fatalf("write git: %v; want %v", err, gitErr)
	}
}

func TestFakeGit(t *testing.T) {
	old := fakeGitOutput
	t.Cleanup(func() { fakeGitOutput = old })
	t.Setenv("GOMUTANTS_FAKE_GIT_ROOT", "root with spaces")
	t.Setenv("GOMUTANTS_FAKE_GIT_DIFF", write(t, t.TempDir(), "diff", "diff bytes\n"))
	for _, tc := range []struct {
		args            []string
		code            int
		out, diagnostic string
	}{
		{[]string{"rev-parse", "--show-toplevel"}, 0, "root with spaces\n", ""},
		{[]string{"diff"}, 0, "diff bytes\n", ""},
		{[]string{"diff", "--merge-base", "base"}, 0, "diff bytes\n", ""},
		{nil, 1, "", "fake git: unexpected command: git \n"},
		{[]string{"rev-parse"}, 1, "", "fake git: unexpected command: git rev-parse\n"},
		{[]string{"rev-parse", "wrong"}, 1, "", "fake git: unexpected command: git rev-parse wrong\n"},
		{[]string{"diff", "--show-toplevel"}, 0, "diff bytes\n", ""},
		{[]string{"log", "--show-toplevel"}, 1, "", "fake git: unexpected command: git log --show-toplevel\n"},
		{[]string{"rev-parse", "--show-toplevel", "extra"}, 1, "", "fake git: unexpected command: git rev-parse --show-toplevel extra\n"},
	} {
		var output bytes.Buffer
		fakeGitOutput = &output
		code, diagnostic := captureStderr(t, func() int { return fakeGit(tc.args) })
		if code != tc.code || output.String() != tc.out || diagnostic != tc.diagnostic {
			t.Fatalf("%q: exit %d, stdout %q, stderr %q", tc.args, code, output.String(), diagnostic)
		}
	}
	missing := filepath.Join(t.TempDir(), "missing")
	t.Setenv("GOMUTANTS_FAKE_GIT_DIFF", missing)
	_, want := os.ReadFile(missing)
	code, diagnostic := captureStderr(t, func() int { return fakeGit([]string{"diff"}) })
	if code != 1 || diagnostic != fmt.Sprintf("fake git: %v\n", want) {
		t.Fatalf("read diff: exit %d, stderr %q", code, diagnostic)
	}
	t.Setenv("GOMUTANTS_FAKE_GIT_DIFF", write(t, t.TempDir(), "diff", "bytes"))
	fakeGitOutput = failingWriter{}
	code, diagnostic = captureStderr(t, func() int { return fakeGit([]string{"diff"}) })
	if code != 1 || diagnostic != "" {
		t.Fatalf("write diff: exit %d, stderr %q", code, diagnostic)
	}
}

type failingWriter struct{}

func (failingWriter) Write([]byte) (int, error) { return 0, errors.New("write failed") }
