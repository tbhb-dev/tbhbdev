// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"context"
	"crypto/ed25519"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

type promoteFixture struct {
	p       *promoter
	server  *httptest.Server
	applied map[string]result
	// releaseRequests counts requests to the releases list.
	releaseRequests int
	// onApplied runs while the applied request is in flight.
	onApplied func()
}

// newFixture serves a release list for the api and web components. A component
// named in bare has a release without release-image.json.
func newFixture(t *testing.T, image string, bare ...string) *promoteFixture {
	t.Helper()
	f := &promoteFixture{applied: map[string]result{}}
	mux := http.NewServeMux()
	f.server = httptest.NewServer(mux)
	t.Cleanup(f.server.Close)
	var releases []map[string]any
	for _, name := range []string{"api", "web"} {
		assets := []map[string]string{{"name": "release-image.json", "browser_download_url": f.server.URL + "/asset/" + name}}
		if strings.Contains(strings.Join(bare, " "), name) {
			assets = nil
		}
		releases = append(releases, map[string]any{"tag_name": "apps/" + name + "/v1.0.0", "assets": assets})
	}
	mux.HandleFunc("/releases", func(w http.ResponseWriter, _ *http.Request) { f.releaseRequests++; _ = json.NewEncoder(w).Encode(releases) })
	mux.HandleFunc("/asset/", func(w http.ResponseWriter, _ *http.Request) { fmt.Fprintf(w, `{"image":%q}`, image) })
	mux.HandleFunc("/applied", func(w http.ResponseWriter, _ *http.Request) {
		if f.onApplied != nil {
			f.onApplied()
		}
		_ = json.NewEncoder(w).Encode(f.applied)
	})
	dir := t.TempDir()
	keyFile := filepath.Join(dir, "key")
	if err := os.WriteFile(keyFile, []byte(base64.StdEncoding.EncodeToString(make([]byte, ed25519.SeedSize))), 0600); err != nil {
		t.Fatal(err)
	}
	p, err := newPromoter(promoteConfig{KeyFile: keyFile, Dir: dir, ReleasesURL: f.server.URL + "/releases", AppliedURL: f.server.URL + "/applied",
		Components: map[string]string{"api": "apps/api", "web": "apps/web"}})
	if err != nil {
		t.Fatal(err)
	}
	if p != nil {
		p.verifyDigest = func(context.Context, string) error { return nil }
		f.p = p
	}
	return f
}

func TestPromoteSignedLockIsAccepted(t *testing.T) {
	image := "test/image@sha256:" + strings.Repeat("a", 64)
	f := newFixture(t, image)
	if err := f.p.promoteDqt(t.Context()); err != nil {
		t.Fatal(err)
	}
	lock := httptest.NewServer(http.FileServer(http.Dir(f.p.Dir)))
	defer lock.Close()
	tampered := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		var signed signedLock
		data, _ := os.ReadFile(filepath.Join(f.p.Dir, "dqt.json"))
		_ = json.Unmarshal(data, &signed)
		signed.Payload = []byte(strings.Replace(string(signed.Payload), "dqt", "prd", 1))
		_ = json.NewEncoder(w).Encode(signed)
	}))
	defer tampered.Close()
	for _, tc := range []struct {
		url     string
		wantErr bool
		applies int
	}{{lock.URL + "/dqt.json", false, 2}, {tampered.URL, true, 0}} {
		applies := 0
		a := agent{config: config{Environment: "dqt", Key: f.p.key.Public().(ed25519.PublicKey), LockURL: tc.url,
			Compose: map[string]string{"api": "api.yaml", "web": "web.yaml"},
			Checks:  map[string]string{"api": f.server.URL + "/applied", "web": f.server.URL + "/applied"}},
			rejectedDir: t.TempDir(),
			docker: func(_ string, args ...string) ([]byte, error) {
				if args[3] == "up" {
					applies++
				}
				return nil, nil
			}}
		if err := a.reconcile(); (err != nil) != tc.wantErr || applies != tc.applies {
			t.Errorf("reconcile(%s) = %v, applies = %d, want error %v, applies %d", tc.url, err, applies, tc.wantErr, tc.applies)
		}
	}
}

func TestPromoteRefusesReleaseWithoutAsset(t *testing.T) {
	f := newFixture(t, "test/image@sha256:"+strings.Repeat("a", 64), "web")
	if err := f.p.promote(t.Context()); err == nil || !strings.Contains(err.Error(), "no release-image.json") {
		t.Errorf("promote() = %v, want a missing asset error", err)
	}
	if _, err := os.Stat(filepath.Join(f.p.Dir, "dqt.json")); !os.IsNotExist(err) {
		t.Errorf("dqt lock written for a release without an asset: %v", err)
	}
}

