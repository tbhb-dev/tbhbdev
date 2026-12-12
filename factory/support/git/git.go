// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package git reads repository refs with go-git. It uses system Git for
// repository formats go-git cannot open and for writes that require Git's
// initialization, index, ref transaction, or worktree behavior.
//
// Every failure is an *errs.Error whose Code is one of CodeNotFound,
// CodeFailed, or CodeCanceled.
package git

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"os"
	"strings"

	"github.com/go-git/go-git/v5/plumbing"

	gogit "github.com/go-git/go-git/v5"

	"go.tbhb.dev/tbhbdev/factory/support/errs"
	"go.tbhb.dev/tbhbdev/factory/support/process"
)

// Error codes carried by every *errs.Error this package returns.
const (
	// CodeNotFound marks a missing repository or reference.
	CodeNotFound = "git.not_found"
	// CodeFailed marks any other git failure.
	CodeFailed = "git.failed"
	// CodeCanceled marks an operation stopped by its context.
	CodeCanceled = "git.canceled"
)

// Identity names the author and committer of commits the adapter creates.
type Identity struct {
	Name  string
	Email string
}

// Runner starts the git binary. process.Runner satisfies it.
type Runner interface {
	Run(ctx context.Context, command process.Command) error
}

// Repository is the set of repository operations tools rely on. Callers accept
// it; Repo is the implementation.
type Repository interface {
	// Head returns the commit hash HEAD points at.
	Head(ctx context.Context) (string, error)
	// CommitAll stages every change in the worktree and commits it.
	CommitAll(ctx context.Context, message string) (string, error)
	// Branch creates a branch at HEAD.
	Branch(ctx context.Context, name string) error
	// WorktreeAdd creates a linked worktree at path on a new branch.
	WorktreeAdd(ctx context.Context, path, branch string) error
	// Merge merges a branch into the current branch, with a merge commit.
	Merge(ctx context.Context, branch string) error
}

// Repo is a local repository at path.
type Repo struct {
	runner Runner
	path   string
	who    Identity
}

var _ Repository = (*Repo)(nil)

// Init uses system Git to apply its templates and preserve reinitialization.
func Init(ctx context.Context, path string, who Identity, runner Runner) (*Repo, error) {
	repo := &Repo{runner: runner, path: path, who: who}

	_, err := repo.run(ctx, "init", "init", "-q", path)
	if err != nil {
		return nil, err
	}

	return repo, nil
}

// Open opens the repository at path. System Git handles extensions that go-git
// cannot open, such as the SHA-256 object format in the default build.
func Open(ctx context.Context, path string, who Identity, runner Runner) (*Repo, error) {
	repo := &Repo{runner: runner, path: path, who: who}

	_, err := openRepository(ctx, path)
	if unsupportedExtension(err) {
		_, err = repo.run(ctx, "open", "rev-parse", "--git-dir")
	} else if err != nil {
		err = gitError(ctx, "open", err.Error(), err)
	}

	if err != nil {
		return nil, err
	}

	return repo, nil
}

// Head returns the commit hash HEAD points at. It uses the same repository
// format fallback as Open and opens storage afresh to see external ref writes.
func (r *Repo) Head(ctx context.Context) (string, error) {
	repo, err := openRepository(ctx, r.path)
	if unsupportedExtension(err) {
		return r.run(ctx, "head", "rev-parse", "--verify", "HEAD")
	}

	if err != nil {
		return "", gitError(ctx, "head", err.Error(), err)
	}

	ref, err := repo.Head()
	if err != nil {
		return "", gitError(ctx, "head", err.Error(), err)
	}

	return ref.Hash().String(), nil
}

func unsupportedExtension(err error) bool {
	return errors.Is(err, gogit.ErrUnknownExtension) ||
		errors.Is(err, gogit.ErrUnsupportedExtensionRepositoryFormatVersion)
}

