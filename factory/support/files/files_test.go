// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package files //nolint:testpackage // the test stops writeAtomic at each step

import (
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"testing"

	"pgregory.net/rapid"
)

const (
	helperEnv     = "FILES_TEST_COUNTER_DIR"
	helperRounds  = 40
	helperWorkers = 2
)

var errStopped = errors.New("stopped")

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
	counter := filepath.Join(dir, "counter")

	for range helperRounds {
		lock, err := Acquire(filepath.Join(dir, "counter.lock"))
		if err != nil {
			return 1
		}

		raw, _ := os.ReadFile(counter)        //nolint:gosec,errcheck // a missing counter starts at zero
		count, _ := strconv.Atoi(string(raw)) //nolint:errcheck // an empty counter starts at zero

		err = WriteAtomic(counter, []byte(strconv.Itoa(count+1)), 0o600)
		if err != nil {
			return 1
		}

		err = lock.Release()
		if err != nil {
			return 1
		}
	}

	return 0
}

// failer is the part of testing.T and rapid.T that readFile needs.
type failer interface {
	Helper()
	Fatal(args ...any)
}

func readFile(t failer, path string) string {
	t.Helper()

	raw, err := os.ReadFile(path) //nolint:gosec // the test names its own path
	if err != nil {
		t.Fatal(err)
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

			err := WriteAtomic(path, []byte("old"), 0o600)
			if err != nil {
				t.Fatal(err)
			}

			err = writeAtomic(path, []byte("new"), 0o600, stopAt(name))
			if !errors.Is(err, errStopped) {
				t.Fatalf("err = %v, want stopped", err)
			}

			if got := readFile(t, path); got != "old" {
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

	path := filepath.Join(t.TempDir(), "data")

	for _, content := range []string{"first", "second, longer", ""} {
		err := WriteAtomic(path, []byte(content), 0o640)
		if err != nil {
			t.Fatal(err)
		}

		if got := readFile(t, path); got != content {
			t.Fatalf("content = %q, want %q", got, content)
		}
	}

	info, err := os.Stat(path)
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
	cmds := make([]*exec.Cmd, helperWorkers)

	for index := range cmds {
		cmds[index] = exec.CommandContext(t.Context(), os.Args[0]) //nolint:gosec // re-runs this binary as a worker

		cmds[index].Env = append(os.Environ(), helperEnv+"="+dir)

		err := cmds[index].Start()
		if err != nil {
			t.Fatal(err)
		}
	}

	for _, cmd := range cmds {
		err := cmd.Wait()
		if err != nil {
			t.Fatalf("worker failed: %v", err)
		}
	}

	want := strconv.Itoa(helperRounds * helperWorkers)
	if got := readFile(t, filepath.Join(dir, "counter")); got != want {
		t.Fatalf("counter = %q, want %s: a locked update was lost", got, want)
	}
}

func TestDigestEqualForEqualBytesAndChangesWithOneByte(t *testing.T) {
	t.Parallel()

	rapid.Check(t, func(prop *rapid.T) {
		data := rapid.SliceOfN(rapid.Byte(), 1, -1).Draw(prop, "data")

		if got, again := Digest(data), Digest(append([]byte(nil), data...)); got != again {
			prop.Fatalf("equal bytes gave %s and %s", got, again)
		}

		edited := append([]byte(nil), data...)
		index := rapid.IntRange(0, len(data)-1).Draw(prop, "index")
		edited[index] ^= rapid.Byte().Filter(func(b byte) bool { return b != 0 }).Draw(prop, "flip")

		if Digest(data) == Digest(edited) {
			prop.Fatalf("editing byte %d did not change the digest", index)
		}
	})
}

func TestWriteAtomicLeavesOneOfTwoContents(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	path := filepath.Join(dir, "data")

	rapid.Check(t, func(prop *rapid.T) {
		oldData := rapid.SliceOf(rapid.Byte()).Draw(prop, "old")
		newData := rapid.SliceOf(rapid.Byte()).Draw(prop, "new")
		stop := rapid.SampledFrom(append([]string{""}, allSteps()...)).Draw(prop, "stop")

		err := WriteAtomic(path, oldData, 0o600)
		if err != nil {
			prop.Fatal(err)
		}

		_ = writeAtomic(path, newData, 0o600, stopAt(stop)) //nolint:errcheck // the stop is the point

		want := newData
		if stop != "" {
			want = oldData
		}

		if got := readFile(prop, path); got != string(want) {
			prop.Fatalf("stop at %q left %q, want %q", stop, got, want)
		}
	})
}
