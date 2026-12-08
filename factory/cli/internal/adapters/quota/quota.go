// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package quota probes the Python launcher and reserves a session GitHub API slot.
package quota

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
)

const (
	launcherName       = "tbhbdev"
	protocolVersion    = "1"
	execPermMask       = 0o111
	defaultLocalBinRel = ".local/bin"
	probeSubcommand    = "quota-protocol"
	shimSubcommand     = "gh-shim"
	reserveOnlyFlag    = "--reserve-only"
)

var (
	// ErrUpgradeRequired reports an older launcher that does not support quota-protocol.
	ErrUpgradeRequired = errors.New("tbhbdev launcher does not support quota-protocol; upgrade tbhbdev")
	// ErrLauncherNotFound reports that no tbhbdev launcher could be located.
	ErrLauncherNotFound = errors.New("tbhbdev launcher not found")
	// ErrRefused reports that the quota reservation helper refused the request.
	ErrRefused = errors.New("refused by the agent gh budget")
)

// Command describes a child process invocation.
type Command struct {
	Stdin  io.Reader
	Stdout io.Writer
	Stderr io.Writer
	Path   string
	Args   []string
	Env    []string
}

// Runner executes child commands.
type Runner interface {
	Run(ctx context.Context, command Command) error
}

// Limit holds one requested quota setting and its configuration origin.
type Limit struct {
	Origin string
	Value  int
}

// Request holds the Go configuration snapshot's requested quota limits.
type Request struct {
	HourlyLimit Limit
	CoreFloor   Limit
}

// Options configures launcher resolution and the reservation environment.
type Options struct {
	Launcher string
	Env      []string
}

// ResolveLauncher locates the Python launcher and resolves symlinks once.
func ResolveLauncher(opts Options) (string, error) {
	if opts.Launcher != "" {
		return resolveExecutable(opts.Launcher)
	}

	pathVal, _ := lookupEnv(opts.Env, "PATH")
	for _, entry := range filepath.SplitList(pathVal) {
		if entry == "" {
			continue
		}

		resolved, err := resolveExecutable(filepath.Join(entry, launcherName))
		if err == nil {
			return resolved, nil
		}
	}

	if home, ok := lookupEnv(opts.Env, "HOME"); ok && home != "" {
		resolved, err := resolveExecutable(filepath.Join(home, defaultLocalBinRel, launcherName))
		if err == nil {
			return resolved, nil
		}
	}

	return "", fmt.Errorf("%w: %s not found on PATH", ErrLauncherNotFound, launcherName)
}

// Reserve probes the Python launcher and reserves one session GitHub API slot.
func Reserve(ctx context.Context, runner Runner, opts Options, req Request) error {
	launcher, err := ResolveLauncher(opts)
	if err != nil {
		return err
	}

	probeErr := probeProtocol(ctx, runner, launcher, opts.Env)
	if probeErr != nil {
		return probeErr
	}

	//nolint:tagliatelle // Python gh-shim --reserve-only expects snake_case keys.
	payload, marshalErr := json.Marshal(struct {
		HourlyLimitOrigin string `json:"hourly_limit_origin"`
		CoreFloorOrigin   string `json:"core_floor_origin"`
		HourlyLimit       int    `json:"hourly_limit"`
		CoreFloor         int    `json:"core_floor"`
	}{
		HourlyLimitOrigin: req.HourlyLimit.Origin,
		CoreFloorOrigin:   req.CoreFloor.Origin,
		HourlyLimit:       req.HourlyLimit.Value,
		CoreFloor:         req.CoreFloor.Value,
	})
	if marshalErr != nil {
		return fmt.Errorf("encode quota request: %w", marshalErr)
	}

	var stdout, stderr bytes.Buffer

	runErr := runner.Run(ctx, Command{
		Path:   launcher,
		Args:   []string{shimSubcommand, reserveOnlyFlag},
		Env:    opts.Env,
		Stdin:  bytes.NewReader(payload),
		Stdout: &stdout,
		Stderr: &stderr,
	})
	if runErr == nil {
		return nil
	}

	if errors.Is(runErr, context.Canceled) || errors.Is(runErr, context.DeadlineExceeded) {
		return fmt.Errorf("run %s %s: %w", launcher, shimSubcommand, runErr)
	}

	diag := strings.TrimSpace(stderr.String())
	if diag != "" {
		return fmt.Errorf("%w: %s", ErrRefused, diag)
	}

	return fmt.Errorf("%w: %w", ErrRefused, runErr)
}

func probeProtocol(ctx context.Context, runner Runner, launcher string, env []string) error {
	var stdout, stderr bytes.Buffer

	err := runner.Run(ctx, Command{
		Path:   launcher,
		Args:   []string{probeSubcommand},
		Env:    env,
		Stdin:  strings.NewReader(""),
		Stdout: &stdout,
		Stderr: &stderr,
	})
	if err != nil {
		if errors.Is(err, context.Canceled) || errors.Is(err, context.DeadlineExceeded) {
			return fmt.Errorf("run %s %s: %w", launcher, probeSubcommand, err)
		}

		return fmt.Errorf("%w: %w", ErrUpgradeRequired, err)
	}

	if strings.TrimSpace(stdout.String()) != protocolVersion {
		return fmt.Errorf("%w: unexpected protocol %q", ErrUpgradeRequired, strings.TrimSpace(stdout.String()))
	}

	return nil
}

func resolveExecutable(path string) (string, error) {
	resolved, err := filepath.EvalSymlinks(path)
	if err != nil {
		return "", fmt.Errorf("%w: %w", ErrLauncherNotFound, err)
	}

	info, statErr := os.Stat(resolved)
	if statErr != nil || !info.Mode().IsRegular() || info.Mode().Perm()&execPermMask == 0 {
		return "", fmt.Errorf("%w: %s is not executable", ErrLauncherNotFound, path)
	}

	return resolved, nil
}

func lookupEnv(env []string, key string) (string, bool) {
	prefix := key + "="
	for _, entry := range env {
		if val, ok := strings.CutPrefix(entry, prefix); ok {
			return val, true
		}
	}

	return "", false
}
