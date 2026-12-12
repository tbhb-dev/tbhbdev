// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package client

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/stretchr/testify/require"
)

func TestRunReadsPublishedPullRequest(t *testing.T) {
	t.Parallel()

	local := stubRunner(t, `{"v":1,"name":"poc-build-123","exit_code":0,"branch":"agent/poc-build-123",
	"pr":"42","head":"0123456789abcdef0123456789abcdef01234567"}`)
	got, err := local.Run(t.Context(), "poc-build-123", "Build issue 17.")
	require.NoError(t, err)
	require.Equal(t, 42, got.Number)
	require.Equal(t, "agent/poc-build-123", got.Branch)
	require.Equal(t, "0123456789abcdef0123456789abcdef01234567", got.Head)
}

func TestRunRejectsAnUnfinishedPublication(t *testing.T) {
	t.Parallel()

	local := stubRunner(t, `{"v":1,"name":"poc-build-123","exit_code":null,"pr":null}`)
	_, err := local.Run(t.Context(), "poc-build-123", "Build issue 17.")
	require.ErrorContains(t, err, "no completed publication")
}

func stubRunner(t *testing.T, result string) Client {
	t.Helper()

	script := `#!/bin/sh
set -eu
case "$1 $2 $3" in
	'agent run-host poc-build-123')
		test "$4" = -
		test "$5" = --prompt
		test "$(cat "$6")" = 'Build issue 17.'
		test "$(cat)" = '{}'
		touch "$0.launched"
		;;
	'agent ssh-serve result')
		test "$4" = poc-build-123
		test -f "$0.launched"
		printf '%s\n' '` + result + `'
		;;
	*) exit 99 ;;
esac
`

	path := filepath.Join(t.TempDir(), "tbhbdev")
	// #nosec G306 -- The private runner stub must be executable.
	require.NoError(t, os.WriteFile(path, []byte(script), 0o700))

	return Client{executable: path, request: []byte("{}")}
}
