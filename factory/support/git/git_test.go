// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package git_test

import (
	"bytes"
	"context"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"pgregory.net/rapid"

	"go.tbhb.dev/tbhbdev/factory/support/errs"
	"go.tbhb.dev/tbhbdev/factory/support/git"
	"go.tbhb.dev/tbhbdev/factory/support/process"
)

var _ error = (*exec.ExitError)(nil)

// tester is what both *testing.T and *rapid.T provide.
type tester interface {
	Helper()
	Fatal(args ...any)
	Fatalf(format string, args ...any)
}

func identity() git.Identity {
	return git.Identity{Name: "Test", Email: "test@example.com"}
}

func check(test tester, err error) {
	test.Helper()

	if err != nil {
		test.Fatal(err)
	}
}

// system runs the real git binary as the oracle and returns trimmed stdout.
func system(test tester, dir string, args ...string) string {
	test.Helper()

	var stdout bytes.Buffer

	check(test, process.Runner{}.Run(context.Background(), process.Command{
		Stdin:  nil,
		Stdout: &stdout,
		Stderr: os.Stderr,
		Path:   "git",
		Args:   append([]string{"-C", dir}, args...),
		Env: append(os.Environ(), "GIT_CONFIG_GLOBAL=/dev/null", "GIT_CONFIG_NOSYSTEM=1",
			"GIT_AUTHOR_NAME=Test", "GIT_AUTHOR_EMAIL=test@example.com",
			"GIT_COMMITTER_NAME=Test", "GIT_COMMITTER_EMAIL=test@example.com"),
	}))

	return strings.TrimSpace(stdout.String())
}

func write(test tester, dir string, files map[string]string) {
	test.Helper()

	for name, body := range files {
		path := filepath.Join(dir, name)

		check(test, os.MkdirAll(filepath.Dir(path), 0o750))
		check(test, os.WriteFile(path, []byte(body), 0o600))
	}
}

func filesGen() *rapid.Generator[map[string]string] {
	names := rapid.SampledFrom([]string{"a.txt", "b.txt", "dir/c.txt", "dir/sub/d.txt"})

	return rapid.MapOfN(names, rapid.StringMatching(`[a-z\n]{1,20}`), 1, 4)
}

// oracleTree commits files with system git in a fresh repository and returns the tree.
func oracleTree(test tester, dir string, files map[string]string) string {
	test.Helper()

	system(test, dir, "init", "-q")
	write(test, dir, files)
	system(test, dir, "add", "-A")
	system(test, dir, "commit", "-q", "-m", "oracle")

	return system(test, dir, "rev-parse", "HEAD^{tree}")
}

// sameTree fails unless the tree at HEAD in dir equals what system git
// commits for files in the fresh directory oracle.
func sameTree(test tester, dir, oracle string, files map[string]string) {
	test.Helper()

	got, want := system(test, dir, "rev-parse", "HEAD^{tree}"), oracleTree(test, oracle, files)
	if got != want {
		test.Fatalf("tree %s, system git %s", got, want)
	}
}

type runnerFunc func(context.Context, process.Command) error

func (run runnerFunc) Run(ctx context.Context, command process.Command) error {
	return run(ctx, command)
}

func recordingGit(t *testing.T, calls *[][]string) runnerFunc {
	t.Helper()

	return func(ctx context.Context, command process.Command) error {
		if command.Path != "git" {
			t.Fatalf("fallback executable = %q, want git", command.Path)
		}

		*calls = append(*calls, command.Args)

		return process.Runner{}.Run(ctx, command)
	}
}

func headWithoutGit(t *testing.T, dir string) string {
	t.Helper()

	ctx := t.Context()

	repo, err := git.Open(ctx, dir, identity(), runnerFunc(func(_ context.Context, command process.Command) error {
		t.Errorf("unexpected subprocess: %s %v", command.Path, command.Args)

		return errors.ErrUnsupported
	}))
	if err != nil {
		t.Fatal(err)

		return ""
	}

	head, err := repo.Head(ctx)
	check(t, err)

	if want := system(t, dir, "rev-parse", "--verify", "HEAD"); head != want {
		t.Fatalf("HEAD = %q, Git reports %q", head, want)
	}

	return head
}

