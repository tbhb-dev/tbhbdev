// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package worktree_test

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/worktree"
)

func runGit(tb testing.TB, dir string, args ...string) string {
	tb.Helper()

	gitPath, err := exec.LookPath("git")
	if err != nil {
		tb.Fatalf("look up git: %v", err)
	}

	cmd := new(exec.Cmd)
	cmd.Path = gitPath

	cmd.Args = append([]string{"git"}, args...)
	cmd.Dir = dir
	cmd.Env = []string{
		"PATH=" + os.Getenv("PATH"),
		"HOME=" + tb.TempDir(),
		"GIT_CONFIG_NOSYSTEM=1",
		"GIT_AUTHOR_NAME=Test",
		"GIT_AUTHOR_EMAIL=test@example.com",
		"GIT_COMMITTER_NAME=Test",
		"GIT_COMMITTER_EMAIL=test@example.com",
		"GIT_ALLOW_PROTOCOL=file",
	}

	out, err := cmd.CombinedOutput()
	if err != nil {
		tb.Fatalf("git %v in %s failed: %v\n%s", args, dir, err, out)
	}

	return strings.TrimSpace(string(out))
}

func gitTriple(tb testing.TB, dir string) worktree.Triple {
	tb.Helper()

	out := runGit(tb, dir, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-dir", "--git-common-dir")
	lines := strings.Split(out, "\n")

	const wantLines = 3
	if len(lines) != wantLines {
		tb.Fatalf("git rev-parse returned %d lines (%q); want %d", len(lines), out, wantLines)
	}

	return worktree.Triple{
		Root:      lines[0],
		GitDir:    lines[1],
		CommonDir: lines[2],
	}
}

func mkdirAll(tb testing.TB, path string) {
	tb.Helper()

	err := os.MkdirAll(path, 0o750)
	if err != nil {
		tb.Fatalf("mkdir %s: %v", path, err)
	}
}

func TestResolveMatchesGit(t *testing.T) {
	t.Setenv("GIT_DIR", "/poisoned/git")
	t.Setenv("GIT_WORK_TREE", "/poisoned/tree")
	t.Setenv("GIT_COMMON_DIR", "/poisoned/common")

	base := t.TempDir()
	primary := filepath.Join(base, "primary")
	mkdirAll(t, primary)
	runGit(t, primary, "init", "-q", "-b", "main")
	runGit(t, primary, "commit", "--allow-empty", "-m", "initial")

	primarySub := filepath.Join(primary, "sub", "dir")
	mkdirAll(t, primarySub)

	linked := filepath.Join(base, "linked")
	runGit(t, primary, "worktree", "add", "-q", "-b", "linked", linked)

	linkedSub := filepath.Join(linked, "nested")
	mkdirAll(t, linkedSub)

	subSrc := filepath.Join(base, "subsrc")
	mkdirAll(t, subSrc)
	runGit(t, subSrc, "init", "-q", "-b", "main")
	runGit(t, subSrc, "commit", "--allow-empty", "-m", "sub")
	runGit(t, primary, "submodule", "add", "-q", subSrc, "deps/sub")

	extWork := filepath.Join(base, "extwork")
	extGit := filepath.Join(base, "ext.git")
	runGit(t, base, "init", "-q", "-b", "main", "--separate-git-dir="+extGit, extWork)

	cases := []struct {
		name string
		dir  string
	}{
		{name: "primary root", dir: primary},
		{name: "primary subdir", dir: primarySub},
		{name: "linked root", dir: linked},
		{name: "linked subdir", dir: linkedSub},
		{name: "submodule", dir: filepath.Join(primary, "deps", "sub")},
		{name: "external gitdir", dir: extWork},
	}

	for _, testCase := range cases {
		got, resolveErr := worktree.Resolve(testCase.dir)
		if resolveErr != nil {
			t.Fatalf("%s: Resolve(%s) error = %v", testCase.name, testCase.dir, resolveErr)
		}

		want := gitTriple(t, testCase.dir)
		if got != want {
			t.Errorf("%s: Resolve(%s) = %+v; want %+v", testCase.name, testCase.dir, got, want)
		}
	}
}

func TestResolveStopsAtGitDirAndOutsideGit(t *testing.T) {
	t.Parallel()

	base := t.TempDir()
	primary := filepath.Join(base, "primary")
	mkdirAll(t, primary)
	runGit(t, primary, "init", "-q", "-b", "main")
	runGit(t, primary, "commit", "--allow-empty", "-m", "initial")

	bare := filepath.Join(base, "bare.git")
	runGit(t, base, "init", "-q", "--bare", bare)

	outside := t.TempDir()

	var zero worktree.Triple

	for _, dir := range []string{
		filepath.Join(primary, ".git"),
		filepath.Join(primary, ".git", "objects"),
		bare,
		outside,
	} {
		got, err := worktree.Resolve(dir)
		if err != nil {
			t.Fatalf("Resolve(%s) error = %v", dir, err)
		}

		if got != zero {
			t.Errorf("Resolve(%s) = %+v; want zero Triple", dir, got)
		}
	}
}

func TestResolveRejectsBadMetadata(t *testing.T) {
	t.Parallel()

	badFileRepo := t.TempDir()

	err := os.WriteFile(filepath.Join(badFileRepo, ".git"), []byte("broken\n"), 0o600)
	if err != nil {
		t.Fatalf("write .git: %v", err)
	}

	_, err = worktree.Resolve(badFileRepo)
	if err == nil {
		t.Error("Resolve(bad .git file) = nil; want error")
	}

	badDirRepo := t.TempDir()
	mkdirAll(t, filepath.Join(badDirRepo, ".git"))

	_, err = worktree.Resolve(badDirRepo)
	if err == nil {
		t.Error("Resolve(empty .git dir) = nil; want error")
	}
}

func TestIsRestrictedPath(t *testing.T) {
	t.Parallel()

	base := t.TempDir()
	repo := filepath.Join(base, "repo")
	mkdirAll(t, repo)
	runGit(t, repo, "init", "-q", "-b", "main")
	runGit(t, repo, "commit", "--allow-empty", "-m", "initial")

	untracked := filepath.Join(repo, "local.toml")

	err := os.WriteFile(untracked, []byte("cli.github_timeout = 10\n"), 0o600)
	if err != nil {
		t.Fatalf("write untracked: %v", err)
	}

	outside := filepath.Join(base, "outside.toml")

	err = os.WriteFile(outside, []byte("cli.github_timeout = 10\n"), 0o600)
	if err != nil {
		t.Fatalf("write outside: %v", err)
	}

	symlinkToInside := filepath.Join(base, "link.toml")

	err = os.Symlink(untracked, symlinkToInside)
	if err != nil {
		t.Fatalf("symlink: %v", err)
	}

	cases := []struct {
		name string
		path string
		want bool
	}{
		{name: "untracked inside repo", path: "local.toml", want: true},
		{name: "outside repo", path: outside, want: false},
		{name: "symlink into repo", path: symlinkToInside, want: true},
	}

	for _, testCase := range cases {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			got, checkErr := worktree.IsRestrictedPath(repo, testCase.path)
			if checkErr != nil {
				t.Fatalf("IsRestrictedPath(%q) error = %v", testCase.path, checkErr)
			}

			if got != testCase.want {
				t.Errorf("IsRestrictedPath(%q) = %v; want %v", testCase.path, got, testCase.want)
			}
		})
	}
}
