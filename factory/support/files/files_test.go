// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package files_test

import (
	"errors"
	"io/fs"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/support/files"
)

const (
	helperEnv     = "FILES_TEST_COUNTER_DIR"
	helperRounds  = 40
	helperWorkers = 2
)

var errStopped = errors.New("stopped")

func TestPackageDocListsCallers(t *testing.T) {
	t.Parallel()

	source, err := os.ReadFile("files.go")
	if err != nil {
		t.Fatal(err)
	}

	_, packageSource, _ := strings.Cut(string(source), "// Package files ")
	doc, _, _ := strings.Cut(packageSource, "\npackage files\n")
	operation, _, _ := strings.Cut(doc, "\n//\n")

	for _, test := range []struct {
		doc  string
		name string
		want bool
	}{
		{doc: doc, name: "package comment", want: true},
		{doc: operation, name: "copy without callers", want: false},
	} {
		for _, section := range []string{"Production callers", "Test callers", "Planned consumers"} {
			_, entries, found := strings.Cut(test.doc, "\n//\n// # "+section+"\n//\n")
			populated := found && strings.HasPrefix(entries, "// ") && !strings.HasPrefix(entries, "// # ")

			if populated != test.want {
				t.Errorf("%s: populated %s section = %t, want %t", test.name, section, populated, test.want)
			}
		}
	}
}

func allSteps() []string {
	return []string{"create", "write", "chmod", "sync", "close", "rename"}
}

// TestMain turns the test binary into a counter worker when helperEnv is set.
func TestMain(m *testing.M) {
	dir := os.Getenv(helperEnv)
	if dir != "" {
		os.Exit(runCounterWorker(dir))
	}

	os.Exit(m.Run())
}

// runCounterWorker adds one to the counter file helperRounds times, each time
// under the lock, so a lost update shows as a short final count.
func runCounterWorker(dir string) int {
	for range helperRounds {
		lock, err := files.Acquire(filepath.Join(dir, "counter.lock"))
		if err != nil {
			return 1
		}

		count := 0

		raw, err := fs.ReadFile(os.DirFS(dir), "counter")
		if err == nil {
			count, err = strconv.Atoi(string(raw))
		}

		if err != nil && !errors.Is(err, fs.ErrNotExist) {
			return 1
		}

		err = files.WriteAtomic(filepath.Join(dir, "counter"), []byte(strconv.Itoa(count+1)), 0o600)
		if err != nil || lock.Release() != nil {
			return 1
		}
	}

	return 0
}

func readFile(tb testing.TB, dir string) string {
	tb.Helper()

	raw, err := fs.ReadFile(os.DirFS(dir), "data")
	if err != nil {
		tb.Fatal(err)
	}

	return string(raw)
}

// stopAt returns a step hook that fails at the named step.
func stopAt(name string) func(string) error {
	return func(step string) error {
		if step == name {
			return errStopped
		}

		return nil
	}
}

func TestWriteAtomicStoppedAtEachStep(t *testing.T) {
	t.Parallel()

	for _, name := range allSteps() {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			dir := t.TempDir()
			path := filepath.Join(dir, "data")

			err := files.WriteAtomic(path, []byte("old"), 0o600)
			if err != nil {
				t.Fatal(err)
			}

			err = files.WriteAtomicSteps(path, []byte("new"), 0o600, stopAt(name))
			if !errors.Is(err, errStopped) {
				t.Fatalf("err = %v, want stopped", err)
			}

			if got := readFile(t, dir); got != "old" {
				t.Fatalf("content = %q, want old", got)
			}

			entries, err := os.ReadDir(dir)
			if err != nil || len(entries) != 1 {
				t.Fatalf("directory has %d entries (err %v), want only the data file", len(entries), err)
			}
		})
	}
}

func TestWriteAtomicReplacesContentAndMode(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()

	for _, content := range []string{"first", "second, longer", ""} {
		err := files.WriteAtomic(filepath.Join(dir, "data"), []byte(content), 0o640)
		if err != nil {
			t.Fatal(err)
		}

		if got := readFile(t, dir); got != content {
			t.Fatalf("content = %q, want %q", got, content)
		}
	}

	info, err := fs.Stat(os.DirFS(dir), "data")
	if err != nil {
		t.Errorf("stat: %v", err)

		return
	}

	if info.Mode().Perm() != 0o640 {
		t.Fatalf("mode = %v, want 0640", info.Mode().Perm())
	}
}

func TestLockedWritersDoNotInterleave(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	procs := make([]*os.Process, helperWorkers)

	executable, err := os.Executable()
	if err != nil {
		t.Fatal(err)
	}

	attr := new(os.ProcAttr)

	attr.Env = append(os.Environ(), helperEnv+"="+dir)
	attr.Files = []*os.File{os.Stdin, os.Stdout, os.Stderr}

	for index := range procs {
		procs[index], err = os.StartProcess(executable, []string{executable}, attr)
		if err != nil {
			t.Fatal(err)
		}
	}

	for _, proc := range procs {
		state, waitErr := proc.Wait()
		if waitErr != nil || !state.Success() {
			t.Fatalf("worker failed: %v %v", state, waitErr)
		}
	}

	raw, err := fs.ReadFile(os.DirFS(dir), "counter")
	if want := strconv.Itoa(helperRounds * helperWorkers); err != nil || string(raw) != want {
		t.Fatalf("counter = %q (err %v), want %s: a locked update was lost", raw, err, want)
	}
}
