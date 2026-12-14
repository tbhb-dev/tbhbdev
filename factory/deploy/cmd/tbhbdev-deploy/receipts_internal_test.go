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
}

func newReceiptHarness(t *testing.T, env string) *receiptHarness {
	t.Helper()
	now := time.Date(2026, 12, 13, 10, 0, 0, 0, time.UTC)
	h := &receiptHarness{key: ed25519.NewKeyFromSeed(make([]byte, ed25519.SeedSize)), checkStatus: 200}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		h.mu.Lock()
		defer h.mu.Unlock()
		switch r.URL.Path {
		case "/lock":
			_ = json.NewEncoder(w).Encode(h.lock)
		case "/fail":
			w.WriteHeader(503)
		default:
			w.WriteHeader(h.checkStatus)
		}
	}))
	t.Cleanup(srv.Close)
	h.agent = agent{
		config:      config{Environment: env, Key: h.key.Public().(ed25519.PublicKey), LockURL: srv.URL + "/lock", Compose: map[string]string{"api": "api.yaml"}, Checks: map[string]string{"api": srv.URL + "/health"}},
		rejectedDir: t.TempDir(), now: func() time.Time { now = now.Add(time.Second); return now },
		docker: func(string, ...string) ([]byte, error) { return []byte("test/api@sha256:" + strings.Repeat("0", 64)), nil },
	}
	return h
}

