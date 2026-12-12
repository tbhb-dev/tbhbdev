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

	err = json.Unmarshal(data, &fields)
	if err != nil || fields == nil {
		return Event{}, ErrMalformed
	}

	if harness == Antigravity {
		return antigravityEvent(fields), nil
	}

	input := object(fields["tool_input"])

	return Event{
		Tool: str(fields["tool_name"]), Command: str(input["command"]),
		Path: firstString(input, "file_path", "notebook_path", "path"), Cwd: str(fields["cwd"]),
	}, nil
}

// Read decodes a payload and, when it fails in a failClosed hook, writes the
// harness's block reply to out. The error is returned either way.
func Read(harness Harness, r io.Reader, out io.Writer, failClosed bool) (Event, error) {
	event, err := Decode(harness, r)
	if err != nil && failClosed {
		err = errors.Join(err, Deny(harness, out, blockReason))
	}

	return event, err
}

// Deny writes the reply that blocks the tool call with reason, in the harness's own protocol.
func Deny(harness Harness, out io.Writer, reason string) error {
	reply := map[string]any{"hookSpecificOutput": map[string]any{
		"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason,
	}}
	if harness == Antigravity {
		reply = map[string]any{"decision": "deny", "reason": reason}
	}

	err := json.NewEncoder(out).Encode(reply)
	if err != nil {
		return fmt.Errorf("write block reply: %w", err)
	}

	return nil
}

func antigravityEvent(fields map[string]any) Event {
	call := object(fields["toolCall"])
	args := object(call["args"])

	tool := str(call["name"])
	if tool == "" {
		tool = str(fields["toolName"])
	}

	if tool == "" {
		tool = str(fields["tool_name"])
	}

	cwd := str(fields["cwd"])
	if cwd == "" {
		cwd = firstWorkspace(fields["workspacePaths"])
	}

	path := firstString(
		args, "Path", "TargetFile", "AbsolutePath", "target_file", "file_path", "filePath", "path",
	)

	return Event{Tool: tool, Command: str(args["CommandLine"]), Path: path, Cwd: cwd}
}

// firstString returns the first non-empty string among the keys of fields.
func firstString(fields map[string]any, keys ...string) string {
	for _, key := range keys {
		if value := str(fields[key]); value != "" {
			return value
		}
	}

	return ""
}

// firstWorkspace returns the first entry of v when v is a list of paths.
func firstWorkspace(v any) string {
	if list, ok := v.([]any); ok && len(list) > 0 {
		return str(list[0])
	}

	return ""
}

// object returns v when it is a JSON object, and nil otherwise.
func object(v any) map[string]any {
	if m, ok := v.(map[string]any); ok {
		return m
	}

	return nil
}

func str(v any) string {
	if s, ok := v.(string); ok {
		return s
	}

	return ""
}
