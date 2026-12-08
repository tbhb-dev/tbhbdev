// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package quota_test

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/quota"
)

const (
	defaultLimit  = 300
	defaultFloor  = 1000
	testLimit     = 40
	testFloor     = 900
	defaultOrigin = "defaults schema"
)

var (
	errUnexpectedCall = errors.New("unexpected runner call")
	errExit1          = errors.New("exit 1")
	errExit2          = errors.New("exit 2")
	errMissingToken   = errors.New("missing token")
)

type stubResponse struct {
	err    error
	stdout string
	stderr string
}

type scriptRunner struct {
	responses []stubResponse
	calls     []quota.Command
	stdins    []string
	envs      [][]string
}

func (s *scriptRunner) Run(ctx context.Context, cmd quota.Command) error {
	idx := len(s.calls)
	s.calls = append(s.calls, cmd)
	s.envs = append(s.envs, slices.Clone(cmd.Env))

	var stdinText string

	if cmd.Stdin != nil {
		data, err := io.ReadAll(cmd.Stdin)
		if err != nil {
			return fmt.Errorf("read stdin: %w", err)
		}

		stdinText = string(data)
	}

	s.stdins = append(s.stdins, stdinText)

	err := ctx.Err()
	if err != nil {
		return fmt.Errorf("context error: %w", err)
	}

	if idx >= len(s.responses) {
		return errUnexpectedCall
	}

	resp := s.responses[idx]

	writeErr := writeStream(cmd.Stdout, resp.stdout)
	if writeErr != nil {
		return writeErr
	}

	writeErr = writeStream(cmd.Stderr, resp.stderr)
	if writeErr != nil {
		return writeErr
	}

	return resp.err
}

func writeStream(w io.Writer, text string) error {
	if w == nil || text == "" {
		return nil
	}

	_, err := io.WriteString(w, text)
	if err != nil {
		return fmt.Errorf("write stream: %w", err)
	}

	return nil
}

func writeExecutable(t *testing.T, dir, name string, mode os.FileMode) string {
	t.Helper()

	err := os.MkdirAll(dir, 0o750)
	if err != nil {
		t.Fatalf("mkdir %s: %v", dir, err)
	}

	path := filepath.Join(dir, name)

	err = os.WriteFile(path, []byte("#!/bin/sh\n"), 0o600)
	if err != nil {
		t.Fatalf("write %s: %v", path, err)
	}

	err = os.Chmod(path, mode)
	if err != nil {
		t.Fatalf("chmod %s: %v", path, err)
	}

	return path
}

func assertEqualArgs(t *testing.T, got, want []string) {
	t.Helper()

	if !slices.Equal(got, want) {
		t.Fatalf("args = %v, want %v", got, want)
	}
}

func TestOldLauncherGetsOnlySafeProbe(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	launcher := writeExecutable(t, dir, "tbhbdev", 0o700)

	var runner scriptRunner

	runner.responses = []stubResponse{
		{err: errExit2, stdout: "", stderr: "usage: tbhbdev ..."},
	}

	req := quota.Request{
		HourlyLimit: quota.Limit{Value: defaultLimit, Origin: defaultOrigin},
		CoreFloor:   quota.Limit{Value: defaultFloor, Origin: defaultOrigin},
	}

	err := quota.Reserve(context.Background(), &runner, quota.Options{Launcher: launcher, Env: nil}, req)
	if !errors.Is(err, quota.ErrUpgradeRequired) {
		t.Fatalf("Reserve() error = %v, want %v", err, quota.ErrUpgradeRequired)
	}

	if len(runner.calls) != 1 {
		t.Fatalf("old launcher calls = %d, want 1 (probe only)", len(runner.calls))
	}

	assertEqualArgs(t, runner.calls[0].Args, []string{"quota-protocol"})
}

