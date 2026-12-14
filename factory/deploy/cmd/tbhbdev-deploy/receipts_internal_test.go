// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"crypto/ed25519"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"
)

type receiptHarness struct {
	mu          sync.Mutex
	key         ed25519.PrivateKey
	agent       agent
	lock        signedLock
	checkStatus int
	now         time.Time
}

func newReceiptHarness(t *testing.T, env string) *receiptHarness {
	t.Helper()
	h := &receiptHarness{key: ed25519.NewKeyFromSeed(make([]byte, ed25519.SeedSize)), checkStatus: 200, now: time.Date(2026, 12, 13, 10, 0, 0, 0, time.UTC)}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		h.mu.Lock()
		lock, status := h.lock, h.checkStatus
		h.mu.Unlock()
		if r.URL.Path == "/lock" {
			_ = json.NewEncoder(w).Encode(lock)
		} else {
			w.WriteHeader(status)
		}
	}))
	t.Cleanup(srv.Close)
	h.agent = agent{
		config:      config{Environment: env, Key: h.key.Public().(ed25519.PublicKey), LockURL: srv.URL + "/lock", Compose: map[string]string{"api": "api.yaml"}, Checks: map[string]string{"api": srv.URL + "/health"}},
		rejectedDir: t.TempDir(), now: func() time.Time { h.now = h.now.Add(time.Second); return h.now },
		docker: func(string, ...string) ([]byte, error) { return []byte("test/api@sha256:" + strings.Repeat("0", 64)), nil },
	}
	return h
}

func (h *receiptHarness) apply(p lockPayload, status ...int) error {
	raw, _ := json.Marshal(p)
	h.mu.Lock()
	if len(status) > 0 {
		h.checkStatus = status[0]
	}
	h.lock = signedLock{Payload: raw, Signature: ed25519.Sign(h.key, raw)}
	h.mu.Unlock()
	return h.agent.reconcile()
}

func (h *receiptHarness) receipts(t *testing.T) []rolloutReceipt {
	t.Helper()
	rec := httptest.NewRecorder()
	h.agent.handler().ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/v1/receipts", nil))
	got := []rolloutReceipt{}
	if err := json.Unmarshal(rec.Body.Bytes(), &got); err != nil || rec.Code != 200 || got == nil {
		t.Fatalf("GET /v1/receipts = %d %s (%v)", rec.Code, rec.Body, err)
	}
	return got
}

