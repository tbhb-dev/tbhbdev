// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package worktree discovers Git worktree directories without running git or reading Git env overrides.
package worktree

import (
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"strings"
)

// Triple holds the absolute paths of a Git worktree. Zero values mean outside a worktree.
type Triple struct {
	Root      string
	GitDir    string
	CommonDir string
}

var (
	errMissingGitDirPrefix = errors.New("missing gitdir prefix")
	errEmptyGitDirTarget   = errors.New("empty gitdir target")
	errEmptyCommonDir      = errors.New("empty commondir")
	errEmptyHEAD           = errors.New("empty HEAD")
	errMissingObjectsDir   = errors.New("missing objects directory")
	errMissingRefsDir      = errors.New("missing refs directory")
)

// Resolve walks upward from startDir to discover the enclosing Git worktree.
// It stops with a zero Triple when startDir is outside Git, inside a .git directory, or in a bare repository.
func Resolve(startDir string) (Triple, error) {
	var zero Triple

	dir, err := filepath.Abs(startDir)
	if err != nil {
		return zero, fmt.Errorf("resolve worktree path %s: %w", startDir, err)
	}

	dir = filepath.Clean(dir)

	for {
		isGit, gitErr := isGitDir(dir)
		if gitErr != nil {
			return zero, gitErr
		}

		if isGit {
			return zero, nil
		}

		triple, found, dotErr := checkDotGit(dir)
		if dotErr != nil {
			return zero, dotErr
		}

		if found {
			return triple, nil
		}

		parent := filepath.Dir(dir)
		if parent == dir {
			return zero, nil
		}

		dir = parent
	}
}

// IsRestrictedPath reports whether configPath (relative to cwd if not absolute) or its symlink target
// lies inside a Git worktree.
func IsRestrictedPath(cwd, configPath string) (bool, error) {
	target := configPath
	if !filepath.IsAbs(target) {
		target = filepath.Join(cwd, target)
	}

	target = filepath.Clean(target)

	triple, err := Resolve(filepath.Dir(target))
	if err != nil {
		return false, err
	}

	if triple.Root != "" {
		return true, nil
	}

	resolved, err := filepath.EvalSymlinks(target)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return false, nil
		}

		return false, fmt.Errorf("resolve symlink %s: %w", target, err)
	}

	triple, err = Resolve(filepath.Dir(resolved))
	if err != nil {
		return false, err
	}

	return triple.Root != "", nil
}

func checkDotGit(dir string) (Triple, bool, error) {
	var zero Triple

	dotGit := filepath.Join(dir, ".git")

	info, err := os.Stat(dotGit)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return zero, false, nil
		}

		return zero, false, fmt.Errorf("stat %s: %w", dotGit, err)
	}

	var gitDir string

	if info.IsDir() {
		gitDir = dotGit
	} else {
		gitDir, err = readGitDirFile(dotGit, dir)
		if err != nil {
			return zero, false, err
		}
	}

	commonDir, err := resolveCommonDir(gitDir)
	if err != nil {
		return zero, false, err
	}

	err = validateGitDir(gitDir, commonDir)
	if err != nil {
		return zero, false, err
	}

	return Triple{
		Root:      dir,
		GitDir:    gitDir,
		CommonDir: commonDir,
	}, true, nil
}

func readFile(path string) ([]byte, error) {
	data, err := fs.ReadFile(os.DirFS(filepath.Dir(path)), filepath.Base(path))
	if err != nil {
		return nil, fmt.Errorf("read %s: %w", path, err)
	}

	return data, nil
}

func readGitDirFile(dotGit, baseDir string) (string, error) {
	data, err := readFile(dotGit)
	if err != nil {
		return "", err
	}

	line := strings.TrimSpace(string(data))
	if !strings.HasPrefix(line, "gitdir:") {
		return "", fmt.Errorf("%s: %w", dotGit, errMissingGitDirPrefix)
	}

	target := strings.TrimSpace(strings.TrimPrefix(line, "gitdir:"))
	if target == "" {
		return "", fmt.Errorf("%s: %w", dotGit, errEmptyGitDirTarget)
	}

	if !filepath.IsAbs(target) {
		target = filepath.Join(baseDir, target)
	}

	return filepath.Clean(target), nil
}

func resolveCommonDir(gitDir string) (string, error) {
	commonFile := filepath.Join(gitDir, "commondir")

	data, err := readFile(commonFile)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return gitDir, nil
		}

		return "", err
	}

	target := strings.TrimSpace(string(data))
	if target == "" {
		return "", fmt.Errorf("%s: %w", commonFile, errEmptyCommonDir)
	}

	if !filepath.IsAbs(target) {
		target = filepath.Join(gitDir, target)
	}

	return filepath.Clean(target), nil
}

func isGitDir(dir string) (bool, error) {
	headPath := filepath.Join(dir, "HEAD")

	info, err := os.Stat(headPath)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return false, nil
		}

		return false, fmt.Errorf("stat %s: %w", headPath, err)
	}

	if info.IsDir() {
		return false, nil
	}

	commonDir, err := resolveCommonDir(dir)
	if err != nil {
		return false, err
	}

	return hasDir(filepath.Join(commonDir, "objects")) && hasDir(filepath.Join(commonDir, "refs")), nil
}

func validateGitDir(gitDir, commonDir string) error {
	headPath := filepath.Join(gitDir, "HEAD")

	data, err := readFile(headPath)
	if err != nil {
		return err
	}

	if strings.TrimSpace(string(data)) == "" {
		return fmt.Errorf("%s: %w", headPath, errEmptyHEAD)
	}

	if !hasDir(filepath.Join(commonDir, "objects")) {
		return fmt.Errorf("%s: %w", commonDir, errMissingObjectsDir)
	}

	if !hasDir(filepath.Join(commonDir, "refs")) {
		return fmt.Errorf("%s: %w", commonDir, errMissingRefsDir)
	}

	return nil
}

func hasDir(path string) bool {
	info, err := os.Stat(path)

	return err == nil && info.IsDir()
}