func TestResolveLauncherSkipsNonExecutable(t *testing.T) {
	t.Parallel()

	root := t.TempDir()
	nonExecDir := filepath.Join(root, "nonexec")
	execDir := filepath.Join(root, "exec")

	writeExecutable(t, nonExecDir, "tbhbdev", 0o600)
	want := writeExecutable(t, execDir, "tbhbdev", 0o700)

	got, err := quota.ResolveLauncher(quota.Options{
		Launcher: "",
		Env:      []string{"PATH=" + nonExecDir + string(os.PathListSeparator) + execDir},
	})
	if err != nil {
		t.Fatalf("ResolveLauncher() error = %v", err)
	}

	if got != want {
		t.Fatalf("ResolveLauncher() = %q, want %q", got, want)
	}
}

func runReserveSnapshotCase(t *testing.T, req quota.Request) {
	t.Helper()

	root := t.TempDir()
	target := writeExecutable(t, filepath.Join(root, "builds", "v1"), "tbhbdev", 0o700)
	linkDir := filepath.Join(root, "bin")

	err := os.MkdirAll(linkDir, 0o750)
	if err != nil {
		t.Fatalf("mkdir %s: %v", linkDir, err)
	}

	link := filepath.Join(linkDir, "tbhbdev")

	err = os.Symlink(target, link)
	if err != nil {
		t.Fatalf("symlink: %v", err)
	}

	var runner scriptRunner

	runner.responses = []stubResponse{
		{err: nil, stdout: "1\n", stderr: ""},
		{err: nil, stdout: "", stderr: ""},
	}

	opts := quota.Options{
		Launcher: "",
		Env:      []string{"PATH=" + linkDir, "CODEX_THREAD_ID=t1"},
	}

	err = quota.Reserve(context.Background(), &runner, opts, req)
	if err != nil {
		t.Fatalf("Reserve() error = %v", err)
	}

	if len(runner.calls) != 2 {
		t.Fatalf("runner calls = %d, want 2", len(runner.calls))
	}

	if runner.calls[0].Path != target || runner.calls[1].Path != target {
		t.Fatalf("launcher paths = (%q, %q), want both %q", runner.calls[0].Path, runner.calls[1].Path, target)
	}

	assertEqualArgs(t, runner.calls[0].Args, []string{"quota-protocol"})
	assertEqualArgs(t, runner.calls[1].Args, []string{"gh-shim", "--reserve-only"})

	var sent map[string]any

	unmarshalErr := json.Unmarshal([]byte(runner.stdins[1]), &sent)
	if unmarshalErr != nil {
		t.Fatalf("stdin JSON invalid: %v", unmarshalErr)
	}

	if sent["hourly_limit"] != float64(req.HourlyLimit.Value) ||
		sent["hourly_limit_origin"] != req.HourlyLimit.Origin ||
		sent["core_floor"] != float64(req.CoreFloor.Value) ||
		sent["core_floor_origin"] != req.CoreFloor.Origin {
		t.Fatalf("sent snapshot = %+v, want %+v", sent, req)
	}
}

func TestReserveResolvesSymlinkOnceAndSendsSnapshotInSkipAndReplacementModes(t *testing.T) {
	t.Parallel()

	cases := []struct {
		name string
		req  quota.Request
	}{
		{
			name: "skip mode",
			req: quota.Request{
				HourlyLimit: quota.Limit{Value: 0, Origin: "worktree /repo/.git/tbhbdev/config.worktree.toml"},
				CoreFloor:   quota.Limit{Value: defaultFloor, Origin: defaultOrigin},
			},
		},
		{
			name: "replacement mode",
			req: quota.Request{
				HourlyLimit: quota.Limit{Value: testLimit, Origin: "user /tmp/replacement.toml"},
				CoreFloor:   quota.Limit{Value: testFloor, Origin: "user /tmp/replacement.toml"},
			},
		},
	}

	for _, testCase := range cases {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()
			runReserveSnapshotCase(t, testCase.req)
		})
	}
}

