// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-next-ci links the release writer for the CI release job.
package main

import (
	"bytes"
	"context"
	"crypto/x509"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"os/signal"
	"strings"
	"syscall"
	"time"

	"go.tbhb.dev/tbhbdev/factory/content/attribute"
	"go.tbhb.dev/tbhbdev/factory/content/gate"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/githubcontent"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/cli"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/release"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentports"
)

const githubOrigin = "https://api.github.com"

var errNoToken = errors.New("GH_TOKEN is required to create a draft release")

var _ error = (*exec.ExitError)(nil)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	code := cli.Run(ctx, cli.Invocation{
		Args: os.Args[1:], Stdin: os.Stdin, Stdout: os.Stdout, Stderr: os.Stderr, RunLog: "", RunStampDir: "",
	}, map[string]cli.Command{"release": runRelease})

	stop()
	os.Exit(code)
}

func runRelease(ctx context.Context, command cli.CommandInvocation) int {
	inv := command.Invocation

	pool, err := x509.SystemCertPool()
	if err != nil {
		return cli.WriteResult(inv.Stderr, fmt.Errorf("load the system certificates: %w", err))
	}

	// The job runs one release write at a time, using its own GitHub token.
	client, err := githubcontent.New(githubOrigin, pool, func(context.Context) error { return nil }, releaseToken)
	if err != nil {
		return cli.WriteResult(inv.Stderr, fmt.Errorf("build the GitHub release client: %w", err))
	}

	root := command.Worktree.Root
	deps := release.Deps{
		Writer: write.Writer{
			Kinds:     nil,
			Transport: releaseTarget{client: client},
			Schema:    nil,
			Linter:    gate.Vale{Runner: gateRunner{}, Exe: "vale", Root: root},
			Scanner: gate.Gitleaks{
				Runner: gateRunner{}, Exe: "gitleaks",
				Config: ".gitleaks.toml", Root: root,
			},
			Attribute: attribute.Ports{Identity: releaseAttribution{}, Trailers: releaseAttribution{}},
		},
		Courier: githubcontent.Courier{Client: client, Head: "", Base: ""},
		Now:     time.Now,
		Stdout:  inv.Stdout,
	}

	return cli.WriteResult(inv.Stderr, release.Run(ctx, deps, inv.Args))
}

func releaseToken(ctx context.Context) (string, error) {
	// The job sets GH_TOKEN for gh, which returns it for the matching host.
	output, err := exec.CommandContext(ctx, "gh", "auth", "token", "--hostname", "github.com").Output()
	if err != nil {
		return "", fmt.Errorf("read the GitHub release token: %w", err)
	}

	token := strings.TrimSpace(string(output))
	if token == "" {
		return "", errNoToken
	}

	return token, nil
}

// releaseTarget reads the repository's visibility for the new draft.
type releaseTarget struct{ client *githubcontent.Client }

func (t releaseTarget) Target(ctx context.Context, reference ref.Ref) (write.Target, error) {
	target, err := t.client.Target(ctx, contentports.Ref{
		Owner: reference.Repo.Owner, Repo: reference.Repo.Name, Number: 0,
	})
	if err != nil {
		return write.Target{}, fmt.Errorf("read the release repository: %w", err)
	}

	visibility := ref.Public
	if target.Private {
		visibility = ref.Private
	}

	return write.Target{Current: nil, Version: 0, Snapshot: [32]byte{}, Visibility: visibility, Exists: false}, nil
}

// releaseAttribution represents the CI job creating a draft with no existing trailers.
type releaseAttribution struct{}

func (releaseAttribution) Posting(context.Context) (attribute.Trailer, bool, error) {
	return attribute.Trailer{Key: "", Value: ""}, false, nil
}

func (releaseAttribution) Live(context.Context) ([]attribute.Trailer, error) { return nil, nil }

type gateRunner struct{}

func (gateRunner) Run(ctx context.Context, cmd gate.Cmd) ([]byte, int, error) {
	// #nosec G204 -- The caller selects pinned tools and gate supplies the arguments.
	child := exec.CommandContext(ctx, cmd.Path, cmd.Args...)
	child.Dir = cmd.Dir
	child.Env = []string{}
	child.Stdin = bytes.NewReader(cmd.Stdin)
	stdout, err := child.Output()

	canceled := ctx.Err()
	if canceled != nil {
		return nil, 0, fmt.Errorf("run the release gate: %w", canceled)
	}

	if exitErr, ok := errors.AsType[*exec.ExitError](err); ok {
		return stdout, exitErr.ExitCode(), nil
	}

	if err != nil {
		return nil, 0, fmt.Errorf("run the release gate: %w", err)
	}

	return stdout, 0, nil
}
