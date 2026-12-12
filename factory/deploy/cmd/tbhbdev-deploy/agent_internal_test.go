// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"crypto/ed25519"
	"encoding/json"
	"errors"
	"maps"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"
)

func TestApplyDatabase(t *testing.T) {
	image := "test/image@sha256:" + strings.Repeat("a", 64)
	check := "compose -f db.yaml run --rm check"
	failed := errors.New("container exited with status 1")
	for _, tc := range []struct {
		name    string
		wantErr error
	}{
		{"success", nil},
		{"check fails", failed},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var calls []string
			a := agent{
				config: config{Compose: map[string]string{"db": "db.yaml"}},
				docker: func(ref string, args ...string) ([]byte, error) {
					if ref != image {
						t.Errorf("Docker image = %q, want %q", ref, image)
					}
					calls = append(calls, strings.Join(args, " "))
					return nil, tc.wantErr
				},
			}
			if err := a.apply("db", image); !errors.Is(err, tc.wantErr) || !slices.Equal(calls, []string{check}) {
				t.Fatalf("apply() = %v, calls = %q, want %v and %q", err, calls, tc.wantErr, check)
			}
		})
	}
}

func TestRollout(t *testing.T) {
	key := ed25519.NewKeyFromSeed(make([]byte, ed25519.SeedSize))
	image := "test/image@sha256:" + strings.Repeat("a", 64)
	old := "test/image@sha256:" + strings.Repeat("b", 64)
	payload := []byte(`{"environment":"test","images":{"web":"` + image + `","api":"` + image + `","db":"` + image + `","events":"` + image + `","frontend":"` + image + `"}}`)
	order := []string{"check:" + image, "api:" + image, "events:" + image, "frontend:" + image, "web:" + image}
	restore := "api:" + old
	rollback := []string{"check:" + image, "api:" + image, restore}
	unavailable := errors.New("Docker unavailable")
	for _, tc := range []struct {
		name, outage string
		want         []string
	}{
		{"order", "", order},
		{"rollback", "", rollback},
		{"rollback retry", "restore", rollback},
		{"signature", "", nil},
		{"ps", "ps", order},
		{"inspect", "inspect", order},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var calls []string
			check := func(a *agent, want []string, wantErr bool) {
				t.Helper()
				if err := a.reconcile(); (err != nil) != wantErr || !slices.Equal(calls, want) {
					t.Fatalf("reconcile() = %v, applies = %v, want %v", err, calls, want)
				}
			}
			outage, rejected := tc.outage, strings.HasPrefix(tc.name, "rollback")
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
				} else if rejected {
					w.WriteHeader(http.StatusServiceUnavailable)
				}
			}))
			defer server.Close()
			a := agent{config: config{Environment: "test", Key: key.Public().(ed25519.PublicKey), LockURL: server.URL + "/lock",
				Compose: map[string]string{"api": "api.yaml", "db": "db.yaml", "events": "events.yaml", "frontend": "frontend.yaml", "web": "web.yaml"},
				Checks:  map[string]string{"api": server.URL + "/version", "events": server.URL + "/version", "frontend": server.URL + "/version", "web": server.URL + "/version"}},
				rejectedDir: t.TempDir(),
				docker: func(image string, args ...string) ([]byte, error) {
					name := args[len(args)-1]
					switch {
					case args[0] == "inspect":
						if outage == "inspect" && name == "api" {
							return nil, unavailable
						}
						return []byte(old), nil
					case args[3] == "ps":
						if outage == "ps" && name == "api" {
							return nil, unavailable
						}
						return []byte(name), nil
					case args[3] == "up", args[3] == "run":
						calls = append(calls, name+":"+image)
						if outage == "restore" && name+":"+image == restore {
							return nil, unavailable
						}
					}
					return nil, nil
				},
			}
			if outage == "ps" || outage == "inspect" {
				if err := a.reconcile(); !errors.Is(err, unavailable) || len(calls) != 0 {
					t.Fatalf("reconcile() during discovery outage = %v, applies = %v", err, calls)
				}
				outage = ""
			}
			check(&a, tc.want, rejected || tc.name == "signature")
			if tc.name != "signature" && outage != "restore" {
				check(&a, tc.want, false)
			}
			if !rejected {
				return
			}
			want := slices.Clone(tc.want)
			restarted := agent{config: a.config, docker: a.docker, rejectedDir: a.rejectedDir}
			if outage == "restore" {
				want = append(want, restore)
				if err := a.reconcile(); !errors.Is(err, unavailable) || !slices.Equal(calls, want) {
					t.Fatalf("rollback retry during outage = %v, applies = %v, want %v", err, calls, want)
				}
				outage = ""
				restarted.LockURL = server.URL + "/next"
				want = append(want, restore)
				check(&restarted, want, false)
				restarted.LockURL = a.LockURL
			}
			check(&restarted, want, false)
			response := httptest.NewRecorder()
			restarted.serveApplied(response, nil)
			var status map[string]result
			wantStatus := map[string]result{
				"db":  {Image: image, Check: "passed"},
				"api": {Image: old, Check: "GET " + server.URL + "/version: 503 Service Unavailable"},
			}
			if err := json.Unmarshal(response.Body.Bytes(), &status); err != nil || response.Code != http.StatusOK || !maps.Equal(status, wantStatus) {
				t.Fatalf("status after restart = %d %s, want %v", response.Code, response.Body, wantStatus)
			}
			restarted.LockURL = server.URL + "/next"
			want = append(want, "check:"+old)
			check(&restarted, want, false)
		})
	}
}

