// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package parked defines the commands that read the dispatcher's parked events.
package parked

import (
	"context"
	"errors"
	"fmt"
	"strings"

	"github.com/spf13/cobra"
	"go.tbhb.dev/tbhbdev/factory/support/output"

	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/domain/route"
)

var errNoServer = errors.New("--nats-url and --creds are required")

// Lister reads the park records of one rule, or of every rule when the name is
// empty, from NATS.
type Lister func(ctx context.Context, url, creds, rule string) ([]route.ParkRecord, error)

// NewCmd returns the parked command group.
func NewCmd(ctx context.Context, list Lister, writer *output.Writer) *cobra.Command {
	cmd := new(cobra.Command)
	cmd.Use, cmd.Short = "parked", "Read the events the dispatcher parked"
	url := cmd.PersistentFlags().String("nats-url", "", "NATS server URL")
	creds := cmd.PersistentFlags().String("creds", "", "NATS credentials file")

	cmd.AddCommand(newCmdList(ctx, list, url, creds, writer))

	return cmd
}

func newCmdList(ctx context.Context, list Lister, url, creds *string, writer *output.Writer) *cobra.Command {
	cmd := new(cobra.Command)
	cmd.Use, cmd.Short, cmd.Args = "list", "List parked events with their redacted errors", cobra.NoArgs
	rule := cmd.Flags().String("rule", "", "List only this rule's records")
	cmd.RunE = func(*cobra.Command, []string) error {
		if *url == "" || *creds == "" {
			return errNoServer
		}

		records, err := list(ctx, *url, *creds, *rule)
		if err != nil {
			return fmt.Errorf("list parked events: %w", err)
		}

		lines := make([]string, 0, len(records))
		for _, record := range records {
			lines = append(lines, fmt.Sprintf("%d\t%s\t%s", record.Seq, record.Rule, record.Error))
		}

		err = writer.Result(strings.Join(lines, "\n"), records)
		if err != nil {
			return fmt.Errorf("print parked events: %w", err)
		}

		return nil
	}

	return cmd
}
