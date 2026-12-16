// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package spool //nolint:testpackage // Exercise read errors through the private reader.

import (
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"testing"
	"time"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/capacity"
)

const (
	claudeVendor = "claude"
	invalidClass = "invalid"
)

var _ error = syscall.Errno(0)

func sample() Snapshot {
	return Snapshot{
		Vendor:     claudeVendor,
		Account:    "work",
		ObservedAt: time.Unix(100000, 0).UTC(),
		Data:       json.RawMessage(`{"five_hour":null}`),
	}
}

func TestIdentity(t *testing.T) {
	t.Parallel()

	for _, vendor := range []string{claudeVendor, "agy", "codex"} {
		for _, account := range []string{"a", "0", "work_2-a", strings.Repeat("a", 32)} {
			assert.True(t, ValidIdentity(vendor, account))
		}
	}

	for _, account := range []string{
		"", "@", "work@", "UPPER", "-work", "_work", "a.b", "a b", "é", "../work",
		strings.Repeat("a", 33),
	} {
		assert.False(t, ValidIdentity(claudeVendor, account))
	}

	assert.False(t, ValidIdentity("unknown", "work"))
}

// runWriteTestInChild keeps the process-wide umask and file size limit local to each test.
func runWriteTestInChild(t *testing.T) bool {
	t.Helper()

	const childEnv = "AGENT_CAPACITY_TEST_SPOOL_WRITE"
	if os.Getenv(childEnv) == "1" {
		return false
	}

	executable, err := os.Executable()
	require.NoError(t, err)

	child := exec.CommandContext(t.Context(), executable, "-test.run=^"+t.Name()+"$")

	child.Env = append(os.Environ(), childEnv+"=1")
	output, err := child.CombinedOutput()
	require.NoError(t, err, "%s", output)

	return true
}

func TestWriteAtomic(t *testing.T) {
	t.Parallel()

	if runWriteTestInChild(t) {
		return
	}

	dir := filepath.Join(t.TempDir(), "spool")
	snapshot := sample()
	snapshot.ObservedAt = snapshot.ObservedAt.In(time.FixedZone("offset", 3600))
	require.NoError(t, Write(dir, snapshot))
	path := filepath.Join(dir, "claude-work.json")
	old, err := os.Open(path)
	require.NoError(t, err)

	defer old.Close()

	mask := syscall.Umask(0o200)

	t.Cleanup(func() { syscall.Umask(mask) })

	snapshot.Data = json.RawMessage(`{"seven_day":null}`)
	require.NoError(t, Write(dir, snapshot))

	stored, err := os.ReadFile(path)
	require.NoError(t, err)

	const expected = `{"observed_at":"1970-01-02T03:46:40Z","vendor":"claude","account":"work","data":{"seven_day":null}}`

	if string(stored) != expected {
		t.Fatalf("stored snapshot = %q, want %q", stored, expected)
	}

	var previous Snapshot
	require.NoError(t, json.NewDecoder(old).Decode(&previous))
	assert.JSONEq(t, `{"five_hour":null}`, string(previous.Data))

	got, failures, err := Read(dir, claudeVendor)
	require.NoError(t, err)
	assert.Empty(t, failures)

	snapshot.ObservedAt = snapshot.ObservedAt.UTC()
	assert.Equal(t, []Snapshot{snapshot}, got)

	info, err := os.Stat(path)
	require.NoError(t, err)

	assert.Equal(t, os.FileMode(0o600), info.Mode().Perm())

	info, err = os.Stat(dir)
	require.NoError(t, err)

	assert.Equal(t, os.FileMode(0o700), info.Mode().Perm())

	entries, err := os.ReadDir(dir)
	require.NoError(t, err)
	require.Len(t, entries, 1)
	assert.Equal(t, "claude-work.json", entries[0].Name())
}

func TestWritePreservesSnapshotOnWriteFailure(t *testing.T) {
	t.Parallel()

	if runWriteTestInChild(t) {
		return
	}

	dir := t.TempDir()
	snapshot := sample()
	require.NoError(t, Write(dir, snapshot))
	path := filepath.Join(dir, "claude-work.json")
	before, err := os.ReadFile(path)
	require.NoError(t, err)

	var limit syscall.Rlimit
	require.NoError(t, syscall.Getrlimit(syscall.RLIMIT_FSIZE, &limit))
	t.Cleanup(func() { require.NoError(t, syscall.Setrlimit(syscall.RLIMIT_FSIZE, &limit)) })

	small := limit
	small.Cur = 1
	require.NoError(t, syscall.Setrlimit(syscall.RLIMIT_FSIZE, &small))

	snapshot.Data = json.RawMessage(`{"seven_day":null}`)
	require.ErrorIs(t, Write(dir, snapshot), syscall.EFBIG)

	after, err := os.ReadFile(path)
	require.NoError(t, err)
	assert.Equal(t, before, after)

	info, err := os.Stat(path)
	require.NoError(t, err)
	assert.Equal(t, os.FileMode(0o600), info.Mode().Perm())

	entries, err := os.ReadDir(dir)
	require.NoError(t, err)
	assert.Len(t, entries, 1)
}

