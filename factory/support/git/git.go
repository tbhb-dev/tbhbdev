// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package git reads HEAD from standard Git repository metadata. It uses
// system Git for other formats and for repository writes.
//
// Every failure is an *errs.Error whose Code is one of CodeNotFound,
// CodeFailed, or CodeCanceled.
package git

import (
	"bytes"
	"context"
	"encoding/hex"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"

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

// Open opens the repository at path. Git handles extensions and unusual
// layouts as well as discovery errors that need Git's diagnostics.
func Open(ctx context.Context, path string, who Identity, runner Runner) (*Repo, error) {
	repo := &Repo{runner: runner, path: path, who: who}

	err := ctx.Err()
	if err != nil {
		return nil, gitError(ctx, "open", err.Error(), err)
	}

	if _, head := repositoryHead(path); head == "" {
		_, err = repo.run(ctx, "open", "rev-parse", "--git-dir")
		if err != nil {
			return nil, err
		}
	}

	return repo, nil
}

// Head returns the commit hash HEAD points at. It reads metadata afresh to
// see external ref writes and delegates unresolved refs to Git.
func (r *Repo) Head(ctx context.Context) (string, error) {
	err := ctx.Err()
	if err != nil {
		return "", gitError(ctx, "head", err.Error(), err)
	}

	common, head := repositoryHead(r.path)
	if ref, symbolic := strings.CutPrefix(head, "ref: "); symbolic {
		head = branchHash(common, ref)
	}

	if head != "" {
		return head, nil
	}

	return r.run(ctx, "head", "rev-parse", "--verify", "HEAD")
}

// repositoryHead recognizes the files layout for SHA-1 repositories. An empty
// HEAD delegates discovery or ref resolution to Git.
func repositoryHead(path string) (string, string) {
	dir := gitDirectory(path)
	if dir == "" {
		return "", ""
	}

	common := dir
	link, err := readMetadata(dir, "commondir")

	switch {
	case err == nil:
		common = metadataPath(dir, strings.TrimRight(string(link), "\r\n"))
	case !errors.Is(err, os.ErrNotExist):
		return "", ""
	}

	if !standardRepository(common) {
		return "", ""
	}

	data, err := readMetadata(dir, "HEAD")
	if err != nil {
		return "", ""
	}

	head := strings.TrimSpace(string(data))
	if strings.HasPrefix(head, "ref: refs/heads/") {
		return common, head
	}

	return common, objectID(head)
}

func gitDirectory(path string) string {
	path, err := filepath.EvalSymlinks(path)
	if err != nil || !isDirectory(path) {
		return ""
	}

	dir, err := filepath.Abs(path)
	if err != nil {
		return ""
	}

	for {
		marker := filepath.Join(dir, ".git")
		info, markerErr := os.Stat(marker)

		switch {
		case markerErr == nil:
			return gitMarker(dir, marker, info)
		case !errors.Is(markerErr, os.ErrNotExist):
			return ""
		}

		if isDirectory(filepath.Join(dir, "objects")) && isDirectory(filepath.Join(dir, "refs")) {
			return dir
		}

		parent := filepath.Dir(dir)
		if parent == dir {
			return ""
		}

		dir = parent
	}
}

func gitMarker(dir, marker string, info os.FileInfo) string {
	switch {
	case info.IsDir():
		return marker
	case !info.Mode().IsRegular():
		return ""
	}

	data, err := readMetadata(dir, ".git")
	if err != nil {
		return ""
	}

	target, ok := strings.CutPrefix(strings.TrimRight(string(data), "\r\n"), "gitdir: ")
	if !ok || target == "" {
		return ""
	}

	return metadataPath(dir, target)
}

func metadataPath(dir, path string) string {
	if filepath.IsAbs(path) {
		return filepath.Clean(path)
	}

	return filepath.Join(dir, path)
}

func isDirectory(path string) bool {
	root, err := os.OpenRoot(path)
	if err != nil {
		return false
	}

	return root.Close() == nil
}

func readMetadata(dir, name string) ([]byte, error) {
	root, err := os.OpenRoot(dir)
	if err != nil {
		return nil, fmt.Errorf("open Git metadata directory: %w", err)
	}

	data, readErr := root.ReadFile(name)

	return data, errors.Join(readErr, root.Close())
}

func standardRepository(dir string) bool {
	config, err := readMetadata(dir, "config")
	if err != nil && !errors.Is(err, os.ErrNotExist) {
		return false
	}

	for line := range strings.Lines(string(config)) {
		line = strings.ToLower(strings.TrimSpace(line))
		section := strings.TrimSpace(strings.TrimPrefix(line, "["))

		if strings.HasPrefix(section, "extensions") || strings.HasPrefix(section, "include") {
			return false
		}

		key, value, _ := strings.Cut(line, "=")
		if strings.TrimSpace(key) == "repositoryformatversion" && strings.TrimSpace(value) != "0" {
			return false
		}
	}

	return isDirectory(filepath.Join(dir, "objects")) && isDirectory(filepath.Join(dir, "refs"))
}

func branchHash(common, ref string) string {
	path, err := filepath.Localize(ref)
	if err != nil {
		return ""
	}

	data, err := readMetadata(common, path)
	switch {
	case err == nil:
		return objectID(strings.TrimSpace(string(data)))
	case !errors.Is(err, os.ErrNotExist):
		return ""
	}

	data, err = readMetadata(common, "packed-refs")
	if err != nil {
		return ""
	}

	for line := range strings.Lines(string(data)) {
		hash, name, _ := strings.Cut(strings.TrimRight(line, "\r\n"), " ")
		if name == ref {
			return objectID(hash)
		}
	}

	return ""
}

func objectID(text string) string {
	const sha1HexSize = 40

	if len(text) != sha1HexSize {
		return ""
	}

	_, err := hex.DecodeString(text)
	if err != nil {
		return ""
	}

	return strings.ToLower(text)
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

// WorktreeAdd uses system Git to register and check out linked worktrees.
func (r *Repo) WorktreeAdd(ctx context.Context, path, branch string) error {
	_, err := r.run(ctx, "worktree add", "worktree", "add", "-b", branch, path)

	return err
}

// Merge uses system Git to write merge commits and preserve the conflict index.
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
	case isNotFound(message):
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
