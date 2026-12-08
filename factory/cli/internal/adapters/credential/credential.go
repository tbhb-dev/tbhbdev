// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package credential resolves the real gh executable and reads session GitHub tokens.
package credential

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"slices"
	"strings"
)

const (
	ghBinary         = "gh"
	ghHost           = "github.com"
	defaultExecPath  = "/bin:/usr/bin"
	shimHeaderBytes  = 512
	execPermMask     = 0o111
	shimMarker       = "# tbhbdev gh-shim (tbhbdev install)"
	legacyShimMarker = "# tbhbdev alpha gh-shim (tbhbdev alpha install)"
)

// ErrAuthRequired reports a missing gh executable, failed token lookup, or empty token.
var ErrAuthRequired = errors.New("GitHub credential required")

// Command describes a child process invocation.
type Command struct {
	Stdin  io.Reader
	Stdout io.Writer
	Stderr io.Writer
	Path   string
	Args   []string
	Env    []string
}

// Runner executes child commands.
type Runner interface {
	Run(ctx context.Context, command Command) error
}

// RealGH returns the first executable gh on PATH that is not a tbhbdev shim.
func RealGH(env []string) (string, error) {
	pathVal, hasPath := lookupEnv(env, "PATH")
	if !hasPath {
		pathVal = defaultExecPath
	}

	for _, entry := range filepath.SplitList(pathVal) {
		if entry == "" {
			continue
		}

		candidate := filepath.Join(entry, ghBinary)
		if !isExecutableFile(candidate) || isShim(candidate) {
			continue
		}

		return candidate, nil
	}

	return "", fmt.Errorf("%w: no gh on PATH besides the shim", ErrAuthRequired)
}

// Token reads the session's GitHub token from the real gh executable.
func Token(ctx context.Context, runner Runner, env []string) (string, error) {
	ghPath, err := RealGH(env)
	if err != nil {
		return "", err
	}

	var stdout, stderr bytes.Buffer

	childEnv := setEnv(envWithoutShims(env), "GH_PROMPT_DISABLED", "1")

	runErr := runner.Run(ctx, Command{
		Path:   ghPath,
		Args:   []string{"auth", "token", "--hostname", ghHost},
		Env:    childEnv,
		Stdin:  strings.NewReader(""),
		Stdout: &stdout,
		Stderr: &stderr,
	})
	if runErr != nil {
		if errors.Is(runErr, context.Canceled) || errors.Is(runErr, context.DeadlineExceeded) {
			return "", fmt.Errorf("run %s: %w", ghPath, runErr)
		}

		return "", fmt.Errorf("%w: gh auth token failed", ErrAuthRequired)
	}

	token := strings.TrimSpace(stdout.String())
	if token == "" {
		return "", fmt.Errorf("%w: empty token from gh auth token", ErrAuthRequired)
	}

	return token, nil
}

func isExecutableFile(path string) bool {
	info, err := os.Stat(path)
	if err != nil {
		return false
	}

	return info.Mode().IsRegular() && info.Mode().Perm()&execPermMask != 0
}

func isShim(path string) bool {
	file, err := os.Open(filepath.Clean(path))
	if err != nil {
		return false
	}
	defer file.Close() //nolint:errcheck // read-only header inspection

	buf := make([]byte, shimHeaderBytes)
	count, readErr := io.ReadFull(file, buf)

	if readErr != nil && !errors.Is(readErr, io.EOF) && !errors.Is(readErr, io.ErrUnexpectedEOF) {
		return false
	}

	head := buf[:count]

	return bytes.Contains(head, []byte(shimMarker)) || bytes.Contains(head, []byte(legacyShimMarker))
}

func envWithoutShims(env []string) []string {
	pathVal, hasPath := lookupEnv(env, "PATH")
	if !hasPath {
		return slices.Clone(env)
	}

	filtered := make([]string, 0, len(filepath.SplitList(pathVal)))
	for _, entry := range filepath.SplitList(pathVal) {
		if entry == "" || isShim(filepath.Join(entry, ghBinary)) {
			continue
		}

		filtered = append(filtered, entry)
	}

	return setEnv(env, "PATH", strings.Join(filtered, string(os.PathListSeparator)))
}

func lookupEnv(env []string, key string) (string, bool) {
	prefix := key + "="
	for _, entry := range env {
		if val, ok := strings.CutPrefix(entry, prefix); ok {
			return val, true
		}
	}

	return "", false
}

func setEnv(env []string, key, value string) []string {
	prefix := key + "="
	out := make([]string, 0, len(env)+1)
	replaced := false

	for _, entry := range env {
		if strings.HasPrefix(entry, prefix) {
			if !replaced {
				out = append(out, prefix+value)
				replaced = true
			}

			continue
		}

		out = append(out, entry)
	}

	if !replaced {
		out = append(out, prefix+value)
	}

	return out
}
