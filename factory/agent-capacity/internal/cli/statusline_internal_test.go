// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/capacity"
	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/spool"
)

const (
	claudeVendor   = "claude"
	claudeFlag     = "--vendor=claude"
	workAccount    = "work"
	workFlag       = "--source=" + workAccount
	apiKindFlag    = "--source-kind=api"
	emptyLimits    = `{"rate_limits":{}}`
	inputLimit     = 1048576
	unknownFlag    = "--unknown"
	captureFailure = "statusline capture failed"
)

func TestCapture(t *testing.T) {
	t.Parallel()

	for _, testCase := range []struct{ vendor, input, want string }{
		{
			claudeVendor,
			`{"rate_limits":{"seven_day":{"used_percentage":10,"resets_at":200000}},"private":"discard"}`,
			`{"seven_day":{"used_percentage":10,"resets_at":200000}}`,
		},
		{claudeVendor, `{"rate_limits":null}`, `null`},
		{claudeVendor, `{"private":"discard"}`, ""},
		{claudeVendor, `null`, ""},
	} {
		dir := filepath.Join(t.TempDir(), "spool")
		now := time.Unix(100000, 0).In(time.FixedZone("offset", 3600))
		require.NoError(
			t,
			capture(
				[]string{"--vendor=" + testCase.vendor, workFlag, apiKindFlag, "--spool-dir=" + dir},
				strings.NewReader(testCase.input),
				now,
				nil,
			),
		)
		got, failures, err := spool.Read(dir, testCase.vendor)
		require.NoError(t, err)
		assert.Empty(t, failures)

		if testCase.want == "" {
			assert.Nil(t, got)

			_, err = os.Stat(dir)
			require.ErrorIs(t, err, os.ErrNotExist)

			continue
		}

		require.Len(t, got, 1)
		assert.Equal(t, testCase.vendor, got[0].Vendor)
		assert.Equal(t, "work", got[0].Account)
		assert.Equal(t, now.UTC(), got[0].ObservedAt)
		assert.JSONEq(t, testCase.want, string(got[0].Data))
		data, err := os.ReadFile(filepath.Join(dir, testCase.vendor+"-work.json"))
		require.NoError(t, err)
		assert.Contains(t, string(data), `"kind":"api"`)
		assert.NotContains(t, string(data), "private")
		assert.NotContains(t, string(data), "discard")
	}
}

func TestCaptureRetainsFiveHour(t *testing.T) {
	t.Parallel()

	const (
		both = `{"rate_limits":{"five_hour":{"used_percentage":20,"resets_at":30000},` +
			`"seven_day":{"used_percentage":10,"resets_at":900000}}}`
		partial = `{"rate_limits":{"seven_day":{"used_percentage":12,"resets_at":900000},"five_hour":null}}`
	)

	dir := filepath.Join(t.TempDir(), "spool")
	args := []string{claudeFlag, workFlag, "--spool-dir=" + dir}
	first := time.Unix(10000, 0)

	require.NoError(t, capture(args, strings.NewReader(both), first, nil))
	require.NoError(t, capture(args, strings.NewReader(partial), first.Add(time.Hour), nil))

	got, failures, err := spool.Read(dir, claudeVendor)
	require.NoError(t, err)
	assert.Empty(t, failures)
	require.Len(t, got, 1)
	assert.JSONEq(
		t,
		`{"five_hour":{"used_percentage":20,"resets_at":30000},"seven_day":{"used_percentage":12,"resets_at":900000}}`,
		string(got[0].Data),
	)
	assert.Equal(t, first.Add(time.Hour).UTC(), got[0].ObservedAt)
	assert.Equal(t, map[string]time.Time{"five_hour": first.UTC()}, got[0].WindowObservedAt)

	// Another partial capture keeps the original observation time.
	require.NoError(t, capture(args, strings.NewReader(partial), first.Add(2*time.Hour), nil))

	got, _, err = spool.Read(dir, claudeVendor)
	require.NoError(t, err)
	require.Len(t, got, 1)
	assert.Equal(t, map[string]time.Time{"five_hour": first.UTC()}, got[0].WindowObservedAt)

	// Past the window length the retained reading expires.
	require.NoError(t, capture(args, strings.NewReader(partial), first.Add(5*time.Hour+time.Second), nil))

	got, _, err = spool.Read(dir, claudeVendor)
	require.NoError(t, err)
	require.Len(t, got, 1)
	assert.JSONEq(t, `{"five_hour":null,"seven_day":{"used_percentage":12,"resets_at":900000}}`, string(got[0].Data))
	assert.Empty(t, got[0].WindowObservedAt)
}

