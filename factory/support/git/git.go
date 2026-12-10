// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package git reads and writes repositories for factory tools. It uses go-git
// for everything go-git does and calls the git binary, through the process
// package, only for these operations:
//
//   - WorktreeAdd: go-git cannot create a linked worktree.
//   - Merge: go-git cannot merge two diverged histories.
//
// Every failure, from go-git or from the binary, is an *errs.Error whose Code is
// one of CodeNotFound, CodeFailed, or CodeCanceled.
package git

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"os"
	"strings"
	"time"

	"github.com/go-git/go-git/v5/plumbing"
	"github.com/go-git/go-git/v5/plumbing/object"

	gogit "github.com/go-git/go-git/v5"

	"go.tbhb.dev/tbhbdev/factory/support/errs"
	"go.tbhb.dev/tbhbdev/factory/support/process"
)

// Error codes carried by every *errs.Error this package returns.
const (
	// CodeNotFound marks a missing repository or reference.
	CodeNotFound = "git.not_found"
	// CodeFailed marks any other go-git or git binary failure.
	CodeFailed = "git.failed"
	// CodeCanceled marks a git binary stopped by its context.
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
	Head() (string, error)
	// CommitAll stages every change in the worktree and commits it.
	CommitAll(message string) (string, error)
	// Branch creates a branch at HEAD.
	Branch(name string) error
	// WorktreeAdd creates a linked worktree at path on a new branch.
	WorktreeAdd(ctx context.Context, path, branch string) error
	// Merge merges a branch into the current branch, with a merge commit.
	Merge(ctx context.Context, branch string) error
}

// Repo is a repository backed by go-git and the git binary.
type Repo struct {
	repository *gogit.Repository
	runner     Runner
	path       string
	who        Identity
}

var _ Repository = (*Repo)(nil)

// Init creates a repository at path. Binary operations run through runner.
func Init(path string, who Identity, runner Runner) (*Repo, error) {
	repository, err := gogit.PlainInit(path, false)
	if err != nil {
		return nil, wrap("init", err)
	}

	return &Repo{repository: repository, runner: runner, path: path, who: who}, nil
}

// Open opens the repository at path. Binary operations run through runner.
func Open(path string, who Identity, runner Runner) (*Repo, error) {
	repository, err := gogit.PlainOpen(path)
	if err != nil {
		return nil, wrap("open", err)
	}

	return &Repo{repository: repository, runner: runner, path: path, who: who}, nil
}

// Head returns the commit hash HEAD points at.
func (r *Repo) Head() (string, error) {
	head, err := r.repository.Head()
	if err != nil {
		return "", wrap("head", err)
	}

	return head.Hash().String(), nil
}

// CommitAll stages every change in the worktree and commits it.
func (r *Repo) CommitAll(message string) (string, error) {
	tree, err := r.repository.Worktree()
	if err != nil {
		return "", wrap("commit", err)
	}

	err = tree.AddWithOptions(&gogit.AddOptions{All: true, Path: "", Glob: "", SkipStatus: false})
	if err != nil {
		return "", wrap("commit", err)
	}

	hash, err := tree.Commit(message, &gogit.CommitOptions{
		All:               false,
		AllowEmptyCommits: false,
		Author:            &object.Signature{Name: r.who.Name, Email: r.who.Email, When: time.Now()},
		Committer:         nil,
		Parents:           nil,
		SignKey:           nil,
		Signer:            nil,
		Amend:             false,
	})
	if err != nil {
		return "", wrap("commit", err)
	}

	return hash.String(), nil
}

// Branch creates a branch at HEAD.
func (r *Repo) Branch(name string) error {
	head, err := r.repository.Head()
	if err != nil {
		return wrap("branch", err)
	}

	err = r.repository.Storer.SetReference(
		plumbing.NewHashReference(plumbing.NewBranchReferenceName(name), head.Hash()),
	)
	if err != nil {
		return wrap("branch", err)
	}

	return nil
}

// WorktreeAdd creates a linked worktree at path on a new branch.
func (r *Repo) WorktreeAdd(ctx context.Context, path, branch string) error {
	return r.binary(ctx, "worktree add", "worktree", "add", "-b", branch, path)
}

// Merge merges a branch into the current branch, with a merge commit.
func (r *Repo) Merge(ctx context.Context, branch string) error {
	return r.binary(ctx, "merge", "merge", "--no-ff", "--no-edit", branch)
}

// binary runs git in the repository with a fixed identity and no user config.
func (r *Repo) binary(ctx context.Context, operation string, args ...string) error {
	var stderr bytes.Buffer

	err := r.runner.Run(ctx, process.Command{
		Stdin:  nil,
		Stdout: nil,
		Stderr: &stderr,
		Path:   "git",
		Args:   append([]string{"-C", r.path}, args...),
		Env: append(os.Environ(),
			"GIT_CONFIG_GLOBAL=/dev/null", "GIT_CONFIG_NOSYSTEM=1",
			"GIT_AUTHOR_NAME="+r.who.Name, "GIT_AUTHOR_EMAIL="+r.who.Email,
			"GIT_COMMITTER_NAME="+r.who.Name, "GIT_COMMITTER_EMAIL="+r.who.Email),
	})
	if err == nil {
		return nil
	}

	code := CodeFailed
	if ctx.Err() != nil {
		code = CodeCanceled
	}

	return failure(code, fmt.Sprintf("git %s: %s", operation, strings.TrimSpace(stderr.String())), err)
}

func wrap(operation string, err error) error {
	code := CodeFailed
	if errors.Is(err, gogit.ErrRepositoryNotExists) || errors.Is(err, plumbing.ErrReferenceNotFound) {
		code = CodeNotFound
	}

	return failure(code, fmt.Sprintf("git %s: %v", operation, err), err)
}

func failure(code, message string, cause error) error {
	return &errs.Error{
		Cause:     cause,
		Code:      code,
		Message:   message,
		Hint:      "",
		ExitClass: errs.ExitFailure,
		Reported:  false,
	}
}
