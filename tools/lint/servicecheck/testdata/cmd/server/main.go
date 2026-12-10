// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command server serves requests.
package main

import (
	"context"
	"os"
	sig "os/signal"
	"syscall"

	wiring "fixture/internal/cli"
)

func main() {
	ctx, stop := sig.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	code := wiring.Run(ctx, wiring.Invocation{Args: os.Args[1:], Stdin: os.Stdin}, os.Stderr, os.Getenv)
	stop()
	os.Exit(code)
}
