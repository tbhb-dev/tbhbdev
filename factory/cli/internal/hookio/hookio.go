// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package hookio decodes harness hook payloads from stdin into one typed
// event and writes the block reply each harness protocol expects.
package hookio

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
)

// MaxPayload is the most stdin bytes a hook payload may hold.
const MaxPayload = 1 << 20

const blockReason = "hook input could not be read"

// Harness names the agent harness that sent a payload.
type Harness int

// The supported harnesses. Claude and Codex share one payload shape.
const (
	Claude Harness = iota
	Codex
	Antigravity
)

var (
	// ErrMalformed marks stdin that is not one JSON object.
	ErrMalformed = errors.New("hook payload is not a JSON object")
	// ErrTooLarge marks stdin over MaxPayload bytes.
	ErrTooLarge = errors.New("hook payload is too large")
	// ErrUnknownHarness marks a Harness value this package does not know.
	ErrUnknownHarness = errors.New("unknown harness")
)

// Event is the part of a hook payload the guards read. A field the payload
// lacks, or holds with another type, is empty.
type Event struct {
	Tool    string
	Command string
	Path    string
	Cwd     string
}

// claudePathKeys and antigravityPathKeys list the tool input fields that name the edited file.
var (
	claudePathKeys = []string{"file_path", "notebook_path", "path"}
	antigravityPathKeys = []string{
		"Path", "TargetFile", "AbsolutePath", "target_file", "file_path", "filePath", "path",
	}
)

// Decode reads one payload for harness from r. It returns an Event or an
// error; no input makes it panic.
func Decode(harness Harness, r io.Reader) (Event, error) {
	if harness < Claude || harness > Antigravity {
		return Event{}, fmt.Errorf("%w: %d", ErrUnknownHarness, harness)
	}

	data, err := io.ReadAll(io.LimitReader(r, MaxPayload+1))
	if err != nil {
		return Event{}, fmt.Errorf("read hook payload: %w", err)
	}

	if len(data) > MaxPayload {
		return Event{}, ErrTooLarge
	}

	var fields map[string]any
	if err := json.Unmarshal(data, &fields); err != nil || fields == nil {
		return Event{}, ErrMalformed
	}

	if harness == Antigravity {
		return antigravityEvent(fields), nil
	}

	input, _ := fields["tool_input"].(map[string]any)

	return Event{
		Tool: str(fields["tool_name"]), Command: str(input["command"]),
		Path: firstString(input, claudePathKeys), Cwd: str(fields["cwd"]),
	}, nil
}

// Read decodes a payload and, when it fails in a failClosed hook, writes the
// harness's block reply to w. The error is returned either way.
func Read(harness Harness, r io.Reader, w io.Writer, failClosed bool) (Event, error) {
	event, err := Decode(harness, r)
	if err != nil && failClosed {
		err = errors.Join(err, Deny(harness, w, blockReason))
	}

	return event, err
}

// Deny writes the reply that blocks the tool call with reason, in the harness's own protocol.
func Deny(harness Harness, w io.Writer, reason string) error {
	reply := map[string]any{"hookSpecificOutput": map[string]any{
		"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason,
	}}
	if harness == Antigravity {
		reply = map[string]any{"decision": "deny", "reason": reason}
	}

	if err := json.NewEncoder(w).Encode(reply); err != nil {
		return fmt.Errorf("write block reply: %w", err)
	}

	return nil
}

func antigravityEvent(fields map[string]any) Event {
	call, _ := fields["toolCall"].(map[string]any)
	args, _ := call["args"].(map[string]any)

	tool := str(call["name"])
	if tool == "" {
		tool = str(fields["toolName"])
	}

	if tool == "" {
		tool = str(fields["tool_name"])
	}

	cwd := str(fields["cwd"])
	if workspaces, _ := fields["workspacePaths"].([]any); cwd == "" && len(workspaces) > 0 {
		cwd = str(workspaces[0])
	}

	return Event{Tool: tool, Command: str(args["CommandLine"]), Path: firstString(args, antigravityPathKeys), Cwd: cwd}
}

// firstString returns the first non-empty string among the keys of fields.
func firstString(fields map[string]any, keys []string) string {
	for _, key := range keys {
		if value := str(fields[key]); value != "" {
			return value
		}
	}

	return ""
}

func str(v any) string {
	s, _ := v.(string)

	return s
}
