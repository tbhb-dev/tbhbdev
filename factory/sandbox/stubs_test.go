// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package sandbox_test

import (
	"os"
	"os/exec"
	"path"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/sandbox"
)

const variantClaudeAndMCP = "claude_and_mcp"

func must(tb testing.TB, err error) {
	tb.Helper()

	if err != nil {
		tb.Fatal(err)
	}
}

func runGitCmd(tb testing.TB, dir string, cmd *exec.Cmd) string {
	tb.Helper()

	cmd.Dir = dir
	out, err := cmd.CombinedOutput()
	must(tb, err)

	return strings.TrimSpace(string(out))
}

func gitStatus(tb testing.TB, dir string, uall bool) string {
	tb.Helper()

	if uall {
		return runGitCmd(tb, dir, exec.CommandContext(tb.Context(), "git", "status", "--porcelain", "-uall"))
	}

	return runGitCmd(tb, dir, exec.CommandContext(tb.Context(), "git", "status", "--porcelain"))
}

func openRoot(tb testing.TB, dir string) *os.Root {
	tb.Helper()

	root, err := os.OpenRoot(dir)
	must(tb, err)
	tb.Cleanup(func() { must(tb, root.Close()) })

	return root
}

func readExclude(tb testing.TB, root *os.Root) string {
	tb.Helper()

	raw, err := root.ReadFile(".git/info/exclude")
	must(tb, err)

	return string(raw)
}

func initCleanClone(tb testing.TB, variant string) (string, *os.Root) {
	tb.Helper()

	clone := filepath.Join(tb.TempDir(), variant)
	must(tb, os.MkdirAll(clone, 0o700))

	root := openRoot(tb, clone)
	ctx := tb.Context()
	runGitCmd(tb, clone, exec.CommandContext(ctx, "git", "init", "--template="))
	runGitCmd(tb, clone, exec.CommandContext(ctx, "git", "config", "user.name", "Test"))
	runGitCmd(tb, clone, exec.CommandContext(ctx, "git", "config", "user.email", "test@example.invalid"))

	if variant == variantClaudeAndMCP {
		must(tb, root.MkdirAll(".claude", 0o700))
		must(tb, root.WriteFile(".claude/settings.json", []byte("{}\n"), 0o600))
		must(tb, root.WriteFile(".mcp.json", []byte("{}\n"), 0o600))
	} else {
		must(tb, root.WriteFile("README.md", []byte("clean\n"), 0o600))
	}

	runGitCmd(tb, clone, exec.CommandContext(ctx, "git", "add", "."))
	runGitCmd(tb, clone, exec.CommandContext(ctx, "git", "commit", "--no-gpg-sign", "-m", "init"))

	return clone, root
}

func materializeStubs(tb testing.TB, root *os.Root, stubPaths []string) {
	tb.Helper()

	dirs := make(map[string]bool)

	for _, rel := range stubPaths {
		cur := ""

		for part := range strings.SplitSeq(rel, "/") {
			if dirs[cur] {
				break
			}

			cur = path.Join(cur, part)

			_, err := root.Lstat(cur)
			if os.IsNotExist(err) {
				if cur == rel {
					must(tb, root.WriteFile(rel, nil, 0o600))
				} else {
					must(tb, root.Mkdir(cur, 0o700))
					dirs[cur] = true
				}

				break
			}
		}
	}
}

func TestExcludeText(t *testing.T) {
	t.Parallel()

	text, err := sandbox.ExcludeText()
	must(t, err)

	if !strings.HasSuffix(text, "\n") {
		t.Fatalf("ExcludeText() must end with newline: %q", text)
	}

	lines := strings.Split(strings.TrimSuffix(text, "\n"), "\n")

	sorted := slices.Compact(slices.Sorted(slices.Values(lines)))
	if len(lines) == 0 || !slices.Equal(lines, sorted) {
		t.Fatalf("ExcludeText() lines invalid: %v", lines)
	}

	for _, line := range lines {
		if !strings.HasPrefix(line, "/") || len(line) <= 1 {
			t.Fatalf("ExcludeText() entry %q is not root-anchored", line)
		}
	}

	for _, req := range []string{"/.claude/agents", "/.claude/commands", "/.bashrc", "/.mcp.json"} {
		if !slices.Contains(lines, req) {
			t.Errorf("ExcludeText() missing required entry %q", req)
		}
	}
}