func TestCaptureRetainEdges(t *testing.T) {
	t.Parallel()

	dir := filepath.Join(t.TempDir(), "spool")
	args := []string{claudeFlag, workFlag, "--spool-dir=" + dir}
	first := time.Unix(10000, 0)
	held := json.RawMessage(`{"five_hour":{"used_percentage":20,"resets_at":30000},"seven_day":null}`)

	for _, account := range []string{"other", workAccount} {
		require.NoError(t, spool.Write(dir, spool.Snapshot{
			Vendor: claudeVendor, Account: account, ObservedAt: first, Data: held,
		}))
	}

	// A capture without the windows keeps the held reading, not a null one.
	require.NoError(t, capture(args, strings.NewReader(`{"rate_limits":{}}`), first.Add(time.Hour), nil))

	got, _, err := spool.Read(dir, claudeVendor)
	require.NoError(t, err)
	require.Len(t, got, 2)

	for _, snapshot := range got {
		if snapshot.Account == workAccount {
			assert.JSONEq(t, `{"five_hour":{"used_percentage":20,"resets_at":30000}}`, string(snapshot.Data))
		}
	}

	apiArgs := []string{claudeFlag, workFlag, "--spool-dir=" + dir, apiKindFlag}
	require.NoError(t, capture(apiArgs, strings.NewReader(emptyLimits), first.Add(time.Hour), nil))

	got, _, err = spool.Read(dir, claudeVendor)
	require.NoError(t, err)
	require.Len(t, got, 2)
	assert.Equal(t, capacity.API, got[1].Kind)
	assert.JSONEq(t, `{}`, string(got[1].Data))

	// A subtree that is not an object is stored as it came.
	require.NoError(t, capture(args, strings.NewReader(`{"rate_limits":[]}`), first.Add(2*time.Hour), nil))

	// A previous snapshot that is not an object retains nothing.
	require.NoError(t, spool.Write(dir, spool.Snapshot{
		Vendor: claudeVendor, Account: workAccount, ObservedAt: first, Data: json.RawMessage(`[]`),
	}))
	require.NoError(t, capture(args, strings.NewReader(`{"rate_limits":{}}`), first.Add(time.Hour), nil))
}

type failedInput struct{}

func (failedInput) Read([]byte) (int, error) { return 0, errors.ErrUnsupported }

func TestCaptureFailures(t *testing.T) {
	t.Setenv("AGENT_CAPACITY_SPOOL_DIR", "")
	dir := t.TempDir()

	args := []string{claudeFlag, workFlag, "--spool-dir=" + dir}
	for _, input := range []io.Reader{
		strings.NewReader(`{`), strings.NewReader(`[]`), strings.NewReader(`{} {}`),
		strings.NewReader(strings.Repeat(" ", inputLimit+1)),
	} {
		require.ErrorIs(t, capture(args, input, time.Now(), nil), capacity.ErrInvalidReading)
	}

	for _, invalidArgs := range [][]string{
		{unknownFlag},
		{claudeFlag, workFlag, "extra"},
		{"--vendor=invalid", workFlag},
		{claudeFlag, "--account=work@"},
		{claudeFlag, workFlag, "--source-kind=unknown"},
	} {
		require.ErrorIs(
			t,
			capture(
				append([]string{"--spool-dir=" + dir}, invalidArgs...),
				strings.NewReader(emptyLimits),
				time.Now(),
				nil,
			),
			capacity.ErrInvalidReading,
		)
	}

	require.ErrorIs(t, capture(args, failedInput{}, time.Now(), nil), errors.ErrUnsupported)

	blocked := filepath.Join(dir, "file")
	require.NoError(t, os.WriteFile(blocked, nil, 0o600))

	var cause *os.PathError

	require.ErrorAs(t, capture(
		[]string{claudeFlag, workFlag, "--spool-dir=" + blocked},
		strings.NewReader(emptyLimits), time.Now(),
		nil,
	), &cause)
	require.NoError(t, os.Remove(blocked))

	minimal := []string{claudeFlag, workFlag}
	require.ErrorIs(t, capture(minimal, strings.NewReader(`{}`), time.Now(), nil), spool.ErrDirectory)

	entries, err := os.ReadDir(dir)
	require.NoError(t, err)
	assert.Empty(t, entries)

	boundary := emptyLimits
	boundary += strings.Repeat(" ", inputLimit-len(boundary))
	require.NoError(t, capture(args, strings.NewReader(boundary), time.Now(), nil))
	oversized := bytes.NewBufferString(boundary + "  ")
	require.ErrorIs(t, capture(args, oversized, time.Now(), nil), capacity.ErrInvalidReading)
	assert.Equal(t, 1, oversized.Len())
}

