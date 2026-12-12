// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package sandbox renders the common sandbox-runtime policy, runs the
// confinement probe, and starts a harness command inside srt with stdio intact.
package sandbox

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"path"
	"slices"
	"strings"

	_ "embed"
)

//go:embed common_policy.json
var commonPolicyTemplate []byte

var (
	errUnsupportedOS      = errors.New("unsupported OS")
	errAgyUnsupported     = errors.New("no agy run starts inside the sandbox in version 1")
	errWorkspaceOutside   = errors.New("workspace is outside workspaces root")
	errMacOSNeedsKeychain = errors.New("a macOS policy needs the connect keychain path")
	errUnsafeWriteRoot    = errors.New("write root holds ~, private or proof")
)

// OS identifies the host operating system for policy rendering.
type OS string

const (
	// OSLinux selects Linux temp roots and rules.
	OSLinux OS = "linux"
	// OSMacOS selects macOS temp roots, keychain, and other-user denials.
	OSMacOS OS = "macos"
)

// Harness identifies the agent harness being started.
type Harness string

const (
	// HarnessClaude selects Claude Code.
	HarnessClaude Harness = "claude"
	// HarnessCodex selects Codex.
	HarnessCodex Harness = "codex"
	// HarnessAgy selects Antigravity (refused in version 1).
	HarnessAgy Harness = "agy"
)

const extraAllowWriteCount = 2

// PolicyInputs holds the per-run values merged into common_policy.json.
type PolicyInputs struct {
	OS              OS
	Harness         Harness
	StateRoot       string
	RunID           string
	Workspace       string
	WorkspacesRoot  string
	RunLog          string
	SteeringDir     string
	ConnectKeychain string
	Caches          []string
	InstalledTools  []string
	OtherUserHomes  []string
}

type policyTemplate struct {
	TempRoots  map[OS][]string `json:"tempRoots"`
	Filesystem struct {
		AllowRead  []string `json:"allowRead"`
		AllowWrite []string `json:"allowWrite"`
		DenyRead   []string `json:"denyRead"`
		DenyWrite  []string `json:"denyWrite"`
	} `json:"filesystem"`
	EnableWeakerNetworkIsolation bool `json:"enableWeakerNetworkIsolation"`
}

type renderedPolicy struct {
	Filesystem                   renderedFilesystem `json:"filesystem"`
	EnableWeakerNetworkIsolation bool               `json:"enableWeakerNetworkIsolation"`
}

type renderedFilesystem struct {
	AllowRead  []string `json:"allowRead"`
	AllowWrite []string `json:"allowWrite"`
	DenyRead   []string `json:"denyRead"`
	DenyWrite  []string `json:"denyWrite"`
}

// RenderPolicy renders the deterministic common sandbox-runtime policy JSON.
func RenderPolicy(inputs PolicyInputs) ([]byte, error) {
	var tmpl policyTemplate

	err := json.Unmarshal(commonPolicyTemplate, &tmpl)
	if err != nil {
		return nil, fmt.Errorf("parse common policy template: %w", err)
	}

	tempRoots, ok := tmpl.TempRoots[inputs.OS]
	if !ok {
		return nil, fmt.Errorf("%w: %q", errUnsupportedOS, inputs.OS)
	}

	runDir := path.Join(inputs.StateRoot, "runs", inputs.RunID)
	replacer := strings.NewReplacer(
		"{run}", runDir,
		"{workspace}", inputs.Workspace,
		"{workspaces_root}", inputs.WorkspacesRoot,
		"{state_root}", inputs.StateRoot,
	)

	capWrite := len(tmpl.Filesystem.AllowWrite) + extraAllowWriteCount + len(inputs.Caches) + len(tempRoots)
	allowWrite := make([]string, 0, capWrite)
	allowWrite = append(allowWrite, fillEntries(replacer, tmpl.Filesystem.AllowWrite)...)
	allowWrite = append(allowWrite, inputs.RunLog, inputs.SteeringDir)
	allowWrite = append(allowWrite, inputs.Caches...)
	allowWrite = append(allowWrite, tempRoots...)

	err = validatePolicyInputs(inputs, runDir, allowWrite)
	if err != nil {
		return nil, err
	}

	denyRead := fillEntries(replacer, tmpl.Filesystem.DenyRead)
	denyWrite := slices.Concat(fillEntries(replacer, tmpl.Filesystem.DenyWrite), inputs.InstalledTools)

	if inputs.Harness == HarnessCodex {
		denyWrite = append(denyWrite, path.Join(runDir, "harness", "codex", "auth.json"))
	}

	if inputs.OS == OSMacOS {
		denyRead = append(denyRead, inputs.ConnectKeychain)
		denyRead = append(denyRead, inputs.OtherUserHomes...)
	}

	out := renderedPolicy{
		EnableWeakerNetworkIsolation: tmpl.EnableWeakerNetworkIsolation,
		Filesystem: renderedFilesystem{
			AllowRead:  fillEntries(replacer, tmpl.Filesystem.AllowRead),
			AllowWrite: allowWrite,
			DenyRead:   denyRead,
			DenyWrite:  denyWrite,
		},
	}

	encoded, err := json.MarshalIndent(out, "", "  ")
	if err != nil {
		return nil, fmt.Errorf("marshal rendered policy: %w", err)
	}

	return append(encoded, '\n'), nil
}

// PolicyDigest returns the sha256:<hex> digest of a rendered policy.
func PolicyDigest(policy []byte) string {
	sum := sha256.Sum256(policy)

	return "sha256:" + hex.EncodeToString(sum[:])
}

func fillEntries(replacer *strings.Replacer, entries []string) []string {
	out := make([]string, len(entries))
	for i, entry := range entries {
		out[i] = replacer.Replace(entry)
	}

	return out
}

func validatePolicyInputs(inputs PolicyInputs, runDir string, writeRoots []string) error {
	if inputs.Harness == HarnessAgy {
		return errAgyUnsupported
	}

	if !isStrictSubpath(inputs.WorkspacesRoot, inputs.Workspace) {
		return fmt.Errorf("%w: %q not in %q", errWorkspaceOutside, inputs.Workspace, inputs.WorkspacesRoot)
	}

	if inputs.OS == OSMacOS && inputs.ConnectKeychain == "" {
		return errMacOSNeedsKeychain
	}

	privateDir := path.Join(runDir, "private")
	proofDir := path.Join(runDir, "proof")

	for _, root := range writeRoots {
		if strings.HasPrefix(root, "~") || pathsOverlap(root, privateDir) || pathsOverlap(root, proofDir) {
			return fmt.Errorf("%w: %q", errUnsafeWriteRoot, root)
		}
	}

	return nil
}

func isStrictSubpath(parent, child string) bool {
	cleanParent := path.Clean(parent)
	cleanChild := path.Clean(child)

	return cleanChild != cleanParent && strings.HasPrefix(cleanChild, cleanParent+"/")
}

func pathsOverlap(first, second string) bool {
	one := path.Clean(first)
	two := path.Clean(second)

	return one == two || strings.HasPrefix(one, two+"/") || strings.HasPrefix(two, one+"/")
}
