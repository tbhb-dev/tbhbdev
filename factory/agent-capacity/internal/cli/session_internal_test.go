// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"os"
	"path/filepath"
	"slices"
	"testing"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/session"
)

const (
	runSubcommand    = "run"
	renderSubcommand = "render-settings"
	instanceFlag     = "--instance=claude-sample"
	accountFlag      = "--source=sample"
	unknownCommand   = "unknown"
	sessionRoute     = "session"
	aliasFileFlag    = "--alias-file=/alias"
	aliasRootFlag    = "--alias-root=/root"
)

func TestSessionCommandArguments(t *testing.T) {
	t.Parallel()

	for _, args := range [][]string{
		nil,
		{unknownCommand},
		{runSubcommand},
		{runSubcommand, "--instance=bad"},
		{runSubcommand, "--instance=claude-../bad"},
		{runSubcommand, unknownFlag},
		{runSubcommand, instanceFlag, extraArgument},
		{runSubcommand, instanceFlag, claudeFlag},
		{runSubcommand, instanceFlag, accountFlag},
		{renderSubcommand},
		{renderSubcommand, unknownFlag},
		{renderSubcommand, extraArgument},
	} {
		var out bytes.Buffer
		if sessionCommand(context.Background(), args, &out, slog.New(slog.DiscardHandler)) != 2 {
			t.Fatalf("accepted arguments: %v", args)
		}
	}

	var out bytes.Buffer
	if loginCommand(context.Background(), []string{unknownFlag}, os.Stdin, &out, &out) != 2 {
		t.Fatal("login accepted arguments")
	}

	if loginCommand(context.Background(), []string{extraArgument}, os.Stdin, &out, &out) != 2 {
		t.Fatal("login accepted a positional argument")
	}

	if loginCommand(context.Background(), nil, os.Stdin, &out, &out) != 2 {
		t.Fatal("login accepted missing paths")
	}
}

func TestRenderSettingsCommand(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()

	var out bytes.Buffer

	args := []string{
		"render-settings",
		claudeFlag,
		accountFlag,
		"--exporter=" + filepath.Join(dir, "binary"),
		"--spool-dir=" + dir,
	}
	if sessionCommand(context.Background(), args, &out, slog.New(slog.DiscardHandler)) != 0 {
		t.Fatal("render failed")
	}

	if !bytes.Contains(out.Bytes(), []byte("CronCreate")) {
		t.Fatal("missing permissions")
	}
}

func TestSessionCommandRunsValidIdentity(t *testing.T) {
	t.Parallel()

	var out bytes.Buffer

	args := []string{runSubcommand, instanceFlag, aliasFileFlag, aliasRootFlag}
	if sessionCommand(context.Background(), args, &out, slog.New(slog.DiscardHandler)) != 1 {
		t.Fatal("run accepted a missing spool directory")
	}
}

var errWrite = errors.New("write failed")

type failingWriter struct{}

func (failingWriter) Write([]byte) (int, error) { return 0, errWrite }

func TestRenderSettingsWriteFailure(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()

	args := []string{
		renderSubcommand,
		claudeFlag,
		accountFlag,
		"--exporter=" + filepath.Join(dir, "binary"),
		"--spool-dir=" + dir,
	}
	if sessionCommand(context.Background(), args, failingWriter{}, slog.New(slog.DiscardHandler)) != 1 {
		t.Fatal("render ignored a write failure")
	}
}

const (
	loginCommandName = "login"
	loginRefused     = "login refused\n"
)

func TestRunCommandRoutesSessionCommands(t *testing.T) {
	t.Parallel()

	logger := slog.New(slog.DiscardHandler)

	for _, args := range [][]string{{loginCommandName, unknownFlag}, {sessionRoute}} {
		code, handled := runSessionCommand(context.Background(), args, io.Discard, logger)
		if !handled || code != 2 {
			t.Fatalf("command %v returned %d, %t", args, code, handled)
		}
	}
}

// The test swaps the process's stdin and stderr, so it can't run in parallel with other tests.
//
//nolint:paralleltest // The swapped files are process-wide.
func TestRunCommandPassesLoginArgumentsAfterTheCommandName(t *testing.T) {
	input, err := os.CreateTemp(t.TempDir(), "input")
	if err != nil {
		t.Fatal(err)
	}

	diagnostic, err := os.CreateTemp(t.TempDir(), "diagnostic")
	if err != nil {
		t.Fatal(err)
	}

	//nolint:reassign // The command reads these files by name, so the test replaces them for its own run.
	defer func(stdin, stderr *os.File) { os.Stdin, os.Stderr = stdin, stderr }(os.Stdin, os.Stderr)

	//nolint:reassign // The command reads these files by name, so the test replaces them for its own run.
	os.Stdin, os.Stderr = input, diagnostic
	logger := slog.New(slog.DiscardHandler)

	valid := append([]string{loginCommandName}, loginFixture(t, true)...)

	for _, testCase := range []struct {
		name string
		want string
		args []string
	}{
		{"valid arguments reach login", "login requires a terminal\n", valid},
		{"no arguments", loginRefused, []string{loginCommandName}},
	} {
		err = diagnostic.Truncate(0)
		if err != nil {
			t.Fatal(err)
		}

		_, err = diagnostic.Seek(0, io.SeekStart)
		if err != nil {
			t.Fatal(err)
		}

		code, handled := runSessionCommand(context.Background(), testCase.args, io.Discard, logger)

		got, readErr := os.ReadFile(diagnostic.Name())
		if readErr != nil {
			t.Fatal(readErr)
		}

		if !handled || code != 2 || string(got) != testCase.want {
			t.Errorf("%s: code %d, handled %t, diagnostic %q", testCase.name, code, handled, got)
		}
	}
}

