// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"crypto/ed25519"
	"encoding/json"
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
				} else if tc.name == "rollback" {
					w.WriteHeader(http.StatusServiceUnavailable)
				}
			}))
			defer server.Close()
			a := agent{config: config{Environment: "test", Key: key.Public().(ed25519.PublicKey), LockURL: server.URL + "/lock",
				Compose: map[string]string{"api": "api.yaml", "db": "db.yaml", "events": "events.yaml", "frontend": "frontend.yaml", "web": "web.yaml"},
				Checks:  map[string]string{"api": server.URL + "/version", "events": server.URL + "/version", "frontend": server.URL + "/version", "web": server.URL + "/version"}},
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
		})
	}
}