func TestDBMigration(t *testing.T) {
	key := ed25519.NewKeyFromSeed(make([]byte, ed25519.SeedSize))
	image := "test/image@sha256:" + strings.Repeat("a", 64)
	old := "test/image@sha256:" + strings.Repeat("b", 64)
	payload := []byte(`{"environment":"test","images":{"db":"` + image + `"}}`)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_ = json.NewEncoder(w).Encode(signedLock{Payload: payload, Signature: ed25519.Sign(key, payload)})
	}))
	defer server.Close()
	migrationFailed := errors.New("exit status 1")
	for _, tc := range []struct {
		name, previous string
		migrationErr   error
		want           result
	}{
		{name: "passed", want: result{Image: image, Check: "passed"}},
		{name: "failed first migration", migrationErr: migrationFailed, want: result{Check: migrationFailed.Error()}},
		{name: "failed update", previous: old, migrationErr: migrationFailed, want: result{Check: migrationFailed.Error()}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var calls []string
			a := agent{config: config{Environment: "test", Key: key.Public().(ed25519.PublicKey), LockURL: server.URL,
				Compose: map[string]string{"db": "db.yaml"}},
				rejectedDir: t.TempDir(),
				docker: func(_ string, args ...string) ([]byte, error) {
					if args[0] == "inspect" {
						return []byte(tc.previous), nil
					}
					command := strings.Join(args[3:], " ")
					if command == "ps --all --quiet db" {
						if tc.previous != "" {
							return []byte("db-container"), nil
						}
						return nil, nil
					}
					calls = append(calls, command)
					switch command {
					case "up --wait --no-deps db":
						return nil, errors.New("container db-db-1 exited (0)")
					case "run --rm check":
						return nil, tc.migrationErr
					default:
						return nil, nil
					}
				},
			}
			wantCalls := []string{"run --rm check"}
			if tc.migrationErr != nil {
				wantCalls = append(wantCalls, "rm --stop --force db")
			}
			if err := a.reconcile(); !errors.Is(err, tc.migrationErr) || !slices.Equal(calls, wantCalls) {
				t.Fatalf("reconcile() = %v, commands = %v, want %v and %v", err, calls, tc.migrationErr, wantCalls)
			}
			if err := a.reconcile(); err != nil || !slices.Equal(calls, wantCalls) {
				t.Fatalf("reconcile() for same lock = %v, commands = %v, want no new commands", err, calls)
			}
			response := httptest.NewRecorder()
			a.handler().ServeHTTP(response, httptest.NewRequest(http.MethodGet, "/v1/applied", nil))
			var status map[string]result
			if err := json.Unmarshal(response.Body.Bytes(), &status); err != nil || response.Code != http.StatusOK || status["db"] != tc.want {
				t.Fatalf("GET /v1/applied = %d %s, want db result %v", response.Code, response.Body, tc.want)
			}
		})
	}
}

func TestIncompleteConfig(t *testing.T) {
	key := ed25519.NewKeyFromSeed(make([]byte, ed25519.SeedSize))
	image := "test/image@sha256:" + strings.Repeat("a", 64)
	payload := []byte(`{"environment":"dqt","images":{"web":"` + image + `","api":"` + image + `","frontend":"` + image + `"}}`)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_ = json.NewEncoder(w).Encode(signedLock{Payload: payload, Signature: ed25519.Sign(key, payload)})
	}))
	defer server.Close()
	check := server.URL + "/version"
	for _, tc := range []struct {
		name    string
		compose map[string]string
		checks  map[string]string
		want    string
	}{
		{"frontend compose", map[string]string{"api": "a.yaml", "web": "w.yaml"}, map[string]string{"api": check, "frontend": check, "web": check}, `component "frontend" has no compose file`},
		{"web check", map[string]string{"api": "a.yaml", "frontend": "f.yaml", "web": "w.yaml"}, map[string]string{"api": check, "frontend": check}, `component "web" has no check URL`},
		{"api only", map[string]string{"api": "a.yaml"}, map[string]string{"api": check}, `component "frontend" has no compose file`},
	} {
		t.Run(tc.name, func(t *testing.T) {
			applied := 0
			a := agent{config: config{Environment: "dqt", Key: key.Public().(ed25519.PublicKey), LockURL: server.URL, Compose: tc.compose, Checks: tc.checks},
				rejectedDir: t.TempDir(),
				docker:      func(string, ...string) ([]byte, error) { applied++; return nil, nil },
			}
			if err := a.reconcile(); err == nil || !strings.Contains(err.Error(), tc.want) || applied != 0 {
				t.Fatalf("reconcile() = %v, docker calls = %d, want %q and no docker calls", err, applied, tc.want)
			}
		})
	}
}