func TestWriteInfoExcludeCleanClone(t *testing.T) {
	t.Parallel()

	wantExclude, err := sandbox.ExcludeText()
	must(t, err)

	stubPaths := strings.Split(strings.TrimPrefix(strings.TrimSuffix(wantExclude, "\n"), "/"), "\n/")

	for _, variant := range []string{"plain", variantClaudeAndMCP} {
		t.Run(variant, func(t *testing.T) {
			t.Parallel()

			clone, root := initCleanClone(t, variant)
			must(t, sandbox.WriteInfoExclude(clone))

			if got := readExclude(t, root); got != wantExclude {
				t.Fatalf("exclude mismatch:\ngot:\n%s\nwant:\n%s", got, wantExclude)
			}

			materializeStubs(t, root, stubPaths)
			assertCleanCloneChecks(t, clone, root, variant == variantClaudeAndMCP)
		})
	}
}

func assertCleanCloneChecks(t *testing.T, clone string, root *os.Root, checkClaude bool) {
	t.Helper()

	for _, uall := range []bool{false, true} {
		if status := gitStatus(t, clone, uall); status != "" {
			t.Fatalf("git status (uall=%v) = %q, want empty", uall, status)
		}
	}

	must(t, root.MkdirAll("sub", 0o700))
	must(t, root.WriteFile("sub/.bashrc", nil, 0o600))

	if status := gitStatus(t, clone, false); status != "?? sub/" {
		t.Fatalf("nested status = %q, want ?? sub/", status)
	}

	must(t, root.WriteFile(".srt_new_stub", nil, 0o600))

	if status := gitStatus(t, clone, false); !strings.Contains(status, "?? .srt_new_stub") {
		t.Fatalf("new stub status = %q, want .srt_new_stub", status)
	}

	if !checkClaude {
		return
	}

	raw := readExclude(t, root)
	filtered := strings.ReplaceAll(strings.ReplaceAll(raw, "/.claude/agents\n", ""), "/.claude/commands\n", "")
	must(t, root.WriteFile(".git/info/exclude", []byte(filtered), 0o600))

	status := gitStatus(t, clone, false)
	if !strings.Contains(status, "?? .claude/agents") || !strings.Contains(status, "?? .claude/commands") {
		t.Fatalf("expected .claude/agents and .claude/commands in status, got %q", status)
	}
}

func TestWriteInfoExcludePreservesExistingAndIsIdempotent(t *testing.T) {
	t.Parallel()

	clone, root := initCleanClone(t, "plain")
	must(t, root.MkdirAll(".git/info", 0o700))
	must(t, root.WriteFile(".git/info/exclude", []byte("# custom\n/.worktrees"), 0o600))
	must(t, sandbox.WriteInfoExclude(clone))

	text := readExclude(t, root)
	wantExclude, err := sandbox.ExcludeText()
	must(t, err)

	if text != "# custom\n/.worktrees\n"+wantExclude {
		t.Fatalf("merged exclude mismatch:\ngot:\n%s\nwant prefix+exclude", text)
	}

	must(t, sandbox.WriteInfoExclude(clone))

	if after := readExclude(t, root); after != text {
		t.Fatalf("second WriteInfoExclude() changed file:\ngot:\n%s\nwant:\n%s", after, text)
	}
}

func TestWriteInfoExcludeRefusesInvalidGitMetadata(t *testing.T) {
	t.Parallel()

	kinds := []string{
		"missing_dot_git", "dot_git_file", "dot_git_symlink",
		"info_symlink", "info_file", "exclude_symlink", "exclude_directory",
	}

	for _, kind := range kinds {
		t.Run(kind, func(t *testing.T) {
			t.Parallel()

			workspace := t.TempDir()
			setupInvalidGitMetadata(t, workspace, kind)

			err := sandbox.WriteInfoExclude(workspace)
			if err == nil {
				t.Fatalf("WriteInfoExclude() succeeded for %s, want error", kind)
			}
		})
	}
}

func setupInvalidGitMetadata(tb testing.TB, workspace, kind string) {
	tb.Helper()

	root := openRoot(tb, workspace)

	symlinkAt := func(parent, link string) {
		if parent != "" {
			must(tb, root.MkdirAll(parent, 0o700))
		}

		must(tb, os.Symlink(tb.TempDir(), filepath.Join(workspace, link)))
	}

	switch kind {
	case "dot_git_file":
		must(tb, root.WriteFile(".git", []byte("gitdir: elsewhere\n"), 0o600))
	case "dot_git_symlink":
		symlinkAt("", ".git")
	case "info_symlink":
		symlinkAt(".git", ".git/info")
	case "info_file":
		must(tb, root.MkdirAll(".git", 0o700))
		must(tb, root.WriteFile(".git/info", []byte("not a dir"), 0o600))
	case "exclude_symlink":
		symlinkAt(".git/info", ".git/info/exclude")
	case "exclude_directory":
		must(tb, root.MkdirAll(".git/info/exclude", 0o700))
	}
}
