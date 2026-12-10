// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"crypto/ed25519"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"
)

func TestRollout(t *testing.T) {
	key := ed25519.NewKeyFromSeed(make([]byte, ed25519.SeedSize))
	image := "test/image@sha256:" + strings.Repeat("a", 64)
	old := "test/image@sha256:" + strings.Repeat("b", 64)
	payload := []byte(`{"environment":"test","images":{"web":"` + image + `","api":"` + image + `","db":"` + image + `","events":"` + image + `","frontend":"` + image + `"}}`)
	for _, tc := range []struct {
		name string
		want []string
	}{
		{"order", []string{"db:" + image, "check:" + image, "api:" + image, "events:" + image, "frontend:" + image, "web:" + image}},
		{"rollback", []string{"db:" + image, "check:" + image, "api:" + image, "api:" + old}},
		{"signature", nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var calls []string
			signature := ed25519.Sign(key, payload)
			if tc.name == "signature" {
				signature[0] ^= 1
			}
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.URL.Path == "/lock" {
					_ = json.NewEncoder(w).Encode(signedLock{Payload: payload, Signature: signature})
				} else if r.URL.Path == "/next" {
					next := []byte(`{"environment":"test","images":{"db":"` + old + `"}}`)
					_ = json.NewEncoder(w).Encode(signedLock{Payload: next, Signature: ed25519.Sign(key, next)})
				} else if tc.name == "rollback" {
					w.WriteHeader(http.StatusServiceUnavailable)
				}
			}))
			defer server.Close()
			a := agent{config: config{Environment: "test", Key: key.Public().(ed25519.PublicKey), LockURL: server.URL + "/lock",
				Compose: map[string]string{"api": "api.yaml", "db": "db.yaml", "events": "events.yaml", "frontend": "frontend.yaml", "web": "web.yaml"},
				Checks:  map[string]string{"api": server.URL + "/version", "events": server.URL + "/version", "frontend": server.URL + "/version", "web": server.URL + "/version"}},
				rejectedDir: t.TempDir(),
				docker: func(image string, args ...string) ([]byte, error) {
					switch {
					case args[0] == "inspect":
						return []byte(old), nil
					case args[3] == "ps":
						return []byte("container-id"), nil
					case args[3] == "up", args[3] == "run":
						calls = append(calls, args[len(args)-1]+":"+image)
					}
					return nil, nil
				},
			}
			err := a.reconcile()
			if (err != nil) != (tc.name != "order") || !slices.Equal(calls, tc.want) {
				t.Fatalf("reconcile() = %v, applies = %v, want %v", err, calls, tc.want)
			}
			if tc.name == "rollback" {
				if err := a.reconcile(); err != nil || !slices.Equal(calls, tc.want) {
					t.Fatalf("repeat reconcile() after rollback = %v, applies = %v, want %v", err, calls, tc.want)
				}
				restarted := agent{config: a.config, docker: a.docker, rejectedDir: a.rejectedDir}
				if err := restarted.reconcile(); err != nil || !slices.Equal(calls, tc.want) {
					t.Fatalf("reconcile() after restart = %v, applies = %v, want %v", err, calls, tc.want)
				}
				restarted.LockURL = server.URL + "/next"
				want := append(slices.Clone(tc.want), "db:"+old, "check:"+old)
				if err := restarted.reconcile(); err != nil || !slices.Equal(calls, want) {
					t.Fatalf("reconcile() with a new lock = %v, applies = %v, want %v", err, calls, want)
				}
			}
		})
	}
}

func TestRetryLockAfterDiscoveryFailure(t *testing.T) {
	key := ed25519.NewKeyFromSeed(make([]byte, ed25519.SeedSize))
	image := "test/image@sha256:" + strings.Repeat("a", 64)
	payload := []byte(`{"environment":"test","images":{"db":"` + image + `","api":"` + image + `"}}`)
	lock := signedLock{Payload: payload, Signature: ed25519.Sign(key, payload)}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/lock" {
			_ = json.NewEncoder(w).Encode(lock)
		}
	}))
	defer server.Close()

	unavailable := errors.New("Docker unavailable")
	for _, command := range []string{"ps", "inspect"} {
		t.Run(command, func(t *testing.T) {
			var applied []string
			recovered := false
			a := agent{config: config{
				Environment: "test", Key: key.Public().(ed25519.PublicKey), LockURL: server.URL + "/lock",
				Compose: map[string]string{"db": "db.yaml", "api": "api.yaml"},
				Checks:  map[string]string{"api": server.URL + "/version"},
			}, rejectedDir: t.TempDir(), docker: func(_ string, args ...string) ([]byte, error) {
				if args[0] == "inspect" {
					if !recovered && command == "inspect" && args[3] == "api" {
						return nil, unavailable
					}
					return []byte(image), nil
				}
				switch args[3] {
				case "ps":
					if !recovered && command == "ps" && args[6] == "api" {
						return nil, unavailable
					}
					return []byte(args[6]), nil
				case "up":
					applied = append(applied, args[6])
				}
				return nil, nil
			}}
			if err := a.reconcile(); !errors.Is(err, unavailable) || len(applied) != 0 {
				t.Fatalf("first reconcile() = %v, applied = %v, want Docker error before rollout", err, applied)
			}
			recovered = true
			want := []string{"db", "api"}
			if err := a.reconcile(); err != nil || !slices.Equal(applied, want) {
				t.Fatalf("recovered reconcile() = %v, applied = %v, want %v", err, applied, want)
			}
			if err := a.reconcile(); err != nil || !slices.Equal(applied, want) {
				t.Fatalf("repeat reconcile() = %v, applied = %v, want %v", err, applied, want)
			}
		})
	}
}
