// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package git_test

import (
	"bytes"
	"context"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"pgregory.net/rapid"

	"go.tbhb.dev/tbhbdev/factory/support/errs"
	"go.tbhb.dev/tbhbdev/factory/support/git"
	"go.tbhb.dev/tbhbdev/factory/support/process"
)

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

func TestCommitBranchMatchSystemGit(t *testing.T) {
	t.Parallel()

	rapid.Check(t, func(rapidT *rapid.T) {
		files := filesGen().Draw(rapidT, "files")
		dir := t.TempDir()

		repo, err := git.Init(dir, identity(), process.Runner{})
		if err != nil {
			rapidT.Fatal(err)

			return
		}

		write(rapidT, dir, files)

		hash, err := repo.CommitAll("adapter")
		check(rapidT, err)

		head, err := repo.Head()
		if err != nil || head != hash {
			rapidT.Fatalf("head %q, %v; commit %q", head, err, hash)
		}

		check(rapidT, repo.Branch("topic"))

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

		repo, err := git.Init(dir, identity(), process.Runner{})
		if err != nil {
			rapidT.Fatal(err)

			return
		}

		write(rapidT, dir, files)

		_, err = repo.CommitAll("base")
		check(rapidT, err)
		check(rapidT, repo.WorktreeAdd(t.Context(), linked, "topic"))

		sameTree(rapidT, linked, t.TempDir(), files)

		// go-git cannot commit in a linked worktree, so system git commits there.
		files["topic.txt"] = rapid.StringMatching(`[a-z]{1,10}`).Draw(rapidT, "extra")
		write(rapidT, linked, map[string]string{"topic.txt": files["topic.txt"]})
		system(rapidT, linked, "add", "-A")
		system(rapidT, linked, "commit", "-q", "-m", "topic")

		check(rapidT, repo.Merge(t.Context(), "topic"))

		sameTree(rapidT, dir, t.TempDir(), files)
	})
}

func TestFailureKinds(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	canceled, cancel := context.WithCancel(t.Context())
	cancel()

	repo, err := git.Init(dir, identity(), process.Runner{})
	if err != nil {
		t.Fatal(err)

		return
	}

	_, headErr := repo.Head()
	_, openErr := git.Open(filepath.Join(dir, "missing"), identity(), process.Runner{})
	_, initErr := git.Init(dir, identity(), process.Runner{})

	for name, testCase := range map[string]struct {
		err  error
		code string
	}{
		"go-git missing repository":  {openErr, git.CodeNotFound},
		"go-git missing reference":   {headErr, git.CodeNotFound},
		"go-git branch without head": {repo.Branch("early"), git.CodeNotFound},
		"go-git repository exists":   {initErr, git.CodeFailed},
		"binary nonzero exit":        {repo.Merge(t.Context(), "nothing"), git.CodeFailed},
		"binary stopped by context":  {repo.WorktreeAdd(canceled, filepath.Join(dir, "w"), "w"), git.CodeCanceled},
	} {
		var failure *errs.Error
		if !errors.As(testCase.err, &failure) || failure.Code != testCase.code {
			t.Errorf("%s: got %v, want *errs.Error with code %s", name, testCase.err, testCase.code)
		}
	}
}

// fake is the hand-written test double of git.Repository for callers' tests.
// It records the calls made and replays the errors it is given.
type fake struct {
	err   error
	calls []string
}

var errInjected = errors.New("injected")

var _ git.Repository = (*fake)(nil)

func (f *fake) Head() (string, error) { return "fake-head", f.record("head") }

func (f *fake) CommitAll(message string) (string, error) {
	return "fake-commit", f.record("commit " + message)
}

func (f *fake) Branch(name string) error { return f.record("branch " + name) }

func (f *fake) WorktreeAdd(_ context.Context, path, branch string) error {
	return f.record("worktree " + path + " " + branch)
}

func (f *fake) Merge(_ context.Context, branch string) error { return f.record("merge " + branch) }

func (f *fake) record(call string) error {
	f.calls = append(f.calls, call)

	return f.err
}

func TestFakeRepository(t *testing.T) {
	t.Parallel()

	double := &fake{err: errInjected, calls: nil}

	var repository git.Repository = double

	_, commitErr := repository.CommitAll("message")
	failures := []error{
		repository.Branch("topic"),
		repository.Merge(context.Background(), "topic"),
		commitErr,
	}

	for _, err := range failures {
		if !errors.Is(err, errInjected) {
			t.Fatalf("error = %v, want the injected error", err)
		}
	}

	want := "commit message,branch topic,merge topic"
	if got := strings.Join(double.calls, ","); got != want {
		t.Fatalf("calls = %q, want %q", got, want)
	}
}
