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

	"go.tbhb.dev/tbhbdev/factory/cli/internal/hookio"
)

const (
	noteTool   = "add_ad_hoc_note"
	patchTool  = "apply_patch"
	createHint = `Do not save notes with the harness; run: printf '%s\n' "<memory text>" | tbhbdev-next memory create`
)

// shellWrites matches a shell command that creates or changes a file.
func shellWrites() *regexp.Regexp {
	return regexp.MustCompile(`>|\b(tee|cp|mv|rm|touch|install|ln|dd)\b|\bsed\s+-\S*i`)
}

func patchFiles() *regexp.Regexp {
	return regexp.MustCompile(`(?m)^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$`)
}

// ErrUsage marks a guard invocation the command does not know.
var ErrUsage = errors.New("usage: tbhbdev-next guard memory <claude|codex|antigravity>")

// Run runs the guard that args name, `memory <harness>`, on the hook payload stdin.
func Run(args []string, stdin io.Reader, out io.Writer) error {
	if len(args) != 2 || args[0] != "memory" {
		return ErrUsage
	}

	switch args[1] {
	case "claude":
		return Memory(hookio.Claude, stdin, out)
	case "codex":
		return Memory(hookio.Codex, stdin, out)
	case "antigravity":
		return Memory(hookio.Antigravity, stdin, out)
	default:
		return fmt.Errorf("%w: unknown harness %q", ErrUsage, args[1])
	}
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
		return memoryRedirect(event.Path, event.Cwd)
	case event.Tool == patchTool:
		for _, match := range patchFiles().FindAllStringSubmatch(event.Command, -1) {
			if message, blocked := memoryRedirect(strings.TrimSpace(match[1]), event.Cwd); blocked {
				return message, true
			}
		}
	case isShellTool(event.Tool) && shellWrites().MatchString(event.Command):
		return memoryRedirect(event.Command, event.Cwd)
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
