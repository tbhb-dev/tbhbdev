// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package httpin

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/api/internal/adapters/database"
)

const receiptFixtureUUID = "abcdef12-1234-4234-8234-123456789abc"

func TestWriteReceiptKey(t *testing.T) {
	t.Parallel()

	for _, tc := range []struct {
		name string
		keys []string
		want string
	}{
		{name: "absent"},
		{name: "empty", keys: []string{""}},
		{name: "malformed", keys: []string{"not-a-uuid"}},
		{name: "wrong version", keys: []string{"abcdef12-1234-7234-8234-123456789abc"}},
		{name: "wrong variant", keys: []string{"abcdef12-1234-4234-7234-123456789abc"}},
		{name: "duplicate", keys: []string{receiptFixtureUUID, receiptFixtureUUID}},
		{name: "valid", keys: []string{receiptFixtureUUID}, want: receiptFixtureUUID},
		{name: "uppercase", keys: []string{strings.ToUpper(receiptFixtureUUID)}, want: receiptFixtureUUID},
	} {
		t.Run(tc.name, func(t *testing.T) {
			req := httptest.NewRequest(http.MethodPost, "/tasks", nil)
			for _, key := range tc.keys {
				req.Header.Add("Idempotency-Key", key)
			}
			rec := httptest.NewRecorder()
			key, _, ok := identifyWrite(rec, req, struct{}{})
			if tc.want == "" {
				if ok || rec.Code != http.StatusBadRequest {
					t.Fatalf("accepted = %t, status = %d, want rejection with 400", ok, rec.Code)
				}
			} else if !ok || key != tc.want {
				t.Fatalf("accepted = %t, key = %q, want %q", ok, key, tc.want)
			}
		})
	}
}

func TestWriteReceiptHash(t *testing.T) {
	t.Parallel()

	type update struct {
		Title    string `json:"title"`
		Priority int    `json:"priority"`
	}

	digest := func(t *testing.T, body, query string, conditions http.Header) [sha256.Size]byte {
		t.Helper()
		var input update
		if err := json.Unmarshal([]byte(body), &input); err != nil {
			t.Fatal(err)
		}
		req := httptest.NewRequest(http.MethodPatch, "/tasks/1?"+query, nil)
		req.Header = conditions.Clone()
		req.Header.Set("Idempotency-Key", receiptFixtureUUID)
		rec := httptest.NewRecorder()
		_, sum, ok := identifyWrite(rec, req, input)
		if !ok {
			t.Fatalf("identify write: %d %s", rec.Code, rec.Body)
		}
		return sum
	}

	const body = `{"title":"Update","priority":1}`
	const query = "tag=two+words&tag=second&notify=true"
	conditions := http.Header{"If-Match": {`"before"`}, "If-None-Match": {"*"}}
	base := digest(t, body, query, conditions)
	if got := digest(t, `{ "priority": 1, "title": "Update" }`, "notify=true&tag=two%20words&tag=second", conditions); got != base {
		t.Fatalf("equivalent typed inputs hashed to %x and %x", base, got)
	}
	if digest(t, body, "tag=%FF", conditions) == digest(t, body, "tag=%FE", conditions) {
		t.Fatal("distinct percent-encoded query bytes hashed to the same value")
	}

	for _, tc := range []struct {
		name, body, query string
		conditions        http.Header
	}{
		{"body", `{"title":"Update","priority":2}`, query, conditions},
		{"query value", body, "tag=two+words&tag=second&notify=false", conditions},
		{"query value order", body, "tag=second&tag=two+words&notify=true", conditions},
		{"If-Match", body, query, http.Header{"If-Match": {`"after"`}, "If-None-Match": {"*"}}},
		{"If-None-Match", body, query, http.Header{"If-Match": {`"before"`}}},
		{"If-Unmodified-Since", body, query, http.Header{
			"If-Match": {`"before"`}, "If-None-Match": {"*"}, "If-Unmodified-Since": {"Wed, 01 Jan 2025 00:00:00 GMT"},
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if got := digest(t, tc.body, tc.query, tc.conditions); got == base {
				t.Fatalf("changed %s still hashes to %x", tc.name, base)
			}
		})
	}
}

func TestWriteReceiptConflict(t *testing.T) {
	t.Parallel()

	for _, tc := range []struct {
		name       string
		err        error
		handled    bool
		retryAfter string
		code       string
	}{
		{"busy claim", fmt.Errorf("claim: %w", database.ErrInProgress), true, "1", "request-in-progress"},
		{"changed input", database.ErrKeyReused, true, "", "key-reused"},
		{"other", errors.New("boom"), false, "", ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			rec := httptest.NewRecorder()
			if got := writeReceiptConflict(rec, tc.err); got != tc.handled {
				t.Fatalf("handled = %t, want %t", got, tc.handled)
			}
			if !tc.handled {
				return
			}
			if rec.Code != http.StatusConflict || rec.Header().Get("Retry-After") != tc.retryAfter ||
				!strings.Contains(rec.Body.String(), tc.code) {
				t.Fatalf("got %d %q Retry-After %q, want 409 %q Retry-After %q",
					rec.Code, rec.Body, rec.Header().Get("Retry-After"), tc.code, tc.retryAfter)
			}
		})
	}
}