func TestWriteFailures(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	require.ErrorIs(t, Write("", sample()), ErrDirectory)
	invalid := sample()
	invalid.Account = "@"
	require.ErrorIs(t, Write(dir, invalid), capacity.ErrInvalidReading)
	invalid = sample()
	invalid.ObservedAt = time.Time{}
	require.ErrorIs(t, Write(dir, invalid), capacity.ErrInvalidReading)
	invalid = sample()
	invalid.Kind = "unknown"
	require.ErrorIs(t, Write(dir, invalid), capacity.ErrInvalidReading)
	invalid = sample()
	invalid.Data = json.RawMessage(`{`)
	require.ErrorIs(t, Write(dir, invalid), capacity.ErrInvalidReading)
	file := filepath.Join(dir, "file")
	require.NoError(t, os.WriteFile(file, nil, 0o600))
	require.Error(t, Write(file, sample()))
	require.NoError(t, os.Mkdir(filepath.Join(dir, "claude-work.json"), 0o700))
	require.Error(t, Write(dir, sample()))
	entries, err := os.ReadDir(dir)
	require.NoError(t, err)
	assert.Len(t, entries, 2)
}

func TestRead(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	require.NoError(t, Write(dir, sample()))

	for _, name := range []string{"other.json", "claude-work.tmp", ".snapshot-unused"} {
		require.NoError(t, os.WriteFile(filepath.Join(dir, name), []byte(`{`), 0o600))
	}

	for _, data := range []string{
		`{`, `null`, `{"vendor":"claude","account":"@"}`,
		`{"vendor":"agy","account":"work","observed_at":"1970-01-02T03:46:40Z","data":{}}`,
		`{"vendor":"claude","account":"other","observed_at":"1970-01-02T03:46:40Z","data":{}}`,
		`{"vendor":"claude","account":"bad","data":{}}`,
		`{"vendor":"claude","account":"bad","observed_at":"1970-01-02T03:46:40Z"}`,
		`{"vendor":"claude","account":"bad","observed_at":"1970-01-02T03:46:40Z","data":{},"kind":"unknown"}`,
	} {
		require.NoError(t, os.WriteFile(filepath.Join(dir, "claude-bad.json"), []byte(data), 0o600))
		got, failures, err := Read(dir, claudeVendor)
		require.NoError(t, err)
		assert.Equal(t, []Snapshot{sample()}, got)
		assert.Equal(t, []string{invalidClass}, failures)
	}

	require.NoError(t, os.Mkdir(filepath.Join(dir, "claude-directory.json"), 0o700))
	_, failures, err := Read(dir, claudeVendor)
	require.NoError(t, err)

	assert.Equal(t, []string{invalidClass, "read"}, failures)
	got, failures, err := Read(filepath.Join(dir, "missing"), claudeVendor)
	require.NoError(t, err)
	assert.Nil(t, got)
	assert.Nil(t, failures)

	_, _, err = Read("", claudeVendor)
	require.ErrorIs(t, err, ErrDirectory)
	_, _, err = Read(filepath.Join(dir, "other.json"), claudeVendor)
	require.Error(t, err)
}

func TestReadIdentity(t *testing.T) {
	t.Parallel()

	for _, testCase := range []struct{ name, vendor, account string }{
		{"claude-@.json", claudeVendor, "@"},
		{"claude-bad-work.json", "claude-bad", "work"},
	} {
		dir := t.TempDir()
		snapshot := sample()
		snapshot.Vendor = testCase.vendor
		snapshot.Account = testCase.account
		data, err := json.Marshal(snapshot)
		require.NoError(t, err)
		require.NoError(t, os.WriteFile(filepath.Join(dir, testCase.name), data, 0o600))
		got, failures, err := Read(dir, claudeVendor)
		require.NoError(t, err)
		assert.Nil(t, got)
		assert.Equal(t, []string{invalidClass}, failures)
	}
}

func TestFilesystemErrors(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	file := filepath.Join(dir, "file")
	require.NoError(t, os.WriteFile(file, nil, 0o600))

	var cause *os.PathError

	err := Write(file, sample())
	require.ErrorAs(t, err, &cause)
	_, _, err = Read(file, claudeVendor)
	require.ErrorAs(t, err, &cause)
	_, err = readFile(dir, "missing.json")
	require.ErrorIs(t, err, os.ErrNotExist)
}