func TestWebStartIncludesDependencies(t *testing.T) {
	old := "test/image@sha256:" + strings.Repeat("a", 64)
	image := "test/image@sha256:" + strings.Repeat("b", 64)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	defer server.Close()
	var started []string
	a := agent{
		config:      config{Compose: map[string]string{"web": "web.yaml"}, Checks: map[string]string{"web": server.URL}},
		rejectedDir: t.TempDir(),
		docker: func(ref string, args ...string) ([]byte, error) {
			want := []string{"compose", "-f", "web.yaml", "up", "--wait", "web"}
			if !slices.Equal(args, want) {
				t.Errorf("Docker arguments = %q, want %q", args, want)
			}
			started = append(started, ref)
			return nil, nil
		},
	}
	if err := a.apply("web", image); err == nil {
		t.Fatal("apply() passed a failing version check")
	}
	state := rollout{
		Results:  map[string]result{},
		Rejected: map[string]bool{},
		Pending:  &deployment{Name: "web", Image: image, Previous: old, Rejection: "candidate"},
	}
	if err := a.rollback(state); err != nil {
		t.Fatalf("rollback() = %v", err)
	}
	if want := []string{image, old}; !slices.Equal(started, want) {
		t.Errorf("started = %q, want %q", started, want)
	}
}

func TestAppliedRoute(t *testing.T) {
	a := agent{rejectedDir: t.TempDir()}
	for path, want := range map[string]int{"/v1/applied": http.StatusOK, "/status": http.StatusNotFound} {
		response := httptest.NewRecorder()
		a.handler().ServeHTTP(response, httptest.NewRequest(http.MethodGet, path, nil))
		if response.Code != want {
			t.Errorf("GET %s = %d, want %d", path, response.Code, want)
		}
	}
}

func TestHzlLock(t *testing.T) {
	key := ed25519.NewKeyFromSeed(make([]byte, ed25519.SeedSize))
	image := "test/image@sha256:" + strings.Repeat("a", 64)
	locks := map[string]signedLock{}
	for _, environment := range []string{"hzl", "dqt", "prd"} {
		payload := []byte(`{"environment":"` + environment + `","images":{"observability":"` + image + `","github-metrics":"` + image + `"}}`)
		locks["/lock/"+environment] = signedLock{Payload: payload, Signature: ed25519.Sign(key, payload)}
	}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if signed, ok := locks[r.URL.Path]; ok {
			_ = json.NewEncoder(w).Encode(signed)
		}
	}))
	defer server.Close()
	var calls []string
	a := agent{config: config{Environment: "hzl", Key: key.Public().(ed25519.PublicKey), LockURL: server.URL + "/lock/hzl",
		Compose: map[string]string{"observability": "observability.yaml", "github-metrics": "github-metrics.yaml"},
		Checks:  map[string]string{"observability": server.URL + "/version", "github-metrics": server.URL + "/version"}},
		rejectedDir: t.TempDir(),
		docker: func(image string, args ...string) ([]byte, error) {
			if args[0] != "inspect" && args[3] == "up" {
				calls = append(calls, args[len(args)-1]+":"+image)
			}
			return nil, nil
		},
	}
	for _, environment := range []string{"dqt", "prd"} {
		a.LockURL = server.URL + "/lock/" + environment
		if err := a.reconcile(); err == nil || len(calls) != 0 {
			t.Fatalf("reconcile() with a %s lock = %v, applies = %v, want an environment mismatch and no applies", environment, err, calls)
		}
	}
	a.LockURL = server.URL + "/lock/hzl"
	want := []string{"github-metrics:" + image, "observability:" + image}
	if err := a.reconcile(); err != nil || !slices.Equal(calls, want) {
		t.Fatalf("reconcile() with an hzl lock = %v, applies = %v, want %v", err, calls, want)
	}
	response := httptest.NewRecorder()
	a.serveApplied(response, nil)
	var status map[string]result
	if err := json.Unmarshal(response.Body.Bytes(), &status); err != nil || len(status) != 2 || status["observability"].Image != image || status["github-metrics"].Check != "passed" {
		t.Fatalf("applied status = %s, want every lock digest passed", response.Body)
	}
}
