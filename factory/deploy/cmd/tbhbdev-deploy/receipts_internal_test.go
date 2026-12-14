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
	failRestore bool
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
		docker: func(image string, args ...string) ([]byte, error) {
			if args[0] == "inspect" || args[3] == "ps" {
				return []byte("test/api@sha256:" + strings.Repeat("0", 64)), nil
			}
			if args[3] == "up" && h.failRestore && strings.HasSuffix(image, strings.Repeat("0", 64)) {
				return nil, errors.New("restore failed")
			}
			return nil, nil
		},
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

func TestProductionAndRemedialReceipts(t *testing.T) {
	digest, img := "sha256:"+strings.Repeat("a", 64), "test/api@sha256:"+strings.Repeat("a", 64)
	h := newReceiptHarness(t, "prd")
	meta := map[string]rolloutMeta{"api": {Commits: []string{"c3", "c1", "c2", "c1"}}}
	if err := h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img}, Rollouts: meta}); err != nil {
		t.Fatal(err)
	}
	got := h.receipts(t)
	r := got[0]
	if len(got) != 1 || r.V != 1 || r.ID == "" || r.Service != "api" || r.Digest != digest || r.Attempt != 1 ||
		!slices.Equal(r.IncludedCommits, []string{"c1", "c2", "c3"}) || !strings.HasSuffix(r.StartedAt, "Z") ||
		r.RolloutTime != r.FinishedAt || r.Outcome != "succeeded" || r.Purpose != "rollout" || r.VerifiedRestoreTime != "" {
		t.Fatalf("unexpected receipt: %+v", got)
	}
	if info, err := os.Stat(filepath.Join(h.agent.rejectedDir, "receipts.jsonl")); err != nil || info.Mode().Perm() != 0o600 {
		t.Fatalf("receipts.jsonl stat = %v, %v", info, err)
	}
	restarted := agent{config: h.agent.config, docker: h.agent.docker, rejectedDir: h.agent.rejectedDir, now: h.agent.now}
	dup := recordReceipt(h.agent.rejectedDir, deployment{Name: "api", Image: img, Environment: "prd", Meta: meta["api"]}, "succeeded", r.FinishedAt)
	if err := errors.Join(h.agent.reconcile(), restarted.reconcile(), dup); err != nil || len(h.receipts(t)) != 1 {
		t.Fatalf("rerun error: %v", err)
	}
	h.checkStatus = 503
	rem := map[string]rolloutMeta{"api": {Purpose: "remedial", Intervention: "rollback", Incident: "inc-42", Commits: []string{"c9"}}}
	_ = h.apply(lockPayload{Environment: "prd", Attempt: 1, Images: map[string]string{"api": img}, Rollouts: rem})
	h.checkStatus = 200
	if err := h.apply(lockPayload{Environment: "prd", Attempt: 2, Images: map[string]string{"api": img}, Rollouts: rem}); err != nil {
		t.Fatal(err)
	}
	if got = h.receipts(t); len(got) != 3 || got[1].Outcome != "failed" || got[1].VerifiedRestoreTime != "" || got[2].ID == got[1].ID ||
		got[2].Purpose != "remedial" || got[2].Incident != "inc-42" || got[2].Intervention != "rollback" ||
		got[2].VerifiedRestoreTime != got[2].RolloutTime || got[2].RolloutTime == "" {
		t.Fatalf("remedial receipts = %+v", got)
	}
	for _, bad := range []lockPayload{{Environment: "prd", Attempt: -1, Images: map[string]string{"api": img}}, {Environment: "prd", Images: map[string]string{"api": img}, Rollouts: map[string]rolloutMeta{"api": {Purpose: "other"}}}, {Environment: "prd", Images: map[string]string{"api": img}, Rollouts: map[string]rolloutMeta{"api": {Purpose: "remedial", Incident: "inc-1"}}}, {Environment: "prd", Images: map[string]string{"api": img}, Rollouts: map[string]rolloutMeta{"api": {Incident: "inc-1"}}}} {
		if h.apply(bad) == nil {
			t.Fatal(bad)
		}
	}
}

