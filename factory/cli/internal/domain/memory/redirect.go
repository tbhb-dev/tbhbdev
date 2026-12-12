// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package memory

import (
	"path"
	"regexp"
	"strings"
)

var (
	// managed matches the folders a harness keeps its own memory files in.
	managed = regexp.MustCompile(
		`[.]claude/projects/[^/\s'"]+/memory/|[.]codex/memories(_extensions)?/|` +
			`[.]gemini/antigravity/knowledge/`,
	)
	// stored matches a store file. Group 1 is the rest of its path token before the store folder,
	// and group 2 is the store path.
	stored = regexp.MustCompile(`(\S*)factory/agent-memories/((?:shared|harness|project|role)/[^\s'"]+)`)
)

// Redirect returns the one-line message that replaces a write when text names a file in a
// harness's managed memory folder, or a store file in a main checkout. A store file in a
// worktree passes, since the worktree's own PR carries the edit. A relative store path is
// resolved against cwd first, so an edit made from inside a worktree passes too.
func Redirect(text, cwd string) (string, bool) {
	if managed.MatchString(text) {
		return `Do not write memory files; run: printf '%s\n' "<memory text>" | tbhbdev-next memory create`, true
	}

	for _, match := range stored.FindAllStringSubmatch(text, -1) {
		if !strings.Contains(resolve(match[1], cwd), ".worktrees/") {
			return `Do not edit store files; run: printf '%s\n' "<new text>" | tbhbdev-next memory edit ` + match[2], true
		}
	}

	return "", false
}

// resolve joins a relative path prefix to cwd. A prefix may carry leading shell characters such
// as the redirect in `>file`, which are not part of the path.
func resolve(prefix, cwd string) string {
	prefix = strings.TrimLeft(prefix, `<>=;&|("'`)
	if strings.HasPrefix(prefix, "/") || strings.HasPrefix(prefix, "~") || cwd == "" {
		return prefix
	}

	return path.Join(cwd, prefix) + "/"
}
