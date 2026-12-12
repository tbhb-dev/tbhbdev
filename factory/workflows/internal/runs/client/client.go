// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package client launches builds and reads publication records from the local run host.
package client

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strconv"
	"syscall"
	"time"
)

// Repository is the only repository the PoC worker accepts.
const Repository = "tbhb-dev/factory-workflows-poc"

const stopGrace = 20 * time.Second

var (
	errBuildRequest = errors.New("run request must configure a new PoC build with expect_commit")
	errPublication  = errors.New("no completed publication for run")
	commitSHA       = regexp.MustCompile(`^[0-9a-f]{40}$`)
)

// Client calls the local tbhbdev executable with the worker's configured build request.
type Client struct {
	executable string
	request    []byte
}

// Publication identifies the pull request and commit published by a successful build.
type Publication struct {
	Branch string
	Head   string
	Number int
}

// Open reads the trusted request template. The run host validates the full request.
func Open(path string) (Client, error) {
	request, err := os.ReadFile(filepath.Clean(path))
	if err != nil {
		return Client{}, fmt.Errorf("read run request: %w", err)
	}

	var build map[string]any

	err = json.Unmarshal(request, &build)
	if err != nil {
		return Client{}, fmt.Errorf("decode run request: %w", err)
	}

	if build["repo"] != Repository || build["profile"] != "build" ||
		build["start_ref"] != nil || build["expect_commit"] != true {
		return Client{}, errBuildRequest
	}

	executable, err := exec.LookPath("tbhbdev")
	if err != nil {
		return Client{}, fmt.Errorf("find local runner: %w", err)
	}

	return Client{executable: executable, request: request}, nil
}

// Run starts the host process, waits for it to exit, then reads its recorded publication.
func (local Client) Run(ctx context.Context, name, brief string) (Publication, error) {
	directory, err := os.MkdirTemp("", "workflows-brief-")
	if err != nil {
		return Publication{}, fmt.Errorf("create brief directory: %w", err)
	}
	defer os.RemoveAll(directory)

	prompt := filepath.Join(directory, "brief.md")

	err = os.WriteFile(prompt, []byte(brief), 0o600)
	if err != nil {
		return Publication{}, fmt.Errorf("write build brief: %w", err)
	}

	launch := local.command(ctx, "run-host", name, "-", "--prompt", prompt)
	launch.Stdin = bytes.NewReader(local.request)

	err = launch.Run()
	if err != nil {
		return Publication{}, fmt.Errorf("wait for build %s: %w", name, err)
	}

	raw, err := local.command(ctx, "ssh-serve", "result", name).Output()
	if err != nil {
		return Publication{}, fmt.Errorf("read build %s result: %w", name, err)
	}

	var result map[string]any

	err = json.Unmarshal(raw, &result)
	if err != nil {
		return Publication{}, fmt.Errorf("decode build %s result: %w", name, err)
	}

	pr, prOK := result["pr"].(string)
	head, headOK := result["head"].(string)
	branch := "agent/" + name

	number, err := strconv.Atoi(pr)
	if !prOK || !headOK || err != nil || number < 1 || result["v"] != float64(1) || result["name"] != name ||
		result["exit_code"] != float64(0) || result["branch"] != branch || !commitSHA.MatchString(head) {
		return Publication{}, fmt.Errorf("%w %s", errPublication, name)
	}

	return Publication{Number: number, Branch: branch, Head: head}, nil
}

func (local Client) command(ctx context.Context, args ...string) *exec.Cmd {
	// #nosec G204 -- The worker resolves tbhbdev at startup and passes arguments without a shell.
	cmd := exec.CommandContext(ctx, local.executable, append([]string{"agent"}, args...)...)
	cmd.Cancel = func() error { return cmd.Process.Signal(syscall.SIGTERM) }
	cmd.WaitDelay = stopGrace

	return cmd
}
