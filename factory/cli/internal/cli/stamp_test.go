// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"bytes"
	"context"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cli"
)

const (
	runLogEnv      = "TBHBDEV_RUN_LOG"
	runStampDirEnv = "TBHBDEV_RUN_STAMP_DIR"
	runLogName     = "run.log"
)

func envLookup(values map[string]string) func(string) string {
	return func(key string) string {
		return values[key]
	}
}

func readRunLog(t *testing.T, dir string) []string {
	t.Helper()

	root, err := os.OpenRoot(dir)
	if err != nil {
		t.Fatalf("open root %s: %v", dir, err)
	}

	data, readErr := root.ReadFile(runLogName)
	closeErr := root.Close()

	if readErr != nil {
		t.Fatalf("read log: %v", readErr)
	}

	if closeErr != nil {
		t.Fatalf("close root: %v", closeErr)
	}

	return strings.Split(strings.TrimSuffix(string(data), "\n"), "\n")
}

func TestStampRecordsFirstCallAndDistinctKinds(t *testing.T) {
	t.Parallel()

	tmp := t.TempDir()
	logPath := filepath.Join(tmp, runLogName)
	stampDir := filepath.Join(tmp, "stamps")

	commands := map[string]cli.Command{
		hookCmd: func(_ context.Context, _ cli.CommandInvocation) int {
			return 0
		},
		"pr": func(_ context.Context, _ cli.CommandInvocation) int {
			return 0
		},
	}

	env := envLookup(map[string]string{
		runLogEnv:      logPath,
		runStampDirEnv: stampDir,
	})

	run := func(args ...string) {
		t.Helper()

		var stdout, stderr bytes.Buffer

		code := cli.Run(t.Context(), cli.Invocation{
			Args:   args,
			Stdin:  strings.NewReader(""),
			Stdout: &stdout,
			Stderr: &stderr,
			Getenv: env,
		}, commands)
		if code != 0 {
			t.Fatalf("cli.Run(%v) = %d, stderr=%q", args, code, stderr.String())
		}
	}

	run(hookCmd, "--help")
	run(hookCmd, "other")
	run("pr", "create", "draft.md")

	lines := readRunLog(t, tmp)
	if len(lines) != 2 {
		t.Fatalf("got %d log lines, want 2: %q", len(lines), lines)
	}

	if !strings.HasPrefix(lines[0], "go-build: kind=hook version=dev commit=unknown executable=") {
		t.Errorf("line[0] = %q", lines[0])
	}

	if !strings.HasPrefix(lines[1], "go-build: kind=pr create version=dev commit=unknown executable=") {
		t.Errorf("line[1] = %q", lines[1])
	}

	entries, err := os.ReadDir(stampDir)
	if err != nil {
		t.Fatalf("readdir stamps: %v", err)
	}

	if len(entries) != 2 {
		t.Fatalf("got %d markers, want 2", len(entries))
	}
}

func TestStampConcurrentSameKindWritesOneMarker(t *testing.T) {
	t.Parallel()

	tmp := t.TempDir()
	logPath := filepath.Join(tmp, runLogName)
	stampDir := filepath.Join(tmp, "stamps")

	// Pre-populate a Python marker of the same kind to verify coexistence (AC2).
	mkdirErr := os.MkdirAll(stampDir, 0o700)
	if mkdirErr != nil {
		t.Fatalf("mkdir stamps: %v", mkdirErr)
	}

	pythonMarker := filepath.Join(stampDir, hookCmd)

	writeErr := os.WriteFile(pythonMarker, nil, 0o600)
	if writeErr != nil {
		t.Fatalf("write python marker: %v", writeErr)
	}

	commands := map[string]cli.Command{
		hookCmd: func(_ context.Context, _ cli.CommandInvocation) int {
			return 0
		},
	}

	env := envLookup(map[string]string{
		runLogEnv:      logPath,
		runStampDirEnv: stampDir,
	})

	const workers = 16

	var group sync.WaitGroup

	start := make(chan struct{})

	for range workers {
		group.Go(func() {
			<-start

			var stdout, stderr bytes.Buffer

			code := cli.Run(t.Context(), cli.Invocation{
				Args:   []string{hookCmd, "arg"},
				Stdin:  strings.NewReader(""),
				Stdout: &stdout,
				Stderr: &stderr,
				Getenv: env,
			}, commands)
			if code != 0 {
				t.Errorf("cli.Run returned %d", code)
			}
		})
	}

	close(start)
	group.Wait()

	lines := readRunLog(t, tmp)
	if len(lines) != 1 {
		t.Fatalf("got %d log lines, want 1: %q", len(lines), lines)
	}

	entries, err := os.ReadDir(stampDir)
	if err != nil {
		t.Fatalf("readdir stamps: %v", err)
	}

	names := make([]string, 0, len(entries))
	for _, entry := range entries {
		names = append(names, entry.Name())
	}

	if len(names) != 2 || !slices.Contains(names, hookCmd) {
		t.Fatalf("markers = %v, want [hook, go.hook.<build>]", names)
	}
}

func TestStampIgnoresFlagsAndUnsetEnv(t *testing.T) {
	t.Parallel()

	cases := []struct {
		name string
		env  map[string]string
		args []string
	}{
		{
			name: "unset env",
			env:  map[string]string{},
			args: []string{versionFlag},
		},
		{
			name: "missing dir",
			env:  map[string]string{runLogEnv: runLogName},
			args: []string{versionFlag},
		},
		{
			name: "flag invocation",
			env: map[string]string{
				runLogEnv:      runLogName,
				runStampDirEnv: "stamps",
			},
			args: []string{versionFlag},
		},
		{
			name: "empty args",
			env: map[string]string{
				runLogEnv:      runLogName,
				runStampDirEnv: "stamps",
			},
			args: nil,
		},
	}

	for _, test := range cases {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			tmp := t.TempDir()
			envMap := make(map[string]string, len(test.env))

			for k, v := range test.env {
				if v != "" {
					envMap[k] = filepath.Join(tmp, v)
				}
			}

			var stdout, stderr bytes.Buffer

			code := cli.Run(t.Context(), cli.Invocation{
				Args:   test.args,
				Stdin:  strings.NewReader(""),
				Stdout: &stdout,
				Stderr: &stderr,
				Getenv: envLookup(envMap),
			}, nil)
			if code != 0 {
				t.Fatalf("cli.Run = %d, stderr=%q", code, stderr.String())
			}

			_, statErr := os.Stat(filepath.Join(tmp, runLogName))
			if !os.IsNotExist(statErr) {
				t.Errorf("run.log should not exist, err=%v", statErr)
			}
		})
	}
}
