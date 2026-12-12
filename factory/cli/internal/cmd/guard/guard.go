// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package guard holds the hook commands that stop an agent from doing what a command does
// better. Memory blocks a memory write and prints the command that sends it to the store.
package guard

import (
	"errors"
	"fmt"
	"io"
	"regexp"
	"strings"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/memory"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/hookio"
)

const (
	noteTool   = "add_ad_hoc_note"
	patchTool  = "apply_patch"
	createHint = `Do not save notes with the harness; run: printf '%s\n' "<memory text>" | tbhbdev-next memory create`
	exitDeny   = 2
)

var errHookUsage = errors.New("usage: tbhbdev-next hook memory run <claude|codex|antigravity>")

// Run routes a classified hook invocation and reports failures to the harness.
func Run(args []string, input io.Reader, stdout, stderr io.Writer) int {
	err := errHookUsage

	if len(args) == 3 && args[0] == "memory" && args[1] == "run" {
		switch args[2] {
		case "claude":
			err = Memory(hookio.Claude, input, stdout)
		case "codex":
			err = Memory(hookio.Codex, input, stdout)
		case "antigravity":
			err = Memory(hookio.Antigravity, input, stdout)
		}
	}

	if err == nil {
		return 0
	}

	fmt.Fprintln(stderr, err) //nolint:errcheck // A closed diagnostic stream still denies the hook.

	return exitDeny
}

// Memory reads one hook payload from in. When the call writes a harness memory file or edits a
// store file in a main checkout, it writes the harness's deny reply with the replacing command to
// out. A payload it cannot read is denied too.
func Memory(harness hookio.Harness, in io.Reader, out io.Writer) error {
	event, err := hookio.Read(harness, in, out, true)
	if err != nil {
		return fmt.Errorf("read memory hook: %w", err)
	}

	message, blocked := redirect(event)
	if !blocked {
		return nil
	}

	err = hookio.Deny(harness, out, message)
	if err != nil {
		return fmt.Errorf("deny memory write: %w", err)
	}

	return nil
}

func redirect(event hookio.Event) (string, bool) {
	switch {
	case event.Tool == noteTool:
		return createHint, true
	case isFileTool(event.Tool):
		return memory.Redirect(event.Path, event.Cwd)
	case event.Tool == patchTool:
		patchFiles := regexp.MustCompile(`(?m)^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$`)
		for _, match := range patchFiles.FindAllStringSubmatch(event.Command, -1) {
			if message, blocked := memory.Redirect(strings.TrimSpace(match[1]), event.Cwd); blocked {
				return message, true
			}
		}
	case isShellTool(event.Tool):
		shellWrites := regexp.MustCompile(`>|\b(tee|cp|mv|rm|touch|install|ln|dd)\b|\bsed\s+-\S*i`)
		if shellWrites.MatchString(event.Command) {
			return memory.Redirect(event.Command, event.Cwd)
		}
	}

	return "", false
}

// isFileTool reports whether tool writes the file named by Path.
func isFileTool(tool string) bool {
	switch tool {
	case "Write", "Edit", "MultiEdit", "NotebookEdit",
		"write_file", "edit_file", "write_to_file", "replace_file_content", "multi_replace_file_content":
		return true
	default:
		return false
	}
}

// isShellTool reports whether tool runs the shell command in Command.
func isShellTool(tool string) bool {
	switch tool {
	case "Bash", "shell", "local_shell", "shell_command", "exec_command", "run_command":
		return true
	default:
		return false
	}
}
