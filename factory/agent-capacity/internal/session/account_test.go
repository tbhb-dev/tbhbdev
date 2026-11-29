// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package session_test

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/session"
)

func mustTest(t *testing.T, err error) {
	t.Helper()

	if err != nil {
		t.Fatal(err)
	}
}

func TestStatusLineCommandQuoting(t *testing.T) {
	t.Parallel()

	data, err := session.RenderSettings("claude", "sample", "/opt/it's/agent", "/var/spool dir/it's")
	mustTest(t, err)

	var settings struct {
		StatusLine struct {
			Command string `json:"command"`
		} `json:"statusLine"`
	}
	mustTest(t, json.Unmarshal(data, &settings))

	wantCommand := `'/opt/it'"'"'s/agent' statusline --vendor=claude '--account=sample' ` +
		`'--spool-dir=/var/spool dir/it'"'"'s'`
	if settings.StatusLine.Command != wantCommand {
		t.Fatal(settings.StatusLine.Command)
	}
}

func TestRunForwardsClaudeAccounts(t *testing.T) {
	const accounts = `{"00000000-0000-4000-8000-000000000001":"sample"}`

	t.Setenv("AGENT_CAPACITY_CLAUDE_ACCOUNTS", accounts)

	dir, err := filepath.EvalSymlinks(t.TempDir())
	mustTest(t, err)

	aliasDir := filepath.Join(dir, "claude-sample")
	spoolDir := filepath.Join(dir, "spool")

	for _, sub := range []string{
		aliasDir, filepath.Join(aliasDir, "work"), filepath.Join(aliasDir, "home"),
		filepath.Join(aliasDir, "config"), spoolDir,
	} {
		mustTest(t, os.Mkdir(sub, 0o700))
	}

	exporter := filepath.Join(dir, "agent-capacity")

	rendered, err := session.RenderSettings("claude", "sample", exporter, spoolDir)
	mustTest(t, err)
	mustTest(t, os.WriteFile(filepath.Join(aliasDir, "config", "settings.json"), rendered, 0o600))

	aliasFile := filepath.Join(dir, "approved")
	mustTest(t, os.WriteFile(aliasFile, []byte("claude sample\n"), 0o600))

	captured := filepath.Join(dir, "captured")
	script := "#!/bin/sh\nprintf '%s' \"$AGENT_CAPACITY_CLAUDE_ACCOUNTS\" > '" + captured + "'\nexit 0\n"
	mustTest(t, os.WriteFile(filepath.Join(aliasDir, "work", "auth"), []byte(script), 0o600))

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()

	runner := session.Runner{
		Options: session.Options{
			Vendor:    "claude",
			Account:   "sample",
			AliasFile: aliasFile,
			Root:      dir,
			Binary:    "/bin/sh",
			Exporter:  exporter,
			SpoolDir:  spoolDir,
			Prompt:    "ping",
		},
		Clock: nil,
	}

	done := make(chan int, 1)
	go func() {
		done <- runner.Run(ctx)
	}()

	deadline := time.Now().Add(5 * time.Second)
	for time.Now().Before(deadline) {
		data, readErr := os.ReadFile(captured)
		if readErr == nil && string(data) == accounts {
			cancel()
			<-done

			return
		}

		time.Sleep(10 * time.Millisecond)
	}

	cancel()
	<-done
	t.Fatal("child process did not receive AGENT_CAPACITY_CLAUDE_ACCOUNTS")
}