func TestAccountFlagsSetEveryOption(t *testing.T) {
	t.Parallel()

	flags, options := sourceSessionFlags("sample", nil)
	args := []string{"--vendor=v", "--account=a", "--alias-file=f", "--alias-root=r", "--binary=b"}

	err := flags.Parse(args)
	if err != nil {
		t.Fatal(err)
	}

	want := session.Options{
		Vendor: "v", Account: "a", AliasFile: "f", Root: "r", Binary: "b",
		Exporter: "", SpoolDir: "", Prompt: "", Path: "",
	}
	if *options != want {
		t.Fatalf("options %+v", *options)
	}
}

func TestAccountFlagsDiscardParseOutput(t *testing.T) {
	t.Parallel()

	flags, _ := sourceSessionFlags("sample", nil)
	if flags.Output() != io.Discard {
		t.Fatal("flag errors reach the process streams")
	}
}

// loginFixture returns login flags for an approved alias. The alias has a work directory only when work is true.
func loginFixture(t *testing.T, work bool) []string {
	t.Helper()

	root, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}

	alias := filepath.Join(root, "claude-sample")

	err = os.Mkdir(alias, 0o700)
	if err != nil {
		t.Fatal(err)
	}

	if work {
		err = os.Mkdir(filepath.Join(alias, "work"), 0o700)
		if err != nil {
			t.Fatal(err)
		}
	}

	aliasFile := filepath.Join(root, "aliases")

	err = os.WriteFile(aliasFile, []byte("claude sample\n"), 0o600)
	if err != nil {
		t.Fatal(err)
	}

	return []string{claudeFlag, accountFlag, "--alias-file=" + aliasFile, "--alias-root=" + root}
}

func TestLoginCommandDiagnostics(t *testing.T) {
	t.Parallel()

	input, err := os.CreateTemp(t.TempDir(), "input")
	if err != nil {
		t.Fatal(err)
	}

	defer input.Close()

	valid := loginFixture(t, true)

	for _, testCase := range []struct {
		name string
		want string
		args []string
	}{
		{"valid arguments", "login requires a terminal\n", valid},
		{"unknown flag", loginRefused, append(slices.Clone(valid), unknownFlag)},
		{"exporter flag", loginRefused, append(slices.Clone(valid), "--exporter=/exporter")},
		{"spool directory flag", loginRefused, append(slices.Clone(valid), "--spool-dir=/spool")},
		{"positional argument", loginRefused, append(slices.Clone(valid), extraArgument)},
	} {
		var out, diagnostic bytes.Buffer

		code := loginCommand(context.Background(), testCase.args, input, &out, &diagnostic)
		if code != 2 || diagnostic.String() != testCase.want {
			t.Errorf("%s returned %d with diagnostic %q", testCase.name, code, diagnostic.String())
		}
	}
}

func TestRunCommandPassesLoginArguments(t *testing.T) {
	t.Parallel()

	args := append([]string{loginCommandName}, loginFixture(t, false)...)

	code, handled := runSessionCommand(context.Background(), args, io.Discard, slog.New(slog.DiscardHandler))
	if !handled || code != 2 {
		t.Fatalf("login returned %d, %t", code, handled)
	}
}

func TestRunCommandPassesSessionArguments(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()

	var out bytes.Buffer

	args := []string{
		sessionRoute,
		renderSubcommand,
		claudeFlag,
		accountFlag,
		"--exporter=" + filepath.Join(dir, "binary"),
		"--spool-dir=" + dir,
	}

	code, handled := runSessionCommand(context.Background(), args, &out, slog.New(slog.DiscardHandler))
	if !handled || code != 0 || out.Len() == 0 {
		t.Fatalf("session returned %d, %t with %d bytes", code, handled, out.Len())
	}
}

func TestRunCommandLeavesOtherArgumentsUnhandled(t *testing.T) {
	t.Parallel()

	for _, args := range [][]string{nil, {versionCommand, extraArgument}, {unknownCommand}} {
		code, handled := runSessionCommand(context.Background(), args, io.Discard, slog.New(slog.DiscardHandler))
		if handled || code != 0 {
			t.Fatalf("command %v returned %d, %t", args, code, handled)
		}
	}
}