func TestReceipts(t *testing.T) {
	digest, img1, img2, img3 := "sha256:"+strings.Repeat("a", 64), "test/api@sha256:"+strings.Repeat("a", 64), "test/api@sha256:"+strings.Repeat("b", 64), "test/web@sha256:"+strings.Repeat("c", 64)
	h := newReceiptHarness(t, "prd")
	meta := map[string]rolloutMeta{"api": {Commits: []string{"c3", "c1", "c2", "c1"}}}
	_ = h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1}, Rollouts: meta})
	r := h.receipts(t)[0]
	if r.V != 1 || r.ID == "" || r.Service != "api" || r.Digest != digest || r.Attempt != 1 || !slices.Equal(r.IncludedCommits, []string{"c1", "c2", "c3"}) ||
		!strings.HasSuffix(r.StartedAt, "Z") || r.RolloutTime != r.FinishedAt || r.Outcome != "succeeded" || r.Purpose != "rollout" || r.VerifiedRestoreTime != "" {
		t.Fatalf("unexpected receipt: %+v", r)
	}
	if info, err := os.Stat(filepath.Join(h.agent.rejectedDir, "receipts.jsonl")); err != nil || info.Mode().Perm() != 0o600 {
		t.Fatalf("receipts.jsonl stat = %v, %v", info, err)
	}
	h.agent.last = ""
	if err := errors.Join(h.agent.reconcile(), recordReceipt(h.agent.rejectedDir, deployment{Name: "api", Image: img1, Environment: "prd", Meta: meta["api"]}, "succeeded", r.FinishedAt)); err != nil || len(h.receipts(t)) != 1 {
		t.Fatalf("rerun error: %v", err)
	}
	rem := map[string]rolloutMeta{"api": {Purpose: "remedial", Intervention: "rollback", Incident: "inc-42", Commits: []string{"c9"}}}
	_ = h.apply(lockPayload{Environment: "prd", Attempt: 1, Images: map[string]string{"api": img1}, Rollouts: rem}, 503)
	_ = h.apply(lockPayload{Environment: "prd", Attempt: 2, Images: map[string]string{"api": img1}, Rollouts: rem}, 200)
	if got := h.receipts(t); len(got) != 3 || got[1].Outcome != "failed" || got[1].VerifiedRestoreTime != "" || got[2].ID == got[1].ID || got[2].Purpose != "remedial" || got[2].Incident != "inc-42" || got[2].VerifiedRestoreTime != got[2].RolloutTime || got[2].RolloutTime == "" {
		t.Fatalf("remedial receipts = %+v", got)
	}
	for _, bad := range []lockPayload{{Environment: "prd", Attempt: -1, Images: map[string]string{"api": img1}}, {Environment: "prd", Images: map[string]string{"api": img1}, Rollouts: map[string]rolloutMeta{"api": {Purpose: "other"}}}, {Environment: "prd", Images: map[string]string{"api": img1}, Rollouts: map[string]rolloutMeta{"api": {Purpose: "remedial", Incident: "inc-1"}}}, {Environment: "prd", Images: map[string]string{"api": img1}, Rollouts: map[string]rolloutMeta{"api": {Incident: "inc-1"}}}} {
		if h.apply(bad) == nil {
			t.Fatal(bad)
		}
	}
	p := newReceiptHarness(t, "prd")
	_ = p.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1}, Rollouts: map[string]rolloutMeta{"api": {Commits: []string{"c2", "c1", "c3"}}}})
	if p.receipts(t)[0].ID != r.ID {
		t.Fatalf("determinism mismatch")
	}
	for _, env := range []string{"dqt", "hzl", "prd"} {
		eh := newReceiptHarness(t, env)
		if err := eh.apply(lockPayload{Environment: env, Rehearsal: env == "prd", Images: map[string]string{"api": img1}}); err != nil || len(eh.receipts(t)) != 0 {
			t.Fatalf("%s rehearsal: err=%v receipts=%+v", env, err, eh.receipts(t))
		}
	}
	path := filepath.Join(t.TempDir(), "receipts.jsonl")
	valid := `{"v":1,"id":"abc","service":"api","digest":"sha256:aa","attempt":1,"included_commits":["c1"],"started_at":"2026-12-13T10:00:00Z","finished_at":"2026-12-13T10:00:01Z","outcome":"succeeded","purpose":"rollout","extra":"ignored"}` + "\n"
	for _, tc := range []struct {
		raw string
		ok  bool
	}{{valid, true}, {valid + `{"v":1,"id":"partial`, true}, {valid + "{bad\n" + valid, false}, {valid + `{"v":2,"id":"def"}` + "\n", false}} {
		_ = os.WriteFile(path, []byte(tc.raw), 0o600)
		if got, err := readReceipts(path); (err == nil) != tc.ok || (tc.ok && (len(got) != 1 || got[0].ID != "abc")) {
			t.Fatalf("readReceipts(%q) = %+v, %v", tc.raw, got, err)
		}
	}
	h.agent.Compose["web"], h.agent.Checks["web"] = "web.yaml", h.agent.Checks["api"]
	_ = h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1, "web": img3}})
	h.agent.last = ""
	_ = errors.Join(h.agent.reconcile(), h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img2}}), h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1}}))
	h.agent.last = ""
	_ = h.agent.reconcile()
	if got := h.receipts(t); len(got) != 7 || got[6].ID == got[3].ID {
		t.Fatalf("break-glass reapply receipts = %+v", got)
	}
	f2 := newReceiptHarness(t, "prd")
	receiptsPath := filepath.Join(f2.agent.rejectedDir, "receipts.jsonl")
	_ = os.Mkdir(receiptsPath, 0o700)
	if f2.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1}}) == nil || os.Remove(receiptsPath) != nil {
		t.Fatal("expected flushReceipts error")
	}
	f2.agent.last = ""
	if err := f2.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img2}}); err != nil || len(f2.receipts(t)) != 2 {
		t.Fatalf("f2 restart reconcile: err=%v receipts=%+v", err, f2.receipts(t))
	}
	raw, _ := os.ReadFile(receiptsPath)
	_ = os.WriteFile(receiptsPath, append(raw, `{"v":1,"id":"partial`...), 0o600)
	if err := f2.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1}}); err != nil || len(f2.receipts(t)) != 3 {
		t.Fatalf("recover truncated append: err=%v receipts=%+v", err, f2.receipts(t))
	}
}
