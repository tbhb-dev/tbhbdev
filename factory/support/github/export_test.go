// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package github

import "net/http"

// HTTPClient exposes the guarded client so a test can supply a transport that never answers.
func HTTPClient(cfg Config, base http.RoundTripper) *http.Client {
	return httpClient(cfg, base)
}
