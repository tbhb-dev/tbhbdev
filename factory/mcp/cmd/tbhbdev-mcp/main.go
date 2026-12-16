// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-mcp is the stdio MCP server that sends channel notifications to Claude Code.
package main

import (
	"context"
	"os"
	"os/signal"
	"syscall"

	"github.com/tbhb-dev/tbhbdev/factory/mcp/internal/cli"
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	code := cli.Run(ctx, os.Args[1:], os.Stdin, os.Stdout, os.Stderr, os.Getenv)

	stop()
	os.Exit(code)
}
