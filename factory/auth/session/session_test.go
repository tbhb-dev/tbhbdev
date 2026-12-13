// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package session_test

import (
	"bytes"
	"encoding/base64"
	"errors"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/auth/session"
)

const (
	oldKey = "k1:000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"
	newKey = "k2:1f1e1d1c1b1a191817161514131211100f0e0d0c0b0a09080706050403020100"
)

func loadKeys(t *testing.T, lines ...string) session.Keys {
	t.Helper()

	path := filepath.Join(t.TempDir(), "keys")

	err := os.WriteFile(path, []byte(strings.Join(lines, "\n")+"\n"), 0o600)
	if err != nil {
		t.Fatal(err)
	}

	keys, err := session.LoadKeys(path)
	if err != nil {
		t.Fatal(err)
	}

	return keys
}

func TestSealAndOpenAcrossKeyRotation(t *testing.T) {
	t.Parallel()

	now := time.Unix(1_000, 0)
	want := session.Session{ID: "s1", UserID: "u1", Login: "octocat", Expires: now.Add(time.Hour)}

	sealed, err := session.Seal(loadKeys(t, oldKey), want)
	if err != nil {
		t.Fatal(err)
	}

	rotated := loadKeys(t, newKey, oldKey)

	got, err := session.Open(rotated, sealed, now)
	if err != nil {
		t.Fatalf("open after rotation: %v", err)
	}

	if got.Login != want.Login {
		t.Errorf("login = %q, want %q", got.Login, want.Login)
	}

	resealed, err := session.Seal(rotated, want)
	if err != nil {
		t.Fatal(err)
	}

	if !strings.HasPrefix(resealed, "k2.") {
		t.Errorf("sealed under %q, want the first key k2", resealed)
	}

	body, err := base64.RawURLEncoding.DecodeString(strings.TrimPrefix(resealed, "k2."))
	if err != nil || bytes.Contains(body, []byte(want.Login)) {
		t.Errorf("sealed body is not opaque ciphertext: %v", err)
	}

	got, err = session.Open(loadKeys(t, newKey), resealed, now)
	if err != nil || got.Login != want.Login {
		t.Errorf("open under the first key alone = %+v, %v", got, err)
	}

	_, err = session.Open(loadKeys(t, oldKey), resealed, now)
	if err == nil {
		t.Error("open under a key that did not seal succeeded")
	}

	_, err = session.Open(loadKeys(t, newKey), sealed, now)
	if err == nil {
		t.Error("open with the old key removed succeeded")
	}
}

func TestSealTokensAcrossKeyRotation(t *testing.T) {
	t.Parallel()

	rotated := loadKeys(t, newKey, oldKey)

	keyID, access, refresh := rotated.SealTokens("s1", "test-token", "test-token")
	if keyID != "k2" || bytes.Equal(access, refresh) || bytes.Contains(access, []byte("test-token")) {
		t.Error("token sealing did not use the active key and separate nonces")
	}

	token, err := rotated.OpenToken("s1", keyID, access)
	if err != nil || token != "test-token" {
		t.Errorf("open token = %q, %v, want test-token", token, err)
	}

	_, err = rotated.OpenToken("other-session", keyID, access)
	if !errors.Is(err, session.ErrInvalid) {
		t.Errorf("open token for another session = %v, want ErrInvalid", err)
	}
}

func TestOpenRejectsTamperedAndExpired(t *testing.T) {
	t.Parallel()

	now := time.Unix(1_000, 0)
	keys := loadKeys(t, oldKey)

	sealed, err := session.Seal(keys, session.Session{ID: "s1", UserID: "u1", Login: "octocat", Expires: now})
	if err != nil {
		t.Fatal(err)
	}

	_, err = session.Open(keys, sealed, now.Add(time.Second))
	if err == nil {
		t.Error("expired session opened")
	}

	_, err = session.Open(keys, sealed[:len(sealed)-2]+"AA", now.Add(-time.Second))
	if err == nil {
		t.Error("tampered session opened")
	}
}

func TestCookieAttributes(t *testing.T) {
	t.Parallel()

	cookie := session.Cookie("value", time.Unix(2_000, 0))
	if !strings.HasPrefix(cookie.Name, "__Host-") || !cookie.Secure || !cookie.HttpOnly ||
		cookie.SameSite != http.SameSiteLaxMode || cookie.Domain != "" || cookie.Path != "/" {
		t.Errorf("cookie = %+v", cookie)
	}

	header := cookie.String()
	if strings.Contains(header, "Domain") || !strings.Contains(header, "; Secure") ||
		!strings.Contains(header, "; HttpOnly") {
		t.Errorf("Set-Cookie header = %q", header)
	}

	got, err := session.ParseSetCookie(header)
	if err != nil || got != "value" {
		t.Errorf("ParseSetCookie = %q, %v", got, err)
	}
}

func TestParseSetCookieRejectsDomain(t *testing.T) {
	t.Parallel()

	header := "__Host-session=value; Path=/; Domain=example.com; Secure; HttpOnly; SameSite=Lax"

	_, err := session.ParseSetCookie(header)
	if err == nil {
		t.Error("cookie with a Domain attribute accepted")
	}
}

func TestSignInFlowCookie(t *testing.T) {
	t.Parallel()

	now := time.Unix(1_000, 0).UTC()
	keys := loadKeys(t, oldKey)

	flow, cookie, err := session.NewFlow(keys, "/runs?page=2", now)
	if err != nil {
		t.Fatal(err)

		return
	}

	if len(flow.Verifier) < 43 || flow.State == "" || flow.ReturnPath != "/runs?page=2" {
		t.Fatal("invalid state or PKCE verifier")
	}

	expires := now.Add(10 * time.Minute)
	if cookie.Name != session.FlowCookieName || !strings.HasPrefix(cookie.Name, "__Host-") ||
		!cookie.Expires.Equal(expires) {
		t.Errorf("cookie = %+v", cookie)
	}

	opened, err := session.OpenFlow(loadKeys(t, newKey, oldKey), cookie.Value, flow.State, now)
	if err != nil || opened != flow {
		t.Errorf("open flow = %+v, %v", opened, err)
	}

	_, err = session.OpenFlow(keys, cookie.Value, "wrong-state", now)
	if !errors.Is(err, session.ErrInvalid) {
		t.Errorf("wrong state error = %v", err)
	}

	_, err = session.OpenFlow(keys, cookie.Value, flow.State, expires)
	if !errors.Is(err, session.ErrInvalid) {
		t.Errorf("expired flow error = %v", err)
	}

	_, err = session.Open(keys, cookie.Value, now)
	if !errors.Is(err, session.ErrInvalid) {
		t.Errorf("opening a flow as a session returned %v", err)
	}
}
