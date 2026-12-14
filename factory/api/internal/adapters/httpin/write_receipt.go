// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package httpin

import (
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/url"
	"regexp"
	"strings"
)

var writeKeyPattern = regexp.MustCompile(`(?i)^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$`)

// identifyWrite fingerprints the decoded input, query values, and write preconditions.
// The caller scopes the result by environment, principal, subject, operation, and target.
func identifyWrite(w http.ResponseWriter, r *http.Request, input any) (string, [sha256.Size]byte, bool) {
	keys := r.Header.Values("Idempotency-Key")
	if len(keys) != 1 || !writeKeyPattern.MatchString(keys[0]) {
		http.Error(w, "Idempotency-Key must contain one UUID v4", http.StatusBadRequest)
		return "", [sha256.Size]byte{}, false
	}

	query, err := url.ParseQuery(r.URL.RawQuery)
	if err != nil {
		http.Error(w, "Invalid query", http.StatusBadRequest)
		return "", [sha256.Size]byte{}, false
	}

	// Encode sorts query names and preserves the order and bytes of repeated values.
	encoded, err := json.Marshal(struct {
		Input             any      `json:"input"`
		Query             string   `json:"query"`
		IfMatch           []string `json:"if_match"`
		IfNoneMatch       []string `json:"if_none_match"`
		IfUnmodifiedSince []string `json:"if_unmodified_since"`
	}{
		Input:             input,
		Query:             query.Encode(),
		IfMatch:           r.Header.Values("If-Match"),
		IfNoneMatch:       r.Header.Values("If-None-Match"),
		IfUnmodifiedSince: r.Header.Values("If-Unmodified-Since"),
	})
	if err != nil {
		http.Error(w, http.StatusText(http.StatusInternalServerError), http.StatusInternalServerError)
		return "", [sha256.Size]byte{}, false
	}

	return strings.ToLower(keys[0]), sha256.Sum256(encoded), true
}