func (h *receiptHarness) apply(p lockPayload, status int) error {
	raw, _ := json.Marshal(p)
	h.mu.Lock()
	h.checkStatus, h.lock = status, signedLock{Payload: raw, Signature: ed25519.Sign(h.key, raw)}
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
	check := func(ok bool, msg string) {
		t.Helper()
		if !ok {
			t.Fatal(msg)
		}
	}
	img1, img2, img3 := "test/api@sha256:"+strings.Repeat("a", 64), "test/api@sha256:"+strings.Repeat("b", 64), "test/web@sha256:"+strings.Repeat("c", 64)
	h := newReceiptHarness(t, "prd")
	_ = h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1}, Rollouts: map[string]rolloutMeta{"api": {Commits: []string{"c3", "c1", "c2", "c1"}}}}, 200)
	r := h.receipts(t)[0]
	info, err := os.Stat(filepath.Join(h.agent.rejectedDir, "receipts.jsonl"))
	check(err == nil && info != nil && info.Mode().Perm() == 0o600 && r.V == 1 && r.ID != "" && r.Service == "api" && r.Digest == "sha256:"+strings.Repeat("a", 64) && r.Attempt == 1 && slices.Equal(r.IncludedCommits, []string{"c1", "c2", "c3"}) && strings.HasSuffix(r.StartedAt, "Z") && r.RolloutTime == r.FinishedAt && r.Outcome == "succeeded" && r.Purpose == "rollout" && r.VerifiedRestoreTime == "", "unexpected receipt")
	check(errors.Join(h.agent.reconcile(), recordReceipt(h.agent.rejectedDir, deployment{Name: "api", Image: img1, Environment: "prd", Attempt: 1, StartedAt: r.StartedAt, Meta: rolloutMeta{Purpose: "rollout", Commits: []string{"c1", "c2", "c3"}}}, "succeeded", r.FinishedAt)) == nil && len(h.receipts(t)) == 1, "rerun dedup")
	rem := map[string]rolloutMeta{"api": {Purpose: "remedial", Intervention: "rollback", Incident: "inc-42", Commits: []string{"c9"}}}
	check(h.apply(lockPayload{Environment: "prd", Attempt: 1, Images: map[string]string{"api": img1}, Rollouts: rem}, 503) != nil && h.apply(lockPayload{Environment: "prd", Attempt: 2, Images: map[string]string{"api": img1}, Rollouts: rem}, 200) == nil, "remedial apply")
	got := h.receipts(t)
	check(len(got) == 3 && got[1].Outcome == "failed" && got[1].VerifiedRestoreTime == "" && got[2].ID != got[1].ID && got[2].Purpose == "remedial" && got[2].Incident == "inc-42" && got[2].VerifiedRestoreTime == got[2].RolloutTime && got[2].RolloutTime != "", "remedial")
	for _, bad := range []lockPayload{{Environment: "prd", Attempt: -1, Images: map[string]string{"api": img1}}, {Environment: "prd", Images: map[string]string{"api": img1}, Rollouts: map[string]rolloutMeta{"api": {Purpose: "other"}}}, {Environment: "prd", Images: map[string]string{"api": img1}, Rollouts: map[string]rolloutMeta{"api": {Purpose: "remedial", Incident: "inc-1"}}}, {Environment: "prd", Images: map[string]string{"api": img1}, Rollouts: map[string]rolloutMeta{"api": {Incident: "inc-1"}}}} {
		check(h.apply(bad, 200) != nil, "expected validation error")
	}
	p := newReceiptHarness(t, "prd")
	check(p.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1}, Rollouts: map[string]rolloutMeta{"api": {Commits: []string{"c2", "c1", "c3"}}}}, 200) == nil && p.receipts(t)[0].ID == r.ID, "determinism mismatch")
	for _, env := range []string{"dqt", "hzl", "prd"} {
		eh := newReceiptHarness(t, env)
		check(eh.apply(lockPayload{Environment: env, Rehearsal: env == "prd", Images: map[string]string{"api": img1}}, 200) == nil && len(eh.receipts(t)) == 0, env+" rehearsal")
	}
	path := filepath.Join(t.TempDir(), "receipts.jsonl")
	valid := `{"v":1,"id":"abc","service":"api","digest":"sha256:aa","attempt":1,"included_commits":["c1"],"started_at":"2026-12-13T10:00:00Z","finished_at":"2026-12-13T10:00:01Z","outcome":"succeeded","purpose":"rollout","extra":"ignored"}` + "\n"
	for i, raw := range []string{valid, valid + `{"v":1,"id":"partial`, valid + "{bad\n" + valid, valid + `{"v":2,"id":"def"}` + "\n"} {
		_ = os.WriteFile(path, []byte(raw), 0o600)
		got, _, _, err := scanReceipts(path)
		check((err == nil) == (i < 2) && (i >= 2 || (len(got) == 1 && got[0].ID == "abc")), "readReceipts")
	}
	h.agent.Compose["web"], h.agent.Checks["web"] = "web.yaml", h.agent.Checks["api"]
	check(errors.Join(h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1, "web": img3}}, 200), h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img2}}, 200), h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1}}, 200)) == nil && len(h.receipts(t)) == 7 && h.receipts(t)[6].ID != h.receipts(t)[3].ID, "break-glass reapply")
	check(h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img2, "web": img3}}, 503) != nil && h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img2, "web": "test/web@sha256:" + strings.Repeat("d", 64)}}, 503) != nil, "fail web")
	got = h.receipts(t)
	check(len(got) == 9 && got[8].Outcome == "failed" && got[8].ID != got[7].ID && recordReceipt(h.agent.rejectedDir, deployment{Name: "api", Image: img2, Environment: "prd", Attempt: 1, StartedAt: got[8].StartedAt, Meta: rolloutMeta{Purpose: "rollout", Commits: []string{}}}, "failed", got[8].FinishedAt) == nil && len(h.receipts(t)) == 9, "retry failing digest")
	receiptsPath := filepath.Join(p.agent.rejectedDir, "receipts.jsonl")
	check(os.Remove(receiptsPath) == nil && os.Mkdir(receiptsPath, 0o700) == nil && p.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img2}}, 200) != nil && os.Remove(receiptsPath) == nil && p.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1}}, 200) == nil && len(p.receipts(t)) == 2, "flushReceipts and restart")
	raw, _ := os.ReadFile(receiptsPath)
	check(os.WriteFile(receiptsPath, append(raw, `{"v":1,"id":"partial`...), 0o600) == nil && p.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img2}}, 200) == nil && len(p.receipts(t)) == 3, "recover truncated append")
	failRestore, prev := true, "test/api@sha256:"+strings.Repeat("0", 64)
	h.agent.docker = func(img string, args ...string) ([]byte, error) {
		if failRestore && img == prev && len(args) > 3 && args[3] == "up" {
			return nil, errors.New("restore failed")
		}
		return []byte(prev), nil
	}
	check(h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img3}}, 503) != nil && len(h.receipts(t)) == 10 && h.receipts(t)[9].Outcome == "failed", "failed restore records receipt")
	failRestore = false
	u, upCalls := newReceiptHarness(t, "prd"), 0
	u.agent.docker = func(_ string, args ...string) ([]byte, error) {
		if len(args) > 3 && args[3] == "up" {
			upCalls++
		}
		return []byte(img1), nil
	}
	p.agent.last = ""
	check(h.agent.reconcile() == nil && len(h.receipts(t)) == 10 && u.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1}}, 200) == nil && upCalls == 1 && len(u.receipts(t)) == 0 && p.agent.reconcile() == nil && len(p.receipts(t)) == 3, "retry dedup, unchanged, and restart")
	u.agent.last = ""
	check(u.agent.reconcile() == nil && upCalls == 2 && len(u.receipts(t)) == 0, "restart reapplies compose without duplicate receipt")
	p.agent.Compose["web"], p.agent.Checks["web"] = "web.yaml", strings.TrimSuffix(p.agent.LockURL, "/lock")+"/fail"
	check(p.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1, "web": img3}}, 200) != nil, "partial promotion")
	p.agent.last = ""
	check(p.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img2}}, 200) == nil && len(p.receipts(t)) == 6, "reissue after partial promotion")
}
