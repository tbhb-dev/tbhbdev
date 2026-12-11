// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"bytes"
	"context"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/cli"
)

const versionLeaf = "version"

func noEnv(string) string { return "" }

func run(ctx context.Context, args ...string) (int, string) {
	var stdout, stderr bytes.Buffer

	code := cli.Run(ctx, args, &stdout, &stderr, noEnv)

	return code, stdout.String() + stderr.String()
}

// TestLeafExitCodes runs each leaf and checks its exit code.
func TestLeafExitCodes(t *testing.T) {
	t.Parallel()

	tests := []struct {
		name string
		args []string
		want int
	}{
		{versionLeaf, []string{versionLeaf}, 0},
		{"version with a bad flag", []string{versionLeaf, "--nope"}, 2},
		{"root with a bad flag", []string{"--nope"}, 2},
		{"no leaf", nil, 2},
		{"unknown leaf", []string{"bogus"}, 2},
	}

	for _, leaf := range tests {
		t.Run(leaf.name, func(t *testing.T) {
			t.Parallel()

			code, out := run(t.Context(), leaf.args...)
			if code != leaf.want {
				t.Fatalf("exit %d, want %d: %s", code, leaf.want, out)
			}
		})
	}
}

// TestOrdinaryFailureExitsOne checks that a failure that is not a usage error exits 1.
func TestOrdinaryFailureExitsOne(t *testing.T) {
	t.Parallel()

	getenv := func(key string) string {
		if key == "TBHBDEV_OUTPUT" {
			return "bogus"
		}

		return ""
	}

	var stdout, stderr bytes.Buffer

	code := cli.Run(t.Context(), []string{versionLeaf}, &stdout, &stderr, getenv)
	if code != 1 {
		t.Fatalf("exit %d, want 1: %s%s", code, stdout.String(), stderr.String())
	}
}

// TestVersionModes checks that the version leaf writes plain text by default and JSON on request.
func TestVersionModes(t *testing.T) {
	t.Parallel()

	tests := []struct {
		name string
		want string
		args []string
	}{
		{"plain", "dev\n", []string{versionLeaf}},
		{"json", "{\"version\":\"dev\"}\n", []string{versionLeaf, "--json"}},
	}

	for _, mode := range tests {
		t.Run(mode.name, func(t *testing.T) {
			t.Parallel()

			code, out := run(t.Context(), mode.args...)
			if code != 0 || out != mode.want {
				t.Fatalf("exit %d, output %q, want exit 0 and %q", code, out, mode.want)
			}
		})
	}
}