func TestSpoolConfiguration(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("AGENT_CAPACITY_SPOOL_DIR", dir)

	got, err := parseServe([]string{serveCommand}, nil)
	require.NoError(t, err)
	assert.Equal(t, dir, got.spoolDir)
	got, err = parseServe([]string{serveCommand, "--spool-dir=explicit"}, nil)
	require.NoError(t, err)
	assert.Equal(t, "explicit", got.spoolDir)
	require.NoError(
		t,
		capture([]string{claudeFlag, workFlag}, strings.NewReader(emptyLimits), time.Now(), nil),
	)

	gotSnapshots, _, err := spool.Read(dir, claudeVendor)
	require.NoError(t, err)
	require.Len(t, gotSnapshots, 1)
	t.Setenv("AGENT_CAPACITY_SPOOL_DIR", "")

	var out, logs bytes.Buffer

	runtime := Runtime{Registry: nil, NewRegistry: nil, NewProvider: nil, Usage: nil, ClaudeUsage: nil}
	assert.Equal(
		t,
		1,
		runtime.Run(t.Context(), []string{serveCommand}, &out, slog.New(slog.NewJSONHandler(&logs, nil))),
	)
	assert.Empty(t, out.String())
	assert.Contains(t, logs.String(), `"msg":"spool directory is required"`)
}

func TestStatuslineProcess(t *testing.T) {
	t.Parallel()

	executable, err := os.Executable()
	require.NoError(t, err)
	blocked := filepath.Join(t.TempDir(), "file")
	require.NoError(t, os.WriteFile(blocked, nil, 0o600))

	for _, testCase := range []struct {
		input, message, class string
		args                  []string
	}{
		{args: []string{claudeFlag, workFlag, "--spool-dir=" + t.TempDir()}, input: emptyLimits, message: "", class: ""},
		{
			args: []string{"--vendor=agy", workFlag, "--spool-dir=" + t.TempDir()}, input: `{}`,
			message: captureFailure, class: invalidClass,
		},
		{
			args: []string{claudeFlag, workFlag, "--spool-dir=" + t.TempDir()}, input: `{`,
			message: captureFailure, class: invalidClass,
		},
		{
			args: []string{claudeFlag, "--source=@", "--spool-dir=" + t.TempDir()}, input: `{}`,
			message: captureFailure, class: invalidClass,
		},
		{
			args: []string{unknownFlag}, input: `{}`,
			message: captureFailure, class: invalidClass,
		},
		{args: []string{claudeFlag, workFlag}, input: `{}`, message: "spool directory is required", class: readClass},
		{
			args: []string{claudeFlag, workFlag, "--spool-dir=" + blocked}, input: emptyLimits,
			message: captureFailure, class: readClass,
		},
	} {
		command := exec.CommandContext(t.Context(), executable, append([]string{"statusline"}, testCase.args...)...)
		command.Env = append(os.Environ(), processTest+"=1", "AGENT_CAPACITY_SPOOL_DIR=")
		command.Stdin = strings.NewReader(testCase.input)

		var out, logs bytes.Buffer

		command.Stdout = &out
		command.Stderr = &logs
		require.NoError(t, command.Run())
		assert.Empty(t, out.String())

		if testCase.message == "" {
			assert.Empty(t, logs.String())

			continue
		}

		decoder := json.NewDecoder(&logs)

		var entry map[string]any
		require.NoError(t, decoder.Decode(&entry))
		assert.Equal(t, testCase.message, entry["msg"])
		assert.Equal(t, testCase.class, entry["class"])
		assert.Len(t, entry, 4)

		var trailing any
		require.ErrorIs(t, decoder.Decode(&trailing), io.EOF)
	}
}

func TestStatusline(t *testing.T) {
	t.Setenv("AGENT_CAPACITY_SPOOL_DIR", "")

	for _, args := range [][]string{
		{claudeFlag, workFlag, "--spool-dir=" + t.TempDir()},
		{claudeFlag, workFlag},
		{unknownFlag},
	} {
		var logs bytes.Buffer

		logger := slog.New(slog.NewJSONHandler(&logs, nil))
		assert.Equal(t, 0, statusline(t.Context(), args, strings.NewReader(emptyLimits), logger))
	}

	var out, logs bytes.Buffer

	dir := t.TempDir()
	logger := slog.New(slog.NewJSONHandler(&logs, nil))
	assert.Equal(t, 0, statusline(t.Context(), []string{claudeFlag, "--account=legacy", "--spool-dir=" + dir},
		strings.NewReader(emptyLimits), logger))
	assert.Contains(t, logs.String(), `"level":"WARN","msg":"--account is deprecated; use --source"`)
	assert.FileExists(t, filepath.Join(dir, "claude-legacy.json"))
	logs.Reset()

	runtime := Runtime{Registry: nil, NewRegistry: nil, NewProvider: nil, Usage: nil, ClaudeUsage: nil}
	assert.Equal(
		t,
		0,
		runtime.Run(t.Context(), []string{"statusline"}, &out, slog.New(slog.NewJSONHandler(&logs, nil))),
	)
	assert.Empty(t, out.String())
	assert.Contains(t, logs.String(), `"msg":"`+captureFailure+`"`)
}
