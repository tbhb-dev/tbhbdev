// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hookio_test

import (
	"bytes"
	"encoding/json"
	"errors"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/hookio"
)

const (
	claudePayload = `{"hook_event_name":"PreToolUse","tool_name":"Bash","tool_input":{"command":"ls"},"cwd":"/work"}`
	agyPayload    = `{"toolCall":{"name":"run_command","args":{"CommandLine":"ls"}},"workspacePaths":["/work","/other"]}`
)

func TestDecode(t *testing.T) {
	t.Parallel()

	tests := []struct {
		name    string
		harness hookio.Harness
		input   string
		want    hookio.Event
	}{
		{"claude", hookio.Claude, claudePayload, hookio.Event{Tool: "Bash", Command: "ls", Cwd: "/work"}},
		{"codex", hookio.Codex, claudePayload, hookio.Event{Tool: "Bash", Command: "ls", Cwd: "/work"}},
		{"antigravity", hookio.Antigravity, agyPayload, hookio.Event{Tool: "run_command", Command: "ls", Cwd: "/work"}},
		{"antigravity top-level tool", hookio.Antigravity, `{"toolName":"x","cwd":"/c"}`, hookio.Event{Tool: "x", Cwd: "/c"}},
		{"claude file tool", hookio.Claude, `{"tool_name":"Write","tool_input":{"file_path":"/a/b.md"}}`, hookio.Event{Tool: "Write", Path: "/a/b.md"}},
		{"antigravity edit", hookio.Antigravity, `{"toolCall":{"name":"write_to_file","args":{"TargetFile":"/a/b.md"}}}`, hookio.Event{Tool: "write_to_file", Path: "/a/b.md"}},
		{"empty object", hookio.Claude, `{}`, hookio.Event{}},
		{"wrong field types", hookio.Claude, `{"tool_name":1,"tool_input":[],"cwd":{}}`, hookio.Event{}},
		{"empty workspaces", hookio.Antigravity, `{"workspacePaths":[]}`, hookio.Event{}},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()

			got, err := hookio.Decode(tt.harness, strings.NewReader(tt.input))
			if err != nil || got != tt.want {
				t.Fatalf("Decode = %+v, %v; want %+v", got, err, tt.want)
			}
		})
	}
}

func TestDecodeErrors(t *testing.T) {
	t.Parallel()

	for _, in := range []string{"", "  ", "{", "[]", "null", "7", `"x"`} {
		_, err := hookio.Decode(hookio.Claude, strings.NewReader(in))
		if !errors.Is(err, hookio.ErrMalformed) {
			t.Errorf("Decode(%q) error = %v, want ErrMalformed", in, err)
		}
	}

	big := `{"cwd":"` + strings.Repeat("a", hookio.MaxPayload) + `"}`

	_, err := hookio.Decode(hookio.Claude, strings.NewReader(big))
	if !errors.Is(err, hookio.ErrTooLarge) {
		t.Errorf("oversize error = %v, want ErrTooLarge", err)
	}

	_, err = hookio.Decode(hookio.Harness(99), strings.NewReader("{}"))
	if !errors.Is(err, hookio.ErrUnknownHarness) {
		t.Errorf("unknown harness error = %v, want ErrUnknownHarness", err)
	}
}

func TestReadFailClosed(t *testing.T) {
	t.Parallel()

	want := map[hookio.Harness]string{
		hookio.Claude:      `{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"hook input could not be read"}}`,
		hookio.Codex:       `{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"hook input could not be read"}}`,
		hookio.Antigravity: `{"decision":"deny","reason":"hook input could not be read"}`,
	}

	for harness, reply := range want {
		var out bytes.Buffer

		_, err := hookio.Read(harness, strings.NewReader("{oops"), &out, true)
		if !errors.Is(err, hookio.ErrMalformed) {
			t.Fatalf("harness %d: error = %v", harness, err)
		}

		if strings.TrimSpace(out.String()) != reply || !json.Valid(out.Bytes()) {
			t.Errorf("harness %d: reply = %q, want %q", harness, out.String(), reply)
		}
	}
}

func TestReadFailOpenAndSuccess(t *testing.T) {
	t.Parallel()

	var out bytes.Buffer

	if _, err := hookio.Read(hookio.Claude, strings.NewReader("{oops"), &out, false); err == nil || out.Len() != 0 {
		t.Errorf("fail-open: err = %v, output %q", err, out.String())
	}

	event, err := hookio.Read(hookio.Claude, strings.NewReader(claudePayload), &out, true)
	if err != nil || event.Tool != "Bash" || out.Len() != 0 {
		t.Errorf("success: %+v, %v, output %q", event, err, out.String())
	}
}

func fuzzHarness(f *testing.F, harness hookio.Harness, seeds ...string) {
	f.Helper()

	for _, seed := range append(seeds, "", "{", "[]", "null", `{"cwd":null}`, `{"toolCall":7}`, "\x00\xff") {
		f.Add([]byte(seed))
	}

	f.Fuzz(func(t *testing.T, data []byte) {
		var out bytes.Buffer

		_, err := hookio.Read(harness, bytes.NewReader(data), &out, true)
		if err != nil && !json.Valid(out.Bytes()) {
			t.Fatalf("decode failed (%v) without a valid block reply: %q", err, out.Bytes())
		}

		if err == nil && out.Len() != 0 {
			t.Fatalf("decoded payload wrote a reply: %q", out.Bytes())
		}
	})
}

func FuzzClaude(f *testing.F) { fuzzHarness(f, hookio.Claude, claudePayload) }

func FuzzCodex(f *testing.F) {
	fuzzHarness(f, hookio.Codex, `{"hook_event_name":"PreToolUse","tool_name":"apply_patch","tool_input":{"command":"x"},"cwd":"/w"}`)
}

func FuzzAntigravity(f *testing.F) { fuzzHarness(f, hookio.Antigravity, agyPayload) }
