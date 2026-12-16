// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package cli parses the tbhbdev-mcp command line and serves the selected toolsets over stdio.
package cli

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/nats-io/nats.go"
	"github.com/nats-io/nats.go/jetstream"

	"github.com/tbhb-dev/tbhbdev/factory/mcp/internal/channel"
	"github.com/tbhb-dev/tbhbdev/factory/mcp/internal/github"
)

const (
	exitFailure = 1
	exitUsage   = 2
	envNATSURL  = "TBHBDEV_MCP_NATS_URL"
	envNATSFile = "TBHBDEV_MCP_NATS_CREDS"
	envSession  = "TBHBDEV_MCP_SESSION_KEY"
)

var errMissingConfig = errors.New("github toolset needs a session key and a NATS URL")

// Run parses args and serves one MCP session over stdin and stdout. It returns the process exit code.
func Run(
	ctx context.Context, args []string, stdin io.ReadCloser, stdout io.WriteCloser,
	stderr io.Writer, getenv func(string) string,
) int {
	logger := slog.New(slog.NewTextHandler(stderr, nil))

	flags := flag.NewFlagSet("tbhbdev-mcp", flag.ContinueOnError)
	flags.SetOutput(stderr)

	names := flags.String("toolset", "", "comma-separated toolsets to serve (default: all)")
	natsURL := flags.String("nats-url", getenv(envNATSURL), "NATS server URL ($"+envNATSURL+")")
	creds := flags.String("nats-creds", getenv(envNATSFile), "NATS credentials file ($"+envNATSFile+")")
	session := flags.String("session-key", getenv(envSession), "session key for durable consumers ($"+envSession+")")

	err := flags.Parse(args)
	if err != nil {
		return exitUsage
	}

	var selection []string
	if *names != "" {
		selection = strings.Split(*names, ",")
	}

	known, closeBus, err := knownToolsets(ctx, logger, *natsURL, *creds, *session)
	if err != nil {
		logger.ErrorContext(ctx, "start toolsets", "error", err)

		return exitFailure
	}
	defer closeBus()

	toolsets, err := channel.Select(known, selection)
	if err != nil {
		logger.ErrorContext(ctx, "select toolsets", "error", err)

		return exitUsage
	}

	err = channel.Serve(ctx, logger, &mcp.IOTransport{Reader: stdin, Writer: stdout}, "dev", toolsets)
	if err != nil {
		logger.ErrorContext(ctx, "serve", "error", err)

		return exitFailure
	}

	return 0
}

// knownToolsets builds the toolsets that the configuration supports and a function that releases their resources.
func knownToolsets(
	ctx context.Context, logger *slog.Logger, natsURL, creds, session string,
) ([]channel.Toolset, func(), error) {
	if natsURL == "" || session == "" {
		return nil, nil, errMissingConfig
	}

	var opts []nats.Option
	if creds != "" {
		opts = append(opts, nats.UserCredentials(creds))
	}

	conn, err := nats.Connect(natsURL, opts...)
	if err != nil {
		return nil, nil, fmt.Errorf("connect to NATS: %w", err)
	}

	bus, err := jetstream.New(conn)
	if err != nil {
		conn.Close()

		return nil, nil, fmt.Errorf("open JetStream: %w", err)
	}

	toolset, err := github.NewToolset(ctx, github.Config{JetStream: bus, Logger: logger, SessionKey: session})
	if err != nil {
		conn.Close()

		return nil, nil, fmt.Errorf("start github toolset: %w", err)
	}

	runCtx, cancel := context.WithCancel(ctx)
	done := make(chan struct{})

	go func() {
		defer close(done)

		runErr := toolset.Run(runCtx)
		if runErr != nil {
			logger.ErrorContext(runCtx, "github toolset stopped", "error", runErr)
		}
	}()

	return []channel.Toolset{toolset.ChannelToolset()}, func() {
		cancel()
		<-done
		conn.Close()
	}, nil
}
