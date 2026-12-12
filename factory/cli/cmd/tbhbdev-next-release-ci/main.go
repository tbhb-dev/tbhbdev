// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-next-release-ci wires the checked release writer for the CI release job.
package main

import (
	"bytes"
	"context"
	"crypto/x509"
	"errors"
	"fmt"
	"log"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"syscall"
	"time"

	"go.tbhb.dev/tbhbdev/factory/content/attribute"
	"go.tbhb.dev/tbhbdev/factory/content/gate"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/githubcontent"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/release"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentports"
)

var _ error = (*exec.ExitError)(nil)

func main() {
	// The Bazel target supplies the first two arguments as runfiles paths.
	args := os.Args[1:]
	if len(args) < 4 || args[3] != "release" {
		log.Fatal("pass the checkout path followed by release draft VERSION")
	}

	runfiles, err := os.Getwd()
	if err != nil {
		log.Fatalf("locate Bazel runfiles: %v", err)
	}

	vale, gitleaks, root := filepath.Join(runfiles, args[0]), filepath.Join(runfiles, args[1]), args[2]

	pool, err := x509.SystemCertPool()
	if err != nil {
		log.Fatalf("load system certificates: %v", err)
	}

	token := os.Getenv("GH_TOKEN")

	client, err := githubcontent.New("https://api.github.com", pool,
		func(context.Context) error { return nil },
		func(context.Context) (string, error) { return token, nil },
	)
	if err != nil {
		log.Fatalf("create release client: %v", err)
	}

	ports := releaseTarget{client: client}
	runner := gateRunner{runfilesDir: filepath.Dir(runfiles)}
	deps := release.Deps{
		Writer: write.Writer{
			Kinds:     nil,
			Transport: ports,
			Schema:    nil,
			Linter:    gate.Vale{Runner: runner, Exe: vale, Root: root},
			Scanner:   gate.Gitleaks{Runner: runner, Exe: gitleaks, Config: ".gitleaks.toml", Root: root},
			Attribute: attribute.Ports{Identity: ports, Trailers: ports},
		},
		Courier: githubcontent.Courier{Client: client, Head: "", Base: ""},
		Now:     time.Now,
		Stdout:  os.Stdout,
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	err = release.Run(ctx, deps, args[4:])

	stop()

	if err != nil {
		log.Fatal(err)
	}
}

// releaseTarget reads repository visibility for a new draft.
type releaseTarget struct{ client *githubcontent.Client }

func (t releaseTarget) Target(ctx context.Context, target ref.Ref) (write.Target, error) {
	found, err := t.client.Target(ctx, contentports.Ref{Owner: target.Repo.Owner, Repo: target.Repo.Name, Number: 0})
	if err != nil {
		return write.Target{}, fmt.Errorf("read release repository: %w", err)
	}

	visibility := ref.Public
	if found.Private {
		visibility = ref.Private
	}

	return write.Target{Current: nil, Version: 0, Snapshot: [32]byte{}, Visibility: visibility, Exists: false}, nil
}

func (releaseTarget) Posting(context.Context) (attribute.Trailer, bool, error) {
	return attribute.Trailer{Key: "", Value: ""}, false, nil
}

func (releaseTarget) Live(context.Context) ([]attribute.Trailer, error) { return nil, nil }

type gateRunner struct{ runfilesDir string }

func (r gateRunner) Run(ctx context.Context, cmd gate.Cmd) ([]byte, int, error) {
	// #nosec G204 -- Bazel supplies the pinned executables and the content gates supply the arguments.
	child := exec.CommandContext(ctx, cmd.Path, cmd.Args...)
	child.Dir = cmd.Dir
	child.Env = append(child.Environ(), "RUNFILES_DIR="+r.runfilesDir)
	child.Stdin = bytes.NewReader(cmd.Stdin)

	out, err := child.Output()
	if exit, ok := errors.AsType[*exec.ExitError](err); ok {
		return out, exit.ExitCode(), nil
	}

	if err != nil {
		return nil, 0, fmt.Errorf("run gate tool: %w", err)
	}

	return out, 0, nil
}
