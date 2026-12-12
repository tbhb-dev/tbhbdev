// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package command_test

import (
	"bytes"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"slices"
	"strings"
	"testing"

	"github.com/rogpeppe/go-internal/testscript"
	"github.com/spf13/cobra"

	"go.tbhb.dev/tbhbdev/factory/support/command"
	"go.tbhb.dev/tbhbdev/factory/support/output"
	"go.tbhb.dev/tbhbdev/factory/support/testkit"
)

const (
	noun    = "config"
	verb    = "check"
	host    = "host"
	view    = "view"
	runNoun = "run"
	unknown = "frobnicate"
)

var errBrokenConfig = errors.New("broken config")

func vocabulary() command.Vocabulary {
	return command.Vocabulary{
		Nouns: []string{noun, runNoun, host},
		Verbs: []string{verb, view, "wait"},
	}
}

func newCommand(use string, runnable bool) *cobra.Command {
	cmd := new(cobra.Command)
	cmd.Use = use
	cmd.Short = use

	if runnable {
		cmd.RunE = func(*cobra.Command, []string) error { return nil }
	}

	return cmd
}

func sampleRoot(load func(*cobra.Command, []output.Mode) error) *cobra.Command {
	root := command.NewRoot(command.Options{
		Load: load, Name: "sample", Short: "Sample tool.", Version: "1.2.3 (abc123)",
	})
	wait := newCommand("wait", true)
	wait.Short = "Wait."
	command.MarkExperimental(wait)

	group := newCommand(noun, false)
	group.AddCommand(newCommand(verb, true), wait)
	root.AddCommand(group)

	return root
}

func execute(root *cobra.Command, args ...string) (string, string, error) {
	var stdout, stderr bytes.Buffer

	root.SetOut(&stdout)
	root.SetErr(&stderr)
	root.SetArgs(args)
	err := root.Execute()

	return stdout.String(), stderr.String(), err
}

func run(t *testing.T, root *cobra.Command, args ...string) (string, string) {
	t.Helper()

	stdout, stderr, err := execute(root, args...)
	if err != nil {
		t.Fatalf("%v: %v", args, err)
	}

	return stdout, stderr
}

func TestMain(m *testing.M) {
	testscript.Main(m, map[string]func(){"sample": func() {
		root := sampleRoot(func(*cobra.Command, []output.Mode) error {
			if os.Getenv("SAMPLE_CONFIG") == "broken" {
				return errBrokenConfig
			}

			return nil
		})

		err := root.Execute()
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
	}})
}

func TestSampleBinary(t *testing.T) {
	t.Parallel()

	sample, err := exec.LookPath("sample")
	if err != nil {
		t.Fatal(err)
	}

	testkit.RunScript(t, "testdata", func(env *testscript.Env) error {
		env.Setenv("SAMPLE", sample)

		return nil
	})
}

func TestTree(t *testing.T) {
	t.Parallel()

	root := sampleRoot(nil)

	err := testkit.CheckTree(root)
	if err != nil {
		t.Fatalf("CheckTree: %v", err)
	}

	err = command.Check(root, vocabulary())
	if err != nil {
		t.Fatalf("Check: %v", err)
	}
}

func TestCheckRejects(t *testing.T) {
	t.Parallel()

	tests := map[string]struct {
		runnable string
		hidden   string
		want     string
		paths    [][]string
	}{
		"extra level":    {"", "", "two or three words", [][]string{{runNoun, host, noun, verb}}},
		"plural group":   {"", "", `not a noun: "runs"`, [][]string{{"runs", view}}},
		"unknown verb":   {"", "", `not a verb: "frobnicate"`, [][]string{{runNoun, unknown}}},
		"single word":    {"", "", "two or three words", [][]string{{verb}}},
		"runnable group": {host, "", "runnable group", [][]string{{host, view}}},
		"hidden":         {"", unknown, `not a verb: "frobnicate"`, [][]string{{host, unknown}}},
	}

	for name, test := range tests {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			root := sampleRoot(nil)
			for _, path := range test.paths {
				addPath(root, path, test.runnable, test.hidden)
			}

			err := command.Check(root, vocabulary())
			if err == nil || !strings.Contains(err.Error(), test.want) {
				t.Fatalf("Check = %v, want error containing %q", err, test.want)
			}
		})
	}
}

func TestCheckSkipsBuiltins(t *testing.T) {
	t.Parallel()

	root := sampleRoot(nil)
	run(t, root, "completion", "bash")

	err := command.Check(root, vocabulary())
	if err != nil {
		t.Fatalf("Check with built-in completion: %v", err)
	}
}

func TestHelpAndVersionSkipLoad(t *testing.T) {
	t.Parallel()

	loads := 0
	broken := func(*cobra.Command, []output.Mode) error {
		loads++

		return errBrokenConfig
	}

	for _, args := range [][]string{{"--help"}, {"help"}, {noun, "--help"}, {"--version"}, {"-V"}} {
		stdout, _ := run(t, sampleRoot(broken), args...)
		if stdout == "" {
			t.Fatalf("%v wrote nothing", args)
		}
	}

	if loads != 0 {
		t.Fatalf("Load ran %d times for help and version, want 0", loads)
	}

	stdout, _ := run(t, sampleRoot(broken), "-V")
	if want := "sample version 1.2.3 (abc123)\n"; stdout != want {
		t.Fatalf("-V = %q, want %q", stdout, want)
	}
}

func TestLoadReceivesExplicitModes(t *testing.T) {
	t.Parallel()

	var got []output.Mode

	root := sampleRoot(func(_ *cobra.Command, explicit []output.Mode) error {
		got = explicit

		return nil
	})
	run(t, root, noun, verb, "--json", "--plain", "--format", "human")

	if want := []output.Mode{output.JSON, output.Plain, output.Human}; !slices.Equal(got, want) {
		t.Fatalf("explicit = %v, want %v", got, want)
	}

	failing := sampleRoot(func(*cobra.Command, []output.Mode) error { return errBrokenConfig })

	_, _, err := execute(failing, noun, verb)
	if !errors.Is(err, errBrokenConfig) {
		t.Fatalf("Load error = %v, want %v", err, errBrokenConfig)
	}
}

func TestExperimentalShowsAndWarns(t *testing.T) {
	t.Parallel()

	stdout, _ := run(t, sampleRoot(nil), noun, "--help")
	if !strings.Contains(stdout, "[experimental] Wait.") {
		t.Fatalf("help = %q, want experimental stability", stdout)
	}

	_, stderr := run(t, sampleRoot(nil), noun, "wait")
	if !strings.Contains(stderr, "experimental") {
		t.Fatalf("stderr = %q, want experimental warning", stderr)
	}

	_, stderr = run(t, sampleRoot(nil), noun, verb)
	if stderr != "" {
		t.Fatalf("stable leaf warned: %q", stderr)
	}
}

// addPath registers the words as nested commands. The last word is a leaf; runnable names a group
// that also runs, and hidden names a command to hide.
func addPath(root *cobra.Command, words []string, runnable, hidden string) {
	parent := root

	for i, word := range words {
		cmd := newCommand(word, i == len(words)-1 || word == runnable)
		cmd.Hidden = word == hidden
		parent.AddCommand(cmd)
		parent = cmd
	}
}
