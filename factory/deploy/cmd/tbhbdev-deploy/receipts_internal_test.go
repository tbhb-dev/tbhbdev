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
	"testing"
	"time"
)

type receiptHarness struct {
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
		if r.URL.Path == "/lock" {
			_ = json.NewEncoder(w).Encode(h.lock)
		} else {
			w.WriteHeader(h.checkStatus)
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

func (h *receiptHarness) apply(p lockPayload) error {
	raw, _ := json.Marshal(p)
	h.lock = signedLock{Payload: raw, Signature: ed25519.Sign(h.key, raw)}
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

func TestProductionRemedialAndDeterminism(t *testing.T) {
	digest, img1, img2 := "sha256:"+strings.Repeat("a", 64), "test/api@sha256:"+strings.Repeat("a", 64), "test/api@sha256:"+strings.Repeat("b", 64)
	h := newReceiptHarness(t, "prd")
	meta := map[string]rolloutMeta{"api": {Commits: []string{"c3", "c1", "c2", "c1"}}}
	if err := h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1}, Rollouts: meta}); err != nil {
		t.Fatal(err)
	}
	r := h.receipts(t)[0]
	if r.V != 1 || r.ID == "" || r.Service != "api" || r.Digest != digest || r.Attempt != 1 || !slices.Equal(r.IncludedCommits, []string{"c1", "c2", "c3"}) ||
		!strings.HasSuffix(r.StartedAt, "Z") || r.RolloutTime != r.FinishedAt || r.Outcome != "succeeded" || r.Purpose != "rollout" || r.VerifiedRestoreTime != "" {
		t.Fatalf("unexpected receipt: %+v", r)
	}
	if info, err := os.Stat(filepath.Join(h.agent.rejectedDir, "receipts.jsonl")); err != nil || info.Mode().Perm() != 0o600 {
		t.Fatalf("receipts.jsonl stat = %v, %v", info, err)
	}
	h.agent.last = ""
	dup := recordReceipt(h.agent.rejectedDir, deployment{Name: "api", Image: img1, Environment: "prd", Meta: meta["api"]}, "succeeded", r.FinishedAt)
	if err := errors.Join(h.agent.reconcile(), dup); err != nil || len(h.receipts(t)) != 1 {
		t.Fatalf("rerun error: %v", err)
	}
	h.checkStatus = 503
	rem := map[string]rolloutMeta{"api": {Purpose: "remedial", Intervention: "rollback", Incident: "inc-42", Commits: []string{"c9"}}}
	_ = h.apply(lockPayload{Environment: "prd", Attempt: 1, Images: map[string]string{"api": img1}, Rollouts: rem})
	h.checkStatus = 200
	_ = h.apply(lockPayload{Environment: "prd", Attempt: 2, Images: map[string]string{"api": img1}, Rollouts: rem})
	if got := h.receipts(t); len(got) != 3 || got[1].Outcome != "failed" || got[1].VerifiedRestoreTime != "" || got[2].ID == got[1].ID ||
		got[2].Purpose != "remedial" || got[2].Incident != "inc-42" || got[2].VerifiedRestoreTime != got[2].RolloutTime || got[2].RolloutTime == "" {
		t.Fatalf("remedial receipts = %+v", got)
	}
	for _, bad := range []lockPayload{{Environment: "prd", Attempt: -1, Images: map[string]string{"api": img1}}, {Environment: "prd", Images: map[string]string{"api": img1}, Rollouts: map[string]rolloutMeta{"api": {Purpose: "other"}}}, {Environment: "prd", Images: map[string]string{"api": img1}, Rollouts: map[string]rolloutMeta{"api": {Purpose: "remedial", Incident: "inc-1"}}}, {Environment: "prd", Images: map[string]string{"api": img1}, Rollouts: map[string]rolloutMeta{"api": {Incident: "inc-1"}}}} {
		if h.apply(bad) == nil {
			t.Fatal(bad)
		}
	}
	p1, p2 := newReceiptHarness(t, "prd"), newReceiptHarness(t, "prd")
	_ = p1.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img2}, Rollouts: map[string]rolloutMeta{"api": {Commits: []string{"c2", "c1", "c3"}}}})
	_ = p2.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img2}, Rollouts: map[string]rolloutMeta{"api": {Commits: []string{"c3", "c1", "c2", "c1"}}}})
	if p1.receipts(t)[0].ID != p2.receipts(t)[0].ID {
		t.Fatalf("determinism mismatch: %v != %v", p1.receipts(t)[0].ID, p2.receipts(t)[0].ID)
	}
}

func TestRehearsalsSchemaRestartBreakGlassAndPendingReceipt(t *testing.T) {
	img1, img2, img3 := "test/api@sha256:"+strings.Repeat("a", 64), "test/api@sha256:"+strings.Repeat("b", 64), "test/web@sha256:"+strings.Repeat("c", 64)
	for _, env := range []string{"dqt", "hzl", "prd"} {
		h := newReceiptHarness(t, env)
		_ = h.apply(lockPayload{Environment: env, Rehearsal: env == "prd", Images: map[string]string{"api": img1}})
		if len(h.receipts(t)) != 0 {
			t.Fatalf("%s rehearsal emitted receipts", env)
		}
	}
	path := filepath.Join(t.TempDir(), "receipts.jsonl")
	valid := `{"v":1,"id":"abc","service":"api","digest":"sha256:aa","attempt":1,"included_commits":["c1"],"started_at":"2026-12-13T10:00:00Z","finished_at":"2026-12-13T10:00:01Z","outcome":"succeeded","purpose":"rollout","extra":"ignored"}` + "\n"
	_ = os.WriteFile(path, []byte(valid), 0o600)
	if got, err := readReceipts(path); err != nil || len(got) != 1 || got[0].ID != "abc" {
		t.Fatalf("readReceipts(v1) = %+v, %v", got, err)
	}
	_ = os.WriteFile(path, []byte(valid+`{"v":2,"id":"def"}`+"\n"), 0o600)
	if _, err := readReceipts(path); err == nil {
		t.Fatal("expected v=2 error")
	}
	h := newReceiptHarness(t, "prd")
	h.agent.Compose["web"], h.agent.Checks["web"] = "web.yaml", h.agent.Checks["api"]
	_ = h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1, "web": img3}})
	h.agent.last = ""
	_ = h.agent.reconcile()
	_ = h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img2}})
	_ = h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1}})
	h.agent.last = ""
	_ = h.agent.reconcile()
	if got := h.receipts(t); len(got) != 4 || got[3].ID == got[0].ID {
		t.Fatalf("break-glass reapply receipts = %+v", got)
	}
	f2 := newReceiptHarness(t, "prd")
	receiptsDir := filepath.Join(f2.agent.rejectedDir, "receipts.jsonl")
	_ = os.Mkdir(receiptsDir, 0o700)
	if f2.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1}}) == nil {
		t.Fatal("expected flushReceipts error")
	}
	_ = os.Remove(receiptsDir)
	f2.agent.last = ""
	if err := f2.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img2}}); err != nil || len(f2.receipts(t)) != 2 {
		t.Fatalf("f2 restart reconcile: err=%v receipts=%+v", err, f2.receipts(t))
	}
}