func TestHeadWithoutGit(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	system(t, dir, "init", "-q")
	write(t, dir, map[string]string{"sub/file": "head"})
	system(t, dir, "add", "-A")
	system(t, dir, "commit", "-q", "-m", "base")
	system(t, dir, "pack-refs", "--all")
	headWithoutGit(t, filepath.Join(dir, "sub"))

	system(t, dir, "commit", "--allow-empty", "-q", "-m", "loose update")
	headWithoutGit(t, dir)

	system(t, dir, "switch", "--detach", "-q")
	headWithoutGit(t, dir)

	bare := filepath.Join(t.TempDir(), "bare.git")
	system(t, dir, "clone", "-q", "--bare", dir, bare)
	headWithoutGit(t, bare)
}

func TestRefFallbackForUnsupportedExtensions(t *testing.T) {
	t.Parallel()

	t.Run("SHA256", func(t *testing.T) {
		t.Parallel()

		dir := t.TempDir()
		system(t, dir, "init", "-q", "--object-format=sha256")
		checkRefFallback(t, dir)
	})
	t.Run("worktree config", func(t *testing.T) {
		t.Parallel()

		dir := t.TempDir()
		system(t, dir, "init", "-q")
		system(t, dir, "config", "extensions.worktreeConfig", "true")
		checkRefFallback(t, dir)
	})
}

func checkRefFallback(t *testing.T, dir string) {
	t.Helper()

	system(t, dir, "commit", "--allow-empty", "-q", "-m", "base")

	var calls [][]string

	repo, err := git.Open(t.Context(), dir, identity(), recordingGit(t, &calls))
	if err != nil {
		t.Fatal(err)

		return
	}

	head, err := repo.Head(t.Context())
	check(t, err)

	if want := system(t, dir, "rev-parse", "--verify", "HEAD"); head != want {
		t.Errorf("HEAD = %q, Git reports %q", head, want)
	}

	if want := [][]string{
		{"-C", dir, "rev-parse", "--git-dir"},
		{"-C", dir, "rev-parse", "--verify", "HEAD"},
	}; !slices.EqualFunc(calls, want, slices.Equal) {
		t.Errorf("fallback arguments = %q, want %q", calls, want)
	}
}

func TestCommitBranchMatchSystemGit(t *testing.T) {
	t.Parallel()

	rapid.Check(t, func(rapidT *rapid.T) {
		files := filesGen().Draw(rapidT, "files")
		dir := t.TempDir()

		repo, err := git.Init(t.Context(), dir, identity(), process.Runner{})
		if err != nil {
			rapidT.Fatal(err)

			return
		}

		write(rapidT, dir, files)

		hash, err := repo.CommitAll(t.Context(), "adapter")
		check(rapidT, err)

		head, err := repo.Head(t.Context())
		if err != nil || head != hash {
			rapidT.Fatalf("head %q, %v; commit %q", head, err, hash)
		}

		check(rapidT, repo.Branch(t.Context(), "topic"))

		sameTree(rapidT, dir, t.TempDir(), files)

		if got := system(rapidT, dir, "rev-parse", "refs/heads/topic"); got != hash {
			rapidT.Fatalf("topic at %s, want %s", got, hash)
		}
	})
}

func TestWorktreeAddMergeMatchSystemGit(t *testing.T) {
	t.Parallel()

	rapid.Check(t, func(rapidT *rapid.T) {
		files := filesGen().Draw(rapidT, "files")
		dir := t.TempDir()
		linked := filepath.Join(t.TempDir(), "linked")

		repo, err := git.Init(t.Context(), dir, identity(), process.Runner{})
		if err != nil {
			rapidT.Fatal(err)

			return
		}

		write(rapidT, dir, files)

		base, err := repo.CommitAll(t.Context(), "base")
		check(rapidT, err)
		check(rapidT, repo.WorktreeAdd(t.Context(), linked, "topic"))

		sameTree(rapidT, linked, t.TempDir(), files)

		// The linked worktree commits through system git, as an independent writer.
		files["topic.txt"] = rapid.StringMatching(`[a-z]{1,10}`).Draw(rapidT, "extra")
		write(rapidT, linked, map[string]string{"topic.txt": files["topic.txt"]})
		system(rapidT, linked, "add", "-A")
		system(rapidT, linked, "commit", "-q", "-m", "topic")
		topic := headWithoutGit(t, linked)

		check(rapidT, repo.Merge(t.Context(), "topic"))

		headWithoutGit(t, dir)

		if got := system(rapidT, dir, "show", "-s", "--format=%P", "HEAD"); got != base+" "+topic {
			rapidT.Fatalf("merge parents = %q, want %s %s", got, base, topic)
		}

		sameTree(rapidT, dir, t.TempDir(), files)
	})
}

