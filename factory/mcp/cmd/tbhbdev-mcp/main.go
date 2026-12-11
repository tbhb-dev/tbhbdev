// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-mcp serves MCP toolsets to one Claude Code session over stdio
// and sends channel notifications to it.
package main

import (
	"context"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/tbhb-dev/tbhbdev/factory/mcp/internal/channel"
	"github.com/tbhb-dev/tbhbdev/factory/mcp/internal/escalations"
)

const (
	exitFailure = 1
	exitUsage   = 2

	// dirMode keeps the state directories private to the user.
	dirMode = 0o700

	pollInterval = 5 * time.Second
)

// version is set at link time in a release build.
var version = "dev"

// settings holds where the server reads and writes.
type settings struct {
	Transport mcp.Transport
	CoordDir  string // the inbox, answers and send log that every session shares
	StateDir  string // the cursor state of this user's sessions
	Interval  time.Duration
}

func main() {
	home, err := os.UserHomeDir()
	if err != nil {
		_, _ = fmt.Fprintln(os.Stderr, "tbhbdev-mcp:", err)
		os.Exit(exitFailure)
	}

	stateHome := os.Getenv("XDG_STATE_HOME")

	if stateHome == "" {
		stateHome = filepath.Join(home, ".local", "state")
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	code := run(ctx, os.Args[1:], os.Stderr, settings{
		Transport: &mcp.StdioTransport{},
		CoordDir:  filepath.Join(home, ".local", "state", "tbhb", "coord"),
		StateDir:  filepath.Join(stateHome, "tbhbdev-mcp", "escalations"),
		Interval:  pollInterval,
	})

	stop()
	os.Exit(code)
}

// run serves the toolsets that args select and returns the exit status. Logs go to stderr: stdout is the protocol.
func run(ctx context.Context, args []string, stderr io.Writer, cfg settings) int {
	flags := flag.NewFlagSet("tbhbdev-mcp", flag.ContinueOnError)
	flags.SetOutput(stderr)

	toolsetList := flags.String("toolset", "", "comma-separated toolsets to expose (default: all)")
	sessionKey := flags.String(
		"session-key",
		"default",
		"key of the session whose cursor the escalations toolset keeps",
	)

	if flags.Parse(args) != nil {
		return exitUsage
	}

	var names []string
	if *toolsetList != "" {
		names = strings.Split(*toolsetList, ",")
	}

	ctx, cancel := context.WithCancel(ctx)
	defer cancel()

	logger := slog.New(slog.NewTextHandler(stderr, nil))

	var pollers sync.WaitGroup

	selected, err := channel.Select(
		[]channel.Toolset{escalationsToolset(ctx, logger, &pollers, cfg, *sessionKey)}, names,
	)
	if err != nil {
		_, _ = fmt.Fprintln(stderr, "tbhbdev-mcp:", err)

		return exitUsage
	}

	for _, dir := range []string{cfg.CoordDir, cfg.StateDir} {
		err = os.MkdirAll(dir, dirMode)
		if err != nil {
			_, _ = fmt.Fprintln(stderr, "tbhbdev-mcp:", err)

			return exitFailure
		}
	}

	err = channel.Serve(ctx, logger, cfg.Transport, version, selected)

	cancel()
	pollers.Wait()

	if err != nil {
		_, _ = fmt.Fprintln(stderr, "tbhbdev-mcp:", err)

		return exitFailure
	}

	return 0
}

// escalationsToolset polls the session inbox and sends its pages to the session as channel notifications.
func escalationsToolset(
	ctx context.Context, logger *slog.Logger, pollers *sync.WaitGroup, cfg settings, key string,
) channel.Toolset {
	return channel.Toolset{
		Name: "escalations",
		Register: func(_ *mcp.Server, notifier *channel.Notifier) {
			inbox := escalations.New(escalations.Config{
				Source: escalations.FileSource{
					Logger:      logger,
					Path:        filepath.Join(cfg.CoordDir, "session-inbox.jsonl"),
					AnswersPath: filepath.Join(cfg.CoordDir, "session-acks.jsonl"),
				},
				Sender:    notifier,
				Now:       nil,
				Key:       key,
				StatePath: filepath.Join(cfg.StateDir, "state.json"),
				LogPath:   filepath.Join(cfg.CoordDir, "channel-sends.jsonl"),
			})

			pollers.Go(func() {
				ticker := time.NewTicker(cfg.Interval)
				defer ticker.Stop()

				for {
					select {
					case <-ctx.Done():
						return
					case <-ticker.C:
						_, err := inbox.Poll(ctx)
						if err != nil && ctx.Err() == nil {
							logger.WarnContext(ctx, "poll escalations", "error", err)
						}
					}
				}
			})
		},
	}
}