func TestPromotePrdWaitsForPassedDqtAndNoHold(t *testing.T) {
	image := "test/image@sha256:" + strings.Repeat("a", 64)
	f := newFixture(t, image)
	prd := filepath.Join(f.p.Dir, "prd.json")
	written := func(step string) bool {
		t.Helper()
		if err := f.p.promote(t.Context()); err != nil {
			t.Fatalf("%s: promote() = %v", step, err)
		}
		_, err := os.Stat(prd)
		return err == nil
	}
	f.applied = map[string]result{"api": {Image: image, Check: "passed"}, "web": {Image: image, Check: "GET /version: 503"}}
	if written("web failed") {
		t.Fatal("prd lock written before dqt passed every digest")
	}
	f.applied["web"] = result{Image: image, Check: "passed"}
	hold := filepath.Join(f.p.Dir, "hold-prd")
	if err := os.WriteFile(hold, nil, 0600); err != nil {
		t.Fatal(err)
	}
	if written("hold") {
		t.Fatal("prd lock written under hold-prd")
	}
	if err := os.Remove(hold); err != nil {
		t.Fatal(err)
	}
	if !written("passed") {
		t.Fatal("prd lock not written after dqt passed")
	}
	data, _ := os.ReadFile(prd)
	var signed signedLock
	if err := json.Unmarshal(data, &signed); err != nil || !ed25519.Verify(f.p.key.Public().(ed25519.PublicKey), signed.Payload, signed.Signature) ||
		!strings.Contains(string(signed.Payload), `"environment":"prd"`) {
		t.Errorf("prd lock = %s, %v", signed.Payload, err)
	}
}

func TestPromoteRequestsReleasesOncePerInterval(t *testing.T) {
	f := newFixture(t, "test/image@sha256:"+strings.Repeat("a", 64))
	now := time.Now()
	f.p.now = func() time.Time { return now }
	for range 4 { // 30-second polls
		if err := f.p.promote(t.Context()); err != nil {
			t.Fatal(err)
		}
		now = now.Add(30 * time.Second)
	}
	if f.releaseRequests != 1 {
		t.Errorf("releases requests in two minutes minus a poll = %d, want 1", f.releaseRequests)
	}
	if err := f.p.promote(t.Context()); err != nil {
		t.Fatal(err)
	}
	if f.releaseRequests != 2 {
		t.Errorf("releases requests after the interval = %d, want 2", f.releaseRequests)
	}
}

func TestPromotePrdHoldDuringAppliedRequest(t *testing.T) {
	image := "test/image@sha256:" + strings.Repeat("a", 64)
	f := newFixture(t, image)
	f.applied = map[string]result{"api": {Image: image, Check: "passed"}, "web": {Image: image, Check: "passed"}}
	f.onApplied = func() {
		if err := os.WriteFile(filepath.Join(f.p.Dir, "hold-prd"), nil, 0600); err != nil {
			t.Error(err)
		}
	}
	if err := f.p.promote(t.Context()); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Join(f.p.Dir, "prd.json")); !os.IsNotExist(err) {
		t.Errorf("prd lock written after hold-prd appeared during the applied request: %v", err)
	}
}

func TestPromoteRefusesUnattestedDigestAndAcceptsAttestedOne(t *testing.T) {
	image := "registry.example.invalid/tbhb-dev/tbhbdev-api@sha256:" + strings.Repeat("a", 64)
	f := newFixture(t, image)
	f.applied = map[string]result{"api": {Image: image, Check: "passed"}, "web": {Image: image, Check: "passed"}}

	var attested bool
	f.p.verifyDigest = func(_ context.Context, ref string) error {
		if !attested {
			return fmt.Errorf("no attestation for %s", ref)
		}
		return nil
	}

	if err := f.p.promote(t.Context()); err == nil || !strings.Contains(err.Error(), "no attestation") {
		t.Fatalf("promote() = %v, want attestation refusal", err)
	}
	if _, err := os.Stat(filepath.Join(f.p.Dir, "dqt.json")); !os.IsNotExist(err) {
		t.Errorf("dqt lock written for unattested digest: %v", err)
	}

	attested = true
	f.p.lastReleases = time.Time{}
	if err := f.p.promote(t.Context()); err != nil {
		t.Fatalf("promote() with attested digest = %v", err)
	}
	for _, env := range []string{"dqt.json", "prd.json"} {
		if _, err := os.Stat(filepath.Join(f.p.Dir, env)); err != nil {
			t.Errorf("%s not written for attested digest: %v", env, err)
		}
	}
}
