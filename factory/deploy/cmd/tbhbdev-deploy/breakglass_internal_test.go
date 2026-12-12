// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"crypto/ed25519"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestBreakGlassDeploysOneComponentWithoutReleases(t *testing.T) {
	hotfix := "test/image@sha256:" + strings.Repeat("c", 64)
	f := newFixture(t, "test/image@sha256:"+strings.Repeat("a", 64))
	f.p.now = func() time.Time { return time.Date(2026, 12, 12, 9, 0, 0, 0, time.UTC) }
	f.server.Close() // The release list is unreachable, as when the PR workflow is broken.
	if err := f.p.breakGlass("dqt", "api", hotfix, "workflow stuck", "operator"); err != nil {
		t.Fatal(err)
	}
	data, _ := os.ReadFile(filepath.Join(f.p.Dir, "dqt.json"))
	var signed signedLock
	if err := json.Unmarshal(data, &signed); err != nil || !ed25519.Verify(f.p.key.Public().(ed25519.PublicKey), signed.Payload, signed.Signature) ||
		string(signed.Payload) != `{"environment":"dqt","images":{"api":"`+hotfix+`"}}` {
		t.Errorf("dqt lock = %s, %v", signed.Payload, err)
	}
	record, _ := os.ReadFile(filepath.Join(f.p.Dir, "break-glass.jsonl"))
	for _, want := range []string{`"operator":"operator"`, `"component":"api"`, `"reason":"workflow stuck"`, `"at":"2026-12-12T09:00:00Z"`, hotfix} {
		if !strings.Contains(string(record), want) {
			t.Errorf("record %s lacks %s", record, want)
		}
	}
	if err := f.p.promoteDqt(t.Context()); err != nil {
		t.Fatal(err)
	}
	after, _ := os.ReadFile(filepath.Join(f.p.Dir, "dqt.json"))
	if string(after) != string(data) {
		t.Error("promote replaced the break-glass lock while hold-dqt exists")
	}
}

func TestBreakGlassRefusals(t *testing.T) {
	pinned := "test/image@sha256:" + strings.Repeat("c", 64)
	for _, tc := range []struct{ name, env, component, image, reason string }{
		{"unknown environment", "stg", "api", pinned, "r"},
		{"unknown component", "dqt", "nope", pinned, "r"},
		{"unpinned image", "dqt", "api", "test/image:latest", "r"},
		{"no reason", "dqt", "api", pinned, ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newFixture(t, pinned)
			if err := f.p.breakGlass(tc.env, tc.component, tc.image, tc.reason, "operator"); err == nil {
				t.Fatal("breakGlass() = nil, want an error")
			}
			if entries, _ := os.ReadDir(f.p.Dir); len(entries) != 1 { // only the key file
				t.Errorf("refused break-glass left %d files, want only the key", len(entries))
			}
		})
	}
}