func doHTTPRead(
	ctx context.Context,
	srv *httptest.Server,
	launcher string,
	env []string,
	lookupToken func(context.Context) (string, error),
	qRun quota.Runner,
) error {
	_, err := lookupToken(ctx)
	if err != nil {
		return err
	}

	err = quota.Reserve(ctx, qRun, quota.Options{Launcher: launcher, Env: env}, quota.Request{
		HourlyLimit: quota.Limit{Value: testLimit, Origin: "environment TBHBDEV_CONFIG"},
		CoreFloor:   quota.Limit{Value: testFloor, Origin: "environment TBHBDEV_CONFIG"},
	})
	if err != nil {
		return fmt.Errorf("reserve quota: %w", err)
	}

	req, err := http.NewRequestWithContext(ctx, http.MethodGet, srv.URL, nil)
	if err != nil {
		return fmt.Errorf("new request: %w", err)
	}

	resp, err := srv.Client().Do(req)
	if err != nil {
		return fmt.Errorf("do request: %w", err)
	}

	closeErr := resp.Body.Close()
	if closeErr != nil {
		return fmt.Errorf("close body: %w", closeErr)
	}

	return nil
}

func TestReserveReportsEnforcedValuesAndOriginsAndBlocksHTTP(t *testing.T) {
	t.Parallel()

	var httpCalls atomic.Int32

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		httpCalls.Add(1)
		w.WriteHeader(http.StatusOK)
	}))
	defer srv.Close()

	root := t.TempDir()
	launcher := writeExecutable(t, filepath.Join(root, "bin"), "tbhbdev", 0o700)
	ghDir := filepath.Join(root, "gh")
	writeExecutable(t, ghDir, "gh", 0o700)

	env := []string{"PATH=" + ghDir, "CODEX_THREAD_ID=t1"}
	noToken := func(context.Context) (string, error) { return "", errMissingToken }
	okToken := func(context.Context) (string, error) { return "tok", nil }

	// 1. Missing token blocks reservation and HTTP.
	var emptyRunner scriptRunner

	err := doHTTPRead(context.Background(), srv, launcher, env, noToken, &emptyRunner)
	if !errors.Is(err, errMissingToken) {
		t.Fatalf("missing token error = %v, want %v", err, errMissingToken)
	}

	// 2. Failed reservation reports helper's enforced values & origins and blocks HTTP.
	refusalDiag := "gh-shim: refused by the agent gh budget ([gh_budget] in /op/config.toml; " +
		"enforced hourly_limit=0 (/op/config.toml: [gh_budget] hourly_limit), " +
		"core_floor=1000 (operator default)): ..."

	var refuseRunner scriptRunner

	refuseRunner.responses = []stubResponse{
		{err: nil, stdout: "1\n", stderr: ""},
		{err: errExit1, stdout: "", stderr: refusalDiag + "\n"},
	}

	err = doHTTPRead(context.Background(), srv, launcher, env, okToken, &refuseRunner)
	if !errors.Is(err, quota.ErrRefused) {
		t.Fatalf("refusal error = %v, want %v", err, quota.ErrRefused)
	}

	if !strings.Contains(err.Error(), "enforced hourly_limit=0 (/op/config.toml: [gh_budget] hourly_limit)") ||
		!strings.Contains(err.Error(), "core_floor=1000 (operator default)") {
		t.Fatalf("refusal error = %q, missing enforced values and origins", err.Error())
	}

	// 3. Timeout blocks HTTP.
	ctx, cancel := context.WithTimeout(context.Background(), time.Nanosecond)
	defer cancel()

	time.Sleep(time.Millisecond)

	err = doHTTPRead(ctx, srv, launcher, env, okToken, &emptyRunner)
	if !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("timeout error = %v, want %v", err, context.DeadlineExceeded)
	}

	if got := httpCalls.Load(); got != 0 {
		t.Fatalf("HTTP calls = %d, want 0", got)
	}

	// 4. Success sends HTTP.
	var okRunner scriptRunner

	okRunner.responses = []stubResponse{
		{err: nil, stdout: "1\n", stderr: ""},
		{err: nil, stdout: "", stderr: ""},
	}

	err = doHTTPRead(context.Background(), srv, launcher, env, okToken, &okRunner)
	if err != nil {
		t.Fatalf("success error = %v", err)
	}

	if got := httpCalls.Load(); got != 1 {
		t.Fatalf("HTTP calls = %d, want 1", got)
	}
}
