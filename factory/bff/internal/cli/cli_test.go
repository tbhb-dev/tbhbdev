// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestConfigureSignInSettings(t *testing.T) {
	dir := t.TempDir()
	keys := filepath.Join(dir, "keys")
	token := filepath.Join(dir, "token")
	if err := os.WriteFile(keys, []byte("k1:"+strings.Repeat("ab", 32)+"\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(token, []byte("service-token\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	all := map[string]string{
		"API_URL": "http://api:8080", "WEB_ORIGIN": "https://factory.example", "GITHUB_CLIENT_ID": "client-id",
		"SESSION_KEYS_FILE": keys, "API_TOKEN_FILE": token,
	}
	with := func(drop ...string) func(string) string {
		return func(name string) string {
			for _, d := range drop {
				if d == name {
					return ""
				}
			}
			return all[name]
		}
	}

	for _, tc := range []struct {
		name        string
		env         func(string) string
		wantOrigin  string
		wantMissing []string
	}{
		{"none set", with("WEB_ORIGIN", "GITHUB_CLIENT_ID", "SESSION_KEYS_FILE", "API_TOKEN_FILE"), "", nil},
		{"all set", with(), "https://factory.example", nil},
		{"one missing", with("GITHUB_CLIENT_ID"), "", []string{"GITHUB_CLIENT_ID"}},
		{"three missing", with("WEB_ORIGIN", "SESSION_KEYS_FILE", "API_TOKEN_FILE"), "", []string{"WEB_ORIGIN", "SESSION_KEYS_FILE", "API_TOKEN_FILE"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			cfg, err := configure(tc.env)
			if len(tc.wantMissing) > 0 {
				if err == nil {
					t.Fatal("err = nil, want a refusal")
				}
				for _, name := range tc.wantMissing {
					if !strings.Contains(err.Error(), name) {
						t.Errorf("err = %q, want it to name %s", err, name)
					}
				}
				return
			}
			if err != nil {
				t.Fatal(err)
			}
			if cfg.Origin != tc.wantOrigin || cfg.Upstream != "http://api:8080" {
				t.Errorf("config = %+v, want origin %q", cfg, tc.wantOrigin)
			}
		})
	}
}

func TestRunIOSRejectsBadAPIURL(t *testing.T) {
	var stderr bytes.Buffer
	code := RunIOS(t.Context(), func(string) string { return "" }, &stderr)
	if code != 1 {
		t.Fatalf("exit code = %d, want 1", code)
	}
	if !strings.Contains(stderr.String(), "API_URL") {
		t.Errorf("stderr = %q, want API_URL error", stderr.String())
	}
}

func TestRunMacOSRejectsBadAPIURL(t *testing.T) {
	for _, raw := range []string{"", "/v1/version", "ftp://api:8080", "http://"} {
		t.Run(raw, func(t *testing.T) {
			var stderr bytes.Buffer
			code := RunMacOS(t.Context(), func(name string) string {
				if name == "API_URL" {
					return raw
				}
				return ""
			}, &stderr)
			if code != 1 {
				t.Fatalf("exit code = %d, want 1", code)
			}
			if !strings.Contains(stderr.String(), "API_URL") {
				t.Errorf("stderr = %q, want API_URL error", stderr.String())
			}
		})
	}
}