func TestWorktreeAndMergeFallbacks(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	linked := filepath.Join(t.TempDir(), "linked")
	system(t, dir, "init", "-q", "-b", "main")
	system(t, dir, "commit", "--allow-empty", "-q", "-m", "base")

	var calls [][]string

	repo, err := git.Open(t.Context(), dir, identity(), recordingGit(t, &calls))
	if err != nil {
		t.Fatal(err)

		return
	}

	check(t, repo.WorktreeAdd(t.Context(), linked, "topic"))
	system(t, linked, "commit", "--allow-empty", "-q", "-m", "topic")
	check(t, repo.Merge(t.Context(), "topic"))

	for _, result := range []struct {
		err    error
		status int
	}{
		{repo.WorktreeAdd(t.Context(), linked, "topic"), 255},
		{repo.Merge(t.Context(), "missing"), 1},
	} {
		failure, typed := errors.AsType[*errs.Error](result.err)
		exit, exited := errors.AsType[*exec.ExitError](result.err)

		if !typed || failure.Code != git.CodeFailed || !exited || exit.ExitCode() != result.status {
			t.Errorf("fallback error = %v, want %s and exit status %d", result.err, git.CodeFailed, result.status)
		}
	}

	worktreeArgs := []string{"-C", dir, "worktree", "add", "-b", "topic", linked}
	if want := [][]string{
		worktreeArgs,
		{"-C", dir, "merge", "--no-ff", "--no-edit", "topic"},
		worktreeArgs,
		{"-C", dir, "merge", "--no-ff", "--no-edit", "missing"},
	}; !slices.EqualFunc(calls, want, slices.Equal) {
		t.Errorf("fallback arguments = %q, want %q", calls, want)
	}
}

func TestFailureKinds(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	canceled, cancel := context.WithCancel(t.Context())
	cancel()

	repo, err := git.Init(t.Context(), dir, identity(), process.Runner{})
	if err != nil {
		t.Fatal(err)

		return
	}

	_, headErr := repo.Head(t.Context())
	_, openErr := git.Open(t.Context(), filepath.Join(dir, "missing"), identity(), process.Runner{})
	_, canceledHead := repo.Head(canceled)
	_, canceledOpen := git.Open(canceled, dir, identity(), process.Runner{})

	for name, testCase := range map[string]struct {
		err  error
		code string
	}{
		"missing repository":  {openErr, git.CodeNotFound},
		"missing reference":   {headErr, git.CodeNotFound},
		"branch without head": {repo.Branch(t.Context(), "early"), git.CodeNotFound},
		"nonzero exit":        {repo.Merge(t.Context(), "nothing"), git.CodeFailed},
		"stopped by context":  {repo.WorktreeAdd(canceled, filepath.Join(dir, "w"), "w"), git.CodeCanceled},
		"canceled head":       {canceledHead, git.CodeCanceled},
		"canceled open":       {canceledOpen, git.CodeCanceled},
	} {
		var failure *errs.Error
		if !errors.As(testCase.err, &failure) || failure.Code != testCase.code {
			t.Errorf("%s: got %v, want *errs.Error with code %s", name, testCase.err, testCase.code)
		}
	}
}

// fakeRepository is a test double for callers that accept git.Repository.
type fakeRepository struct {
	head     string
	branches []string
}

var _ git.Repository = (*fakeRepository)(nil)

func (fake *fakeRepository) Head(context.Context) (string, error) { return fake.head, nil }

func (fake *fakeRepository) CommitAll(context.Context, string) (string, error) { return fake.head, nil }

func (fake *fakeRepository) Branch(_ context.Context, name string) error {
	fake.branches = append(fake.branches, name)

	return nil
}

func (fake *fakeRepository) WorktreeAdd(ctx context.Context, _, branch string) error {
	return fake.Branch(ctx, branch)
}

func (fake *fakeRepository) Merge(context.Context, string) error { return nil }

func TestFakeRepositoryRecordsBranches(t *testing.T) {
	t.Parallel()

	fake := &fakeRepository{head: "abc", branches: nil}

	var repo git.Repository = fake

	check(t, repo.Branch(t.Context(), "one"))
	check(t, repo.WorktreeAdd(t.Context(), "dir", "two"))

	if got := strings.Join(fake.branches, ","); got != "one,two" {
		t.Errorf("branches = %s, want one,two", got)
	}
}
