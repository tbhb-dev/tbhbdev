// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package contentcli runs the content commands that link the GitHub client. The root binary leaves
// them to the helper binary, so the startup budget of the root binary stays free of that client.
package contentcli

import (
	"bytes"
	"context"
	"crypto/x509"
	"errors"
	"fmt"
	"os/exec"
	"slices"
	"strings"
	"time"

	"go.tbhb.dev/tbhbdev/factory/content/attribute"
	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/gate"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"
	"go.tbhb.dev/tbhbdev/factory/support/process"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/credential"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/githubcontent"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/cli"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/release"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentports"
)

const githubOrigin = "https://api.github.com"

var _ error = (*exec.ExitError)(nil)

// Release is the dispatched release command. Environ is the process environment: gh reads its login from the HOME,
// XDG_CONFIG_HOME and GH_CONFIG_DIR values in it, and finds the real gh on its PATH. It writes GitHub releases through the checked path:
// Vale and gitleaks run from the checkout, and GitHub receives the request over a pinned pool of
// the system certificates, with the token of the session's gh.
func Release(environ []string) cli.Command {
	return func(ctx context.Context, command cli.CommandInvocation) int {
		inv := command.Invocation

		deps, err := releaseDeps(command, environ)
		if err != nil {
			return cli.Finish(inv.Stderr, err)
		}

		return cli.Finish(inv.Stderr, release.Run(ctx, deps, inv.Args))
	}
}

func releaseDeps(command cli.CommandInvocation, environ []string) (release.Deps, error) {
	pool, err := x509.SystemCertPool()
	if err != nil {
		return release.Deps{}, fmt.Errorf("load the system certificates: %w", err)
	}

	env := ghEnv(environ)

	client, err := githubcontent.New(githubOrigin, pool,
		func(context.Context) error { return nil },
		func(ctx context.Context) (string, error) {
			return tokenFromGH(ctx, env)
		},
	)
	if err != nil {
		return release.Deps{}, fmt.Errorf("build the GitHub client: %w", err)
	}

	runner := execRunner{}
	root := command.Worktree.Root

	return release.Deps{
		Writer: write.Writer{
			Kinds:     nil,
			Transport: liveTransport{client: client},
			Schema:    nil,
			Linter:    gate.Vale{Runner: runner, Exe: "vale", Root: root},
			Scanner: gate.Gitleaks{
				Runner: runner, Exe: "gitleaks", Config: root + "/.gitleaks.toml", Root: root,
			},
			Attribute: attribute.Ports{Identity: humanPoster{}, Trailers: noTrailers{}},
		},
		Courier: githubcontent.Courier{Client: client},
		Now:     time.Now,
		Stdout:  command.Invocation.Stdout,
	}, nil
}

// ghEnvKeys are the variables that the gh child gets: the registered home and config keys, the run-local
// credential directory, and the whole search path. Token walks that path past the shim to the real gh.
var ghEnvKeys = []string{"HOME", "XDG_CONFIG_HOME", "GH_CONFIG_DIR", "PATH"}

// ghEnv is the environment of the gh child, taken from environ.
func ghEnv(environ []string) []string {
	var env []string

	for _, entry := range environ {
		key, _, _ := strings.Cut(entry, "=")
		if slices.Contains(ghEnvKeys, key) {
			env = append(env, entry)
		}
	}

	return env
}

// tokenFromGH reads the token of the real gh executable.
func tokenFromGH(ctx context.Context, env []string) (string, error) {
	token, err := credential.Token(ctx, ghRunner{}, env)
	if err != nil {
		return "", fmt.Errorf("read the GitHub token: %w", err)
	}

	return token, nil
}

// ghRunner runs gh through the shared process runner.
type ghRunner struct{}

func (ghRunner) Run(ctx context.Context, command credential.Command) error {
	err := process.Runner{}.Run(ctx, process.Command{
		Stdin: command.Stdin, Stdout: command.Stdout, Stderr: command.Stderr,
		Path: command.Path, Args: command.Args, Env: command.Env,
	})
	if err != nil {
		return fmt.Errorf("run gh: %w", err)
	}

	return nil
}

// liveTransport reads the target of a write from GitHub.
type liveTransport struct{ client *githubcontent.Client }

func (t liveTransport) Target(ctx context.Context, reference ref.Ref) (write.Target, error) {
	found, err := t.client.Target(ctx, contentports.Ref{
		Owner: reference.Repo.Owner, Repo: reference.Repo.Name, Number: reference.Number,
	})
	if err != nil {
		return write.Target{}, fmt.Errorf("read the target: %w", err)
	}

	visibility := ref.Public
	if found.Private {
		visibility = ref.Private
	}

	return write.Target{
		Current: doc.Parse([]byte{}, doc.Markdown), Version: found.Version, Snapshot: found.Snapshot,
		Visibility: visibility, Exists: found.Exists,
	}, nil
}

// humanPoster names no agent: the release is the committer's own write.
type humanPoster struct{}

func (humanPoster) Posting(context.Context) (attribute.Trailer, bool, error) {
	return attribute.Trailer{Key: "", Value: ""}, false, nil
}

// noTrailers reports no live trailers, because a draft release has none to carry over.
type noTrailers struct{}

func (noTrailers) Live(context.Context) ([]attribute.Trailer, error) { return nil, nil }

// execRunner runs the content gate tools. A tool that exits with a code is not an error here.
type execRunner struct{}

func (execRunner) Run(ctx context.Context, cmd gate.Cmd) ([]byte, int, error) {
	// #nosec G204 -- The tool names are fixed by this package and the arguments come from the gate.
	child := exec.CommandContext(ctx, cmd.Path, cmd.Args...)
	child.Dir = cmd.Dir
	child.Stdin = bytes.NewReader(cmd.Stdin)

	var stdout bytes.Buffer

	child.Stdout = &stdout

	err := child.Run()
	if exitErr, ok := errors.AsType[*exec.ExitError](err); ok {
		return stdout.Bytes(), exitErr.ExitCode(), nil
	}

	if err != nil {
		return nil, 0, fmt.Errorf("run %s: %w", cmd.Path, err)
	}

	return stdout.Bytes(), 0, nil
}