func TestRerunFailedRetriedAndMultiCommitRollouts(t *testing.T) {
	img1, img2 := "test/api@sha256:"+strings.Repeat("1", 64), "test/api@sha256:"+strings.Repeat("2", 64)
	h := newReceiptHarness(t, "prd")
	h.checkStatus, h.failRestore = 503, true
	if h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1}}) == nil {
		t.Fatal("expected restore failure")
	}
	h.failRestore = false
	restarted := agent{config: h.agent.config, docker: h.agent.docker, rejectedDir: h.agent.rejectedDir, now: h.agent.now}
	if err := errors.Join(restarted.reconcile(), restarted.reconcile()); err != nil || len(h.receipts(t)) != 1 || h.receipts(t)[0].Outcome != "failed" || h.receipts(t)[0].RolloutTime != "" {
		t.Fatalf("failed receipts = %+v (%v)", h.receipts(t), err)
	}
	runPair := func(attempt2 int, img2Ref string, commits []string) []rolloutReceipt {
		p := newReceiptHarness(t, "prd")
		p.checkStatus = 503
		_ = p.apply(lockPayload{Environment: "prd", Attempt: 1, Images: map[string]string{"api": img1}, Rollouts: map[string]rolloutMeta{"api": {Commits: []string{"c2", "c1"}}}})
		p.checkStatus = 200
		if err := p.apply(lockPayload{Environment: "prd", Attempt: attempt2, Images: map[string]string{"api": img2Ref}, Rollouts: map[string]rolloutMeta{"api": {Commits: commits}}}); err != nil {
			t.Fatal(err)
		}
		_ = p.agent.reconcile()
		return p.receipts(t)
	}
	r1, r2 := runPair(2, img1, []string{"c1", "c2"}), runPair(2, img1, []string{"c2", "c1"})
	m1, m2 := runPair(1, img2, []string{"c2", "c1", "c3"}), runPair(1, img2, []string{"c3", "c1", "c2", "c1"})
	if len(r1) != 2 || r1[0].ID == r1[1].ID || r1[0].ID != r2[0].ID || r1[1].ID != r2[1].ID ||
		len(m1) != 2 || !slices.Equal(m1[1].IncludedCommits, []string{"c1", "c2", "c3"}) || m1[1].ID != m2[1].ID {
		t.Fatalf("rerun mismatch: r1=%+v r2=%+v m1=%+v m2=%+v", r1, r2, m1, m2)
	}
}

func TestRehearsalsAndReceiptSchemaVersions(t *testing.T) {
	img := "test/api@sha256:" + strings.Repeat("d", 64)
	for _, env := range []string{"dqt", "hzl", "prd"} {
		h := newReceiptHarness(t, env)
		_ = h.apply(lockPayload{Environment: env, Rehearsal: env == "prd", Images: map[string]string{"api": img}, Rollouts: map[string]rolloutMeta{"api": {Purpose: "remedial", Intervention: "rollback", Incident: "inc-1"}}})
		h.checkStatus = 503
		_ = h.apply(lockPayload{Environment: env, Rehearsal: env == "prd", Attempt: 2, Images: map[string]string{"api": img}})
		if got := h.receipts(t); len(got) != 0 {
			t.Fatalf("%s rehearsal emitted %d receipts", env, len(got))
		}
	}
	path := filepath.Join(t.TempDir(), "receipts.jsonl")
	valid := `{"v":1,"id":"abc","service":"api","digest":"sha256:aa","attempt":1,"included_commits":["c1"],"started_at":"2026-12-13T10:00:00Z","finished_at":"2026-12-13T10:00:01Z","outcome":"succeeded","purpose":"rollout","extra":"ignored"}` + "\n"
	_ = os.WriteFile(path, []byte(valid), 0o600)
	if got, err := readReceipts(path); err != nil || len(got) != 1 || got[0].ID != "abc" {
		t.Fatalf("readReceipts(valid+extra) = %+v, %v", got, err)
	}
	_ = os.WriteFile(path, []byte(valid+`{"v":2,"id":"def"}`+"\n"), 0o600)
	if _, err := readReceipts(path); err == nil || !strings.Contains(err.Error(), "2") || !strings.Contains(err.Error(), "1") {
		t.Fatalf("readReceipts(v=2) = %v", err)
	}
}