func TestRuntimeRunReturnsHandledCode(t *testing.T) {
	t.Parallel()

	runner := Runtime{NewRegistry: nil, Registry: nil, NewProvider: nil, Usage: nil, ClaudeUsage: nil}

	code := runner.Run(context.Background(), []string{sessionRoute}, io.Discard, slog.New(slog.DiscardHandler))
	if code != 2 {
		t.Fatalf("session returned %d", code)
	}
}

func TestSessionCommandRefusesInvalidCompanions(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	companions := []string{aliasFileFlag, aliasRootFlag}
	renderArgs := []string{
		renderSubcommand, claudeFlag, accountFlag, "--exporter=" + filepath.Join(dir, "binary"), "--spool-dir=" + dir,
	}

	for _, args := range [][]string{
		append([]string{unknownCommand, instanceFlag}, companions...),
		append([]string{runSubcommand, instanceFlag}, append(companions, unknownFlag)...),
		append([]string{runSubcommand, instanceFlag}, append(companions, extraArgument)...),
		append([]string{runSubcommand, instanceFlag, claudeFlag}, companions...),
		append([]string{runSubcommand, instanceFlag, accountFlag}, companions...),
		append(slices.Clone(renderArgs), unknownFlag),
		append(slices.Clone(renderArgs), extraArgument),
	} {
		var out bytes.Buffer
		if sessionCommand(context.Background(), args, &out, slog.New(slog.DiscardHandler)) != 2 || out.Len() != 0 {
			t.Fatalf("accepted arguments: %v", args)
		}
	}

	var out bytes.Buffer

	args := []string{runSubcommand, instanceFlag, "--prompt=ping", aliasFileFlag, aliasRootFlag}
	if sessionCommand(context.Background(), args, &out, slog.New(slog.DiscardHandler)) != 1 {
		t.Fatal("run refused the prompt flag")
	}
}

// runLogged runs the session command through the route that supplies the shared logger and returns the exit code and
// the records the handler received.
func runLogged(t *testing.T, args []string) (int, []map[string]any) {
	t.Helper()

	var logs bytes.Buffer

	logger := slog.New(slog.NewJSONHandler(&logs, nil))
	code, handled := runSessionCommand(t.Context(), append([]string{sessionRoute}, args...), io.Discard, logger)
	require.True(t, handled)

	var records []map[string]any

	decoder := json.NewDecoder(&logs)
	for decoder.More() {
		var record map[string]any
		require.NoError(t, decoder.Decode(&record))

		records = append(records, record)
	}

	return code, records
}

func TestRunnerLogsStartAndFailure(t *testing.T) {
	t.Parallel()

	// A missing spool directory is a failure before the runner reaches any state.
	code, records := runLogged(t, []string{runSubcommand, instanceFlag, aliasFileFlag, aliasRootFlag})

	assert.Equal(t, 1, code)
	require.Len(t, records, 2)
	assert.Equal(t, "session started", records[0]["msg"])
	assert.Equal(t, "INFO", records[0]["level"])
	assert.Equal(t, "claude", records[0]["vendor"])
	assert.Equal(t, "sample", records[0]["source"])
	assert.Equal(t, "session failed", records[1]["msg"])
	assert.Equal(t, "ERROR", records[1]["level"])
	assert.Equal(t, "setup_failed", records[1]["reason"])
}

func TestRunnerLogsFinish(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	alias := filepath.Join(dir, "root", "claude-sample")
	require.NoError(t, os.MkdirAll(filepath.Join(alias, "work"), 0o700))

	// An allow list that doesn't name the alias ends the session on purpose.
	allowList := filepath.Join(dir, "aliases")
	require.NoError(t, os.WriteFile(allowList, nil, 0o600))

	code, records := runLogged(t, []string{
		runSubcommand, instanceFlag, "--alias-file=" + allowList, "--alias-root=" + filepath.Join(dir, "root"),
		"--exporter=" + filepath.Join(dir, "binary"), "--spool-dir=" + dir,
	})

	assert.Equal(t, 0, code)
	require.Len(t, records, 2)
	assert.Equal(t, "session started", records[0]["msg"])
	assert.Equal(t, "session finished", records[1]["msg"])
	assert.Equal(t, "INFO", records[1]["level"])
	assert.Equal(t, "not_approved", records[1]["reason"])
}

func TestRunnerLogsFailureReason(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	alias := filepath.Join(dir, "root", "claude-sample")
	require.NoError(t, os.MkdirAll(filepath.Join(alias, "work"), 0o700))

	// A missing allow list is an approval read that failed, which is a failure of the session.
	code, records := runLogged(t, []string{
		runSubcommand, instanceFlag, "--alias-file=" + filepath.Join(dir, "missing"),
		"--alias-root=" + filepath.Join(dir, "root"), "--exporter=" + filepath.Join(dir, "binary"),
		"--spool-dir=" + dir,
	})

	assert.Equal(t, 1, code)
	require.Len(t, records, 2)
	assert.Equal(t, "session failed", records[1]["msg"])
	assert.Equal(t, "ERROR", records[1]["level"])
	assert.Equal(t, "approval_unavailable", records[1]["reason"])
}
