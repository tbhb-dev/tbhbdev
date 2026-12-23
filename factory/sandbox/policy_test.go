// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package sandbox_test

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"slices"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/sandbox"
)

func baseInputs() sandbox.PolicyInputs {
	return sandbox.PolicyInputs{
		OS:              sandbox.OSLinux,
		Harness:         sandbox.HarnessClaude,
		StateRoot:       "/state",
		RunID:           "r1",
		Workspace:       "/work/repo",
		WorkspacesRoot:  "/work",
		RunLog:          "/state/logs/r1.log",
		SteeringDir:     "/state/steering/r1",
		ConnectKeychain: "",
		Caches:          []string{"/cache/bazel"},
		InstalledTools:  []string{"/usr/local/bin/srt"},
		OtherUserHomes:  nil,
	}
}

func TestRenderPolicy(t *testing.T) {
	t.Parallel()

	got, err := sandbox.RenderPolicy(baseInputs())
	if err != nil {
		t.Fatalf("RenderPolicy() error = %v", err)
	}

	if !bytes.HasSuffix(got, []byte("}\n")) {
		t.Errorf("policy does not end with }\\n: %q", got)
	}

	var parsed struct {
		Filesystem struct {
			AllowRead  []string `json:"allowRead"`
			AllowWrite []string `json:"allowWrite"`
			DenyRead   []string `json:"denyRead"`
			DenyWrite  []string `json:"denyWrite"`
		} `json:"filesystem"`
		EnableWeakerNetworkIsolation bool `json:"enableWeakerNetworkIsolation"`
	}

	unmarshalErr := json.Unmarshal(got, &parsed)
	if unmarshalErr != nil {
		t.Fatalf("json.Unmarshal() error = %v", unmarshalErr)
	}

	if !parsed.EnableWeakerNetworkIsolation {
		t.Error("enableWeakerNetworkIsolation = false, want true")
	}

	if !slices.Contains(parsed.Filesystem.AllowRead, "/state/runs/r1/proof") {
		t.Errorf("allowRead missing proof dir: %v", parsed.Filesystem.AllowRead)
	}

	if !slices.Contains(parsed.Filesystem.DenyRead, "/state/runs/r1/private") {
		t.Errorf("denyRead missing private dir: %v", parsed.Filesystem.DenyRead)
	}

	for _, signIn := range []string{"antigravity-oauth-token", "antigravity-oauth-token-unified"} {
		if !slices.Contains(parsed.Filesystem.DenyRead, "~/.gemini/antigravity-cli/"+signIn) {
			t.Errorf("denyRead missing %s: %v", signIn, parsed.Filesystem.DenyRead)
		}
	}

	sum := sha256.Sum256(got)
	wantDigest := "sha256:" + hex.EncodeToString(sum[:])

	if gotDigest := sandbox.PolicyDigest(got); gotDigest != wantDigest {
		t.Errorf("PolicyDigest() = %q, want %q", gotDigest, wantDigest)
	}
}

func TestRenderPolicyMacOSAndCodex(t *testing.T) {
	t.Parallel()

	inputs := baseInputs()
	inputs.OS = sandbox.OSMacOS
	inputs.Harness = sandbox.HarnessCodex
	inputs.ConnectKeychain = "/Users/agent/connect.keychain-db"
	inputs.OtherUserHomes = []string{"/Users/other"}

	got, err := sandbox.RenderPolicy(inputs)
	if err != nil {
		t.Fatalf("RenderPolicy() error = %v", err)
	}

	var parsed struct {
		Filesystem struct {
			AllowWrite []string `json:"allowWrite"`
			DenyRead   []string `json:"denyRead"`
			DenyWrite  []string `json:"denyWrite"`
		} `json:"filesystem"`
	}

	unmarshalErr := json.Unmarshal(got, &parsed)
	if unmarshalErr != nil {
		t.Fatalf("json.Unmarshal() error = %v", unmarshalErr)
	}

	if !slices.Contains(parsed.Filesystem.AllowWrite, "/private/tmp") {
		t.Errorf("macos allowWrite missing /private/tmp: %v", parsed.Filesystem.AllowWrite)
	}

	if !slices.Contains(parsed.Filesystem.DenyRead, inputs.ConnectKeychain) {
		t.Errorf("macos denyRead missing keychain: %v", parsed.Filesystem.DenyRead)
	}

	if !slices.Contains(parsed.Filesystem.DenyWrite, "/state/runs/r1/harness/codex/auth.json") {
		t.Errorf("codex denyWrite missing auth.json: %v", parsed.Filesystem.DenyWrite)
	}
}

func TestRenderPolicyRefusesUnsafeInputs(t *testing.T) {
	t.Parallel()

	for _, testCase := range []struct {
		mutate func(*sandbox.PolicyInputs)
		name   string
	}{
		{name: "agy", mutate: func(in *sandbox.PolicyInputs) { in.Harness = sandbox.HarnessAgy }},
		{name: "outside", mutate: func(in *sandbox.PolicyInputs) { in.Workspace = "/elsewhere/repo" }},
		{name: "keychain", mutate: func(in *sandbox.PolicyInputs) { in.OS = sandbox.OSMacOS }},
		{name: "tilde", mutate: func(in *sandbox.PolicyInputs) { in.Caches = []string{"~/.cache"} }},
		{name: "private", mutate: func(in *sandbox.PolicyInputs) { in.Caches = []string{"/state/runs/r1/private"} }},
	} {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			inputs := baseInputs()
			testCase.mutate(&inputs)

			_, err := sandbox.RenderPolicy(inputs)
			if err == nil {
				t.Errorf("RenderPolicy() succeeded for %s, want error", testCase.name)
			}
		})
	}
}
