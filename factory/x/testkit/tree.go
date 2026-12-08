// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package testkit

import (
	"errors"
	"fmt"

	"github.com/spf13/cobra"
	"github.com/spf13/pflag"
)

const maxCommandDepth = 3

var (
	errDepth     = errors.New("excess command depth")
	errOperation = errors.New("duplicate operation")
	errFlag      = errors.New("conflicting flag")
)

// CheckTree checks that commands are at most three levels below root,
// nonempty "operation" annotations are unique, and flags on each path
// have distinct long names and shorthands.
func CheckTree(root *cobra.Command) error {
	return checkTree(root, 0, make(map[string]string))
}

func checkTree(cmd *cobra.Command, depth int, operations map[string]string) error {
	path := cmd.CommandPath()
	if depth > maxCommandDepth {
		return fmt.Errorf("%s: %w: %d exceeds %d", path, errDepth, depth, maxCommandDepth)
	}

	operation := cmd.Annotations["operation"]
	if previous, exists := operations[operation]; exists {
		return fmt.Errorf("%s: %w %q also used by %s", path, errOperation, operation, previous)
	}

	if operation != "" {
		operations[operation] = path
	}

	flags := make(map[string]*pflag.Flag)

	var conflicts error

	visit := func(flag *pflag.Flag) {
		conflicts = errors.Join(conflicts,
			checkFlag(flags, "--", flag.Name, flag),
			checkFlag(flags, "-", flag.Shorthand, flag))
	}

	cmd.Flags().VisitAll(visit)

	for ancestor := cmd; ancestor != nil; ancestor = ancestor.Parent() {
		ancestor.PersistentFlags().VisitAll(visit)
	}

	if conflicts != nil {
		return fmt.Errorf("%s: %w", path, conflicts)
	}

	for _, child := range cmd.Commands() {
		err := checkTree(child, depth+1, operations)
		if err != nil {
			return err
		}
	}

	return nil
}

func checkFlag(flags map[string]*pflag.Flag, prefix, name string, flag *pflag.Flag) error {
	if name == "" {
		return nil
	}

	spelling := prefix + name
	// Cobra can copy inherited flags into Flags() when rendering help or parsing.
	if previous := flags[spelling]; previous != nil && previous != flag {
		return fmt.Errorf("%w %s", errFlag, spelling)
	}

	flags[spelling] = flag

	return nil
}
