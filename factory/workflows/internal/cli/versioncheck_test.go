// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"strings"
	"testing"
)

const (
	// unreachable is an address nothing listens on; a usage error must exit before dialing it.
	unreachable = "127.0.0.1:1"
	checkLeaf   = "version-check"
	addressFlag = "--address"
	deployment  = "factory-test"
	buildID     = "build-1"
)

// TestVersionCheckNeedsDeploymentFlags checks that a missing deployment name or build ID exits 2 before it connects.
func TestVersionCheckNeedsDeploymentFlags(t *testing.T) {
	t.Parallel()

	for _, args := range [][]string{
		{checkLeaf, addressFlag, unreachable},
		{checkLeaf, addressFlag, unreachable, "--deployment-name", deployment},
		{checkLeaf, addressFlag, unreachable, "--build-id", buildID},
	} {
		code, out := run(t.Context(), args...)
		if code != 2 {
			t.Fatalf("%v exit %d, want 2: %s", args, code, out)
		}
	}
}

// TestVersionCheckNeedsBothKeyFiles checks that a client certificate without its key fails before it connects.
func TestVersionCheckNeedsBothKeyFiles(t *testing.T) {
	t.Parallel()

	code, out := run(t.Context(), checkLeaf, addressFlag, unreachable, "--deployment-name", deployment,
		"--build-id", buildID, "--tls-cert", "client.pem")
	if code != 1 {
		t.Fatalf("exit %d, want 1: %s", code, out)
	}

	if !strings.Contains(out, "--tls-cert and --tls-key go together") {
		t.Fatalf("output %q lacks the key pair diagnostic", out)
	}
}