func TestRestartReconcilePendingClearAndPromotionFailureReceipts(t *testing.T) {
	img1 := "test/api@sha256:" + strings.Repeat("a", 64)
	img2 := "test/web@sha256:" + strings.Repeat("b", 64)
	img3 := "test/web@sha256:" + strings.Repeat("c", 64)

	// F1: Restarting under an unchanged lock still brings up services (e.g. restart: "no") without duplicating receipts.
	h := newReceiptHarness(t, "prd")
	h.agent.Compose["web"] = "web.yaml"
	h.agent.Checks["web"] = h.agent.Checks["api"]
	upCalls, checkedWebState := 0, false
	baseDocker := h.agent.docker
	h.agent.docker = func(image string, args ...string) ([]byte, error) {
		if len(args) > 3 && args[3] == "up" {
			upCalls++
			if args[len(args)-1] == "web" {
				st, err := h.agent.load()
				if err != nil || st.Pending == nil || st.Pending.Name != "web" || st.Results["api"].Check != "passed" {
					t.Fatalf("unexpected state before web step: %+v, err=%v", st, err)
				}
				checkedWebState = true
			}
		}
		return baseDocker(image, args...)
	}
	if err := h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1, "web": img2}}); err != nil {
		t.Fatal(err)
	}
	restarted := agent{config: h.agent.config, docker: h.agent.docker, rejectedDir: h.agent.rejectedDir, now: h.agent.now}
	if err := restarted.reconcile(); err != nil || !checkedWebState || upCalls != 4 || len(h.receipts(t)) != 2 {
		t.Fatalf("restart reconcile: err=%v checkedWebState=%v upCalls=%d receipts=%+v", err, checkedWebState, upCalls, h.receipts(t))
	}

	// F3: An unchanged prd service failing its check during a subsequent promotion records a failure receipt.
	h.checkStatus = 503
	if err := h.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1, "web": img3}}); err == nil {
		t.Fatal("expected check failure on promotion")
	}
	got := h.receipts(t)
	if len(got) != 3 || got[0].Outcome != "succeeded" || got[1].Outcome != "succeeded" || got[2].Service != "api" || got[2].Outcome != "failed" || got[2].ID == got[0].ID {
		t.Fatalf("promotion failure receipts = %+v", got)
	}

	// F2: Pending state is cleared on disk before receipt persistence, so a receipt write failure does not trigger rollback on restart.
	f2 := newReceiptHarness(t, "prd")
	receiptsDir := filepath.Join(f2.agent.rejectedDir, "receipts.jsonl")
	if err := os.Mkdir(receiptsDir, 0o700); err != nil {
		t.Fatal(err)
	}
	if err := f2.apply(lockPayload{Environment: "prd", Images: map[string]string{"api": img1}}); err == nil {
		t.Fatal("expected recordReceipt error")
	}
	if err := os.Remove(receiptsDir); err != nil {
		t.Fatal(err)
	}
	f2Restarted := agent{config: f2.agent.config, docker: f2.agent.docker, rejectedDir: f2.agent.rejectedDir, now: f2.agent.now}
	if err := f2Restarted.reconcile(); err != nil {
		t.Fatalf("f2 restart reconcile: %v", err)
	}
	if recs := f2.receipts(t); len(recs) != 1 || recs[0].Outcome != "succeeded" {
		t.Fatalf("f2 receipts = %+v", recs)
	}
}