func openRepository(ctx context.Context, path string) (*gogit.Repository, error) {
	err := ctx.Err()
	if err != nil {
		return nil, fmt.Errorf("before repository discovery: %w", err)
	}

	info, err := os.Stat(path)
	if err != nil {
		return nil, fmt.Errorf("inspect repository directory: %w", err)
	}

	if !info.IsDir() {
		return nil, gogit.ErrRepositoryNotExists
	}

	options := gogit.PlainOpenOptions{DetectDotGit: false, EnableDotGitCommonDir: true}

	repo, err := gogit.PlainOpenWithOptions(path, &options)
	if errors.Is(err, gogit.ErrRepositoryNotExists) {
		// Search parents only after checking for a bare repository at path.
		options.DetectDotGit = true
		repo, err = gogit.PlainOpenWithOptions(path, &options)
	}

	if err != nil {
		return nil, fmt.Errorf("discover repository: %w", err)
	}

	return repo, nil
}

// CommitAll uses Git's add and commit so staging honors index formats and
// clean filters and the commit honors configured hooks and signing.
func (r *Repo) CommitAll(ctx context.Context, message string) (string, error) {
	_, err := r.run(ctx, "commit", "add", "-A")
	if err != nil {
		return "", err
	}

	_, err = r.run(ctx, "commit", "commit", "-q", "-m", message)
	if err != nil {
		return "", err
	}

	return r.Head(ctx)
}

// Branch uses system Git to create the ref atomically without replacing an
// existing branch, and to write the branch reflog.
func (r *Repo) Branch(ctx context.Context, name string) error {
	_, err := r.run(ctx, "branch", "branch", name, "HEAD")

	return err
}

// WorktreeAdd uses system Git because go-git cannot create linked worktrees.
func (r *Repo) WorktreeAdd(ctx context.Context, path, branch string) error {
	_, err := r.run(ctx, "worktree add", "worktree", "add", "-b", branch, path)

	return err
}

// Merge uses system Git because go-git can only fast-forward, while this
// operation requests a merge commit and must preserve Git's conflict index.
func (r *Repo) Merge(ctx context.Context, branch string) error {
	_, err := r.run(ctx, "merge", "merge", "--no-ff", "--no-edit", branch)

	return err
}

// run runs git in the repository with a fixed identity and no user config. It
// returns the trimmed standard output.
func (r *Repo) run(ctx context.Context, operation string, args ...string) (string, error) {
	var stdout, stderr bytes.Buffer

	err := r.runner.Run(ctx, process.Command{
		Stdin:  nil,
		Stdout: &stdout,
		Stderr: &stderr,
		Path:   "git",
		Args:   append([]string{"-C", r.path}, args...),
		Env: append(os.Environ(),
			"GIT_CONFIG_GLOBAL=/dev/null", "GIT_CONFIG_NOSYSTEM=1",
			"GIT_AUTHOR_NAME="+r.who.Name, "GIT_AUTHOR_EMAIL="+r.who.Email,
			"GIT_COMMITTER_NAME="+r.who.Name, "GIT_COMMITTER_EMAIL="+r.who.Email),
	})
	if err == nil {
		return strings.TrimSpace(stdout.String()), nil
	}

	return "", gitError(ctx, operation, strings.TrimSpace(stderr.String()), err)
}

func gitError(ctx context.Context, operation, message string, cause error) error {
	code := CodeFailed

	switch {
	case ctx.Err() != nil:
		code = CodeCanceled
	case errors.Is(cause, gogit.ErrRepositoryNotExists), errors.Is(cause, plumbing.ErrReferenceNotFound),
		errors.Is(cause, os.ErrNotExist), isNotFound(message):
		code = CodeNotFound
	}

	return &errs.Error{
		Cause:     cause,
		Code:      code,
		Message:   fmt.Sprintf("git %s: %s", operation, message),
		Hint:      "",
		ExitClass: errs.ExitFailure,
		Reported:  false,
	}
}

// isNotFound reports whether a git message means a repository or reference is missing.
func isNotFound(message string) bool {
	for _, needle := range []string{
		"not a git repository",
		"cannot change to",
		"not a valid object name",
		"unknown revision",
		"Needed a single revision",
	} {
		if strings.Contains(message, needle) {
			return true
		}
	}

	return false
}
