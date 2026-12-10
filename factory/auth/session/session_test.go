// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package session_test

import (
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
	want := session.Session{Login: "octocat", Expires: now.Add(time.Hour)}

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

	_, err = session.Open(loadKeys(t, newKey), sealed, now)
	if err == nil {
		t.Error("open with the old key removed succeeded")
	}
}

func TestOpenRejectsTamperedAndExpired(t *testing.T) {
	t.Parallel()

	now := time.Unix(1_000, 0)
	keys := loadKeys(t, oldKey)

	sealed, err := session.Seal(keys, session.Session{Login: "octocat", Expires: now})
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

	got, err := session.ParseSetCookie(cookie.String())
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
