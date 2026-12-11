// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package cmd defines the dispatcher's service commands.
package cmd

import (
	"context"
	"errors"
	"fmt"
	"net/netip"

	"github.com/spf13/cobra"
	"go.tbhb.dev/tbhbdev/factory/support/output"
)

var errLoopback = errors.New("--listen requires a loopback IP address and nonzero port")

type healthRunner func(context.Context, netip.AddrPort) error

// NewCmdServe starts the dispatcher and runs until shutdown.
func NewCmdServe(ctx context.Context, run healthRunner) *cobra.Command {
	return healthCommand(ctx, "serve", "Run the dispatcher", run)
}

// NewCmdHealthcheck probes the dispatcher's liveness endpoint.
func NewCmdHealthcheck(ctx context.Context, probe healthRunner) *cobra.Command {
	return healthCommand(ctx, "healthcheck", "Check dispatcher liveness", probe)
}

// NewCmdVersion writes the release version in the selected output mode.
func NewCmdVersion(version string, writer *output.Writer) *cobra.Command {
	cmd := new(cobra.Command)
	cmd.Use, cmd.Short, cmd.Args = "version", "Print the build version", cobra.NoArgs
	cmd.RunE = func(*cobra.Command, []string) error {
		err := writer.Result(version, map[string]string{"version": version})
		if err != nil {
			return fmt.Errorf("print version: %w", err)
		}

		return nil
	}

	return cmd
}

func healthCommand(ctx context.Context, name, summary string, run healthRunner) *cobra.Command {
	cmd := new(cobra.Command)
	cmd.Use, cmd.Short, cmd.Args = name, summary, cobra.NoArgs
	listen := cmd.Flags().String("listen", "127.0.0.1:8080", "Loopback health listener address")
	cmd.RunE = func(*cobra.Command, []string) error {
		addr, err := netip.ParseAddrPort(*listen)
		if err != nil {
			return fmt.Errorf("--listen: %w", err)
		}

		if !addr.Addr().IsLoopback() || addr.Port() == 0 {
			return errLoopback
		}

		err = run(ctx, addr)
		if err != nil {
			return fmt.Errorf("%s: %w", name, err)
		}

		return nil
	}

	return cmd
}
