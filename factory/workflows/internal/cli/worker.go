// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"context"
	"errors"

	"github.com/spf13/cobra"
	"go.tbhb.dev/tbhbdev/factory/support/errs"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/cmd/build"
)

var errNoRequest = errors.New("--run-request is required")

func buildWorkerCommand(ctx context.Context) *cobra.Command {
	leaf := new(cobra.Command)
	leaf.Use = "build-worker"
	leaf.Short = "Run the PoC build worker on a local run host"
	leaf.Args = cobra.NoArgs

	flags := leaf.Flags()
	address := flags.String("address", "localhost:7233", "Temporal frontend address")
	namespace := flags.String("namespace", "factory", "Temporal namespace")
	request := flags.String("run-request", "", "path to the local runner build request")

	leaf.RunE = func(*cobra.Command, []string) error {
		if *request == "" {
			return &errs.FlagError{Err: errNoRequest}
		}

		return build.Run(ctx, *address, *namespace, *request)
	}

	return leaf
}
