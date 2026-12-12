// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package command builds a shared Cobra root for factory Go binaries and checks
// a command tree against a noun and verb list.
//
// # Production callers
//
// factory/api/internal/cli, factory/cli/internal/cli, factory/db/internal/cli,
// factory/deploy/cmd/tbhbdev-deploy, factory/dispatcher/internal/cli,
// factory/events/internal/cli, factory/host-health/internal/hosthealth,
// factory/workflows/internal/cli.
//
// # Test callers
//
// factory/support/command.
//
// # Planned consumers
//
// Additional tbhbdev-next command groups as their Cobra commands are ported.
package command

import (
	"errors"
	"fmt"
	"slices"
	"strings"

	"github.com/spf13/cobra"

	"go.tbhb.dev/tbhbdev/factory/support/output"
)

// StabilityAnnotation is the annotation key that records a command's stability.
const StabilityAnnotation = "stability"

// Experimental is the StabilityAnnotation value of a command that may change without notice.
const Experimental = "experimental"

const (
	minPathWords = 2
	maxPathWords = 3
)

// builtins names Cobra's built-in subtrees. They are neither loaded nor checked.
func builtins() []string {
	return []string{"help", "completion", cobra.ShellCompRequestCmd, cobra.ShellCompNoDescRequestCmd}
}

var (
	errPathLength    = errors.New("path must have two or three words")
	errNotNoun       = errors.New("group word is not a noun")
	errNotVerb       = errors.New("leaf word is not a verb")
	errRunnableGroup = errors.New("runnable group")
)

// Options configures NewRoot.
type Options struct {
	// Load builds the command's dependencies, such as configuration. It receives the output modes the
	// caller selected with flags and runs only before a command runs, never for help or version.
	// A nil Load does nothing.
	Load func(cmd *cobra.Command, explicit []output.Mode) error
	// Name is the executable name.
	Name string
	// Short is the one-line description shown in help.
	Short string
	// Version identifies the build. It is printed by --version and -V.
	Version string
}

// Vocabulary lists the words a command path may use.
type Vocabulary struct {
	Nouns []string
	Verbs []string
}

// NewRoot returns a root with help, --version, -V, the --json, --plain and --format output flags,
// and a pre-run hook that calls Options.Load and warns on use of an experimental command.
// Subcommands must not set their own PersistentPreRun hooks.
func NewRoot(options Options) *cobra.Command {
	root := new(cobra.Command)
	root.Use = options.Name
	root.Short = options.Short
	root.Version = options.Version
	root.SilenceErrors = true
	root.SilenceUsage = true
	root.Flags().BoolP("version", "V", false, "Print the version")

	var format string

	flags := root.PersistentFlags()
	flags.Bool("json", false, "Write results as JSON")
	flags.Bool("plain", false, "Write results as plain text")
	flags.StringVar(&format, "format", "", "Write results as json, plain, or human")

	root.PersistentPreRunE = func(cmd *cobra.Command, _ []string) error {
		if slices.Contains(builtins(), topLevel(cmd).Name()) {
			return nil
		}

		if cmd.Annotations[StabilityAnnotation] == Experimental {
			cmd.PrintErrln("warning: " + cmd.CommandPath() + " is experimental")
		}

		if options.Load == nil {
			return nil
		}

		return options.Load(cmd, explicitModes(cmd, format))
	}

	return root
}

// MarkExperimental records cmd as experimental and shows that in its help.
func MarkExperimental(cmd *cobra.Command) {
	if cmd.Annotations == nil {
		cmd.Annotations = make(map[string]string)
	}

	cmd.Annotations[StabilityAnnotation] = Experimental
	cmd.Short = "[" + Experimental + "] " + cmd.Short
}

// Check reports the first command under root whose path has fewer than two or more than three words,
// names a group with a word that is not a noun, names a leaf with a word that is not a verb, or is a
// group that can run. It walks hidden commands and skips Cobra's built-in help and completion.
func Check(root *cobra.Command, vocabulary Vocabulary) error {
	for _, child := range root.Commands() {
		if slices.Contains(builtins(), child.Name()) {
			continue
		}

		err := checkCommand(child, vocabulary)
		if err != nil {
			return err
		}
	}

	return nil
}

func checkCommand(cmd *cobra.Command, vocabulary Vocabulary) error {
	words := strings.Fields(cmd.CommandPath())[1:]
	path := strings.Join(words, " ")

	if len(words) > maxPathWords {
		return fmt.Errorf("%s: %w", path, errPathLength)
	}

	children := cmd.Commands()
	if len(children) == 0 {
		if len(words) < minPathWords {
			return fmt.Errorf("%s: %w", path, errPathLength)
		}

		if !slices.Contains(vocabulary.Verbs, cmd.Name()) {
			return fmt.Errorf("%s: %w: %q", path, errNotVerb, cmd.Name())
		}

		return nil
	}

	if !slices.Contains(vocabulary.Nouns, cmd.Name()) {
		return fmt.Errorf("%s: %w: %q", path, errNotNoun, cmd.Name())
	}

	if cmd.Runnable() {
		return fmt.Errorf("%s: %w", path, errRunnableGroup)
	}

	for _, child := range children {
		err := checkCommand(child, vocabulary)
		if err != nil {
			return err
		}
	}

	return nil
}

// explicitModes returns the output modes selected by flags on cmd, in flag order.
func explicitModes(cmd *cobra.Command, format string) []output.Mode {
	var modes []output.Mode

	flags := cmd.Flags()

	if flags.Changed("json") {
		modes = append(modes, output.JSON)
	}

	if flags.Changed("plain") {
		modes = append(modes, output.Plain)
	}

	if flags.Changed("format") {
		modes = append(modes, output.Mode(format))
	}

	return modes
}

// topLevel returns the ancestor of cmd directly below the root, or cmd for the root.
func topLevel(cmd *cobra.Command) *cobra.Command {
	for cmd.Parent() != nil && cmd.Parent().HasParent() {
		cmd = cmd.Parent()
	}

	return cmd
}
