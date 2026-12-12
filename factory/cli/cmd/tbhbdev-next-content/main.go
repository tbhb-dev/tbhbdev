// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-next-content is the helper binary of the content commands. The tbhbdev-next binary runs it beside
// itself, so only the helper links the GitHub client.
package main

import (
	"context"
	"os"
	"os/signal"
	"syscall"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cli"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentcli"
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	code := cli.Run(ctx, cli.Invocation{
		Args:        os.Args[1:],
		Stdin:       os.Stdin,
		Stdout:      os.Stdout,
		Stderr:      os.Stderr,
		RunLog:      os.Getenv("TBHBDEV_RUN_LOG"),
		RunStampDir: os.Getenv("TBHBDEV_RUN_STAMP_DIR"),
	}, map[string]cli.Command{"release": contentcli.Release(os.Getenv("HOME"), os.Getenv("XDG_CONFIG_HOME"))})

	stop()
	os.Exit(code)
}
